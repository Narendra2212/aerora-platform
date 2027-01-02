"""What a person has to settle: conflicting requirements, release gates and the state of each connector."""
from __future__ import annotations

import hashlib
import json
import uuid

from .errors import RuleError
from .store import is_human, now


class Governance:
    def __init__(self, supervisor):
        self.eos, self.store = supervisor, supervisor.store

    def _config(self, name):
        path = self.store.workspace / "config" / name
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}

    # ---- requirements that contradict each other or are missing -------------------------------
    def requirements(self) -> list[dict]:
        """Read from the project's own configuration. Nothing here chooses a value."""
        aircraft, hil, out = self._config("aircraft.json"), self._config("hil.json"), []
        settled = {r["item"]: r for r in self.store.rows("SELECT * FROM engineering_requirement_resolutions")}
        stated = {}
        for s in aircraft.get("specification", []):
            stated.setdefault(s["item"], []).append({"value": str(s["value"]), "source": s.get("source", "")})
        for item, values in stated.items():
            if len({v["value"] for v in values}) > 1:
                done = settled.get(item)
                if done and (done["value"] not in {v["value"] for v in values} or self.store.get(done["decision_ref"])["status"] != "decided"):
                    done = None  # the sources or the decision changed since, so it is open again
                out.append({"item": item, "problem": "conflict", "values": values, "resolved": bool(done), "value": done and done["value"], "decision_ref": done and done["decision_ref"],
                            "detail": f"{item}: the records disagree ({' or '.join(dict.fromkeys(v['value'] for v in values))}). A person has to decide"})
        if aircraft and (gone := [k for k, v in aircraft.get("cg_limits_mm", {}).items() if v is None]):
            out.append({"item": "cg_limits", "problem": "missing", "values": [], "resolved": False, "value": None, "decision_ref": None, "detail": f"The centre of gravity limits for {', '.join(gone)} are not set in config/aircraft.json"})
        if hil:
            unset = [s["name"] for s in [*hil.get("scenarios", []), *hil.get("simulated", [])] if any(all(c.get(k) is None for k in ("min", "max", "min_rate_hz")) for c in s["checks"])]
            unset += ["the simulated vehicle's inertia"] if None in hil.get("vehicle", {}).get("inertia_kg_m2", []) else []
            if unset:
                out.append({"item": "hil_limits", "problem": "missing", "values": [], "resolved": False, "value": None, "decision_ref": None, "detail": f"Limits are not set in config/hil.json for: {', '.join(unset)}"})
        return out

    def unresolved(self) -> dict:
        return {r["item"]: r["detail"] for r in self.requirements() if not r["resolved"]}

    def resolve(self, actor, item, value, decision_ref) -> list[dict]:
        """A person picks one of the recorded values, and points to the decision record that says why."""
        if not is_human(actor):
            raise RuleError("Only a person can settle an engineering requirement")
        found = next((r for r in self.requirements() if r["item"] == item), None)
        if not found:
            raise RuleError(f"'{item}' is not an open requirement conflict")
        if found["problem"] == "missing":
            raise RuleError("This value does not exist yet. Set it in the project's configuration, where the change is reviewed in Git")
        if value not in {v["value"] for v in found["values"]}:
            raise RuleError("Choose one of the recorded values")
        decision = self.store.get(str(decision_ref or "").strip().upper())
        if decision["kind"] != "decision" or decision["status"] != "decided":
            raise RuleError("Point to a decision record with the status decided")
        with self.store.tx():
            self.store.db.execute("INSERT INTO engineering_requirement_resolutions VALUES(?,?,?,?,?) ON CONFLICT(item) DO UPDATE SET value=excluded.value,decision_ref=excluded.decision_ref,resolved_by=excluded.resolved_by,resolved_at=excluded.resolved_at",
                                  (item, value, decision["ref"], actor, now()))
            self.store.log(actor, "engineering-requirement", item, {"value": value, "decision": decision["ref"]})
        return self.requirements()

    # ---- release gates ------------------------------------------------------------------------------
    def gates(self) -> list[dict]:
        return self._config("engineering-gates.json").get("gates", [])

    def _gate(self, gate_id):
        gate = next((g for g in self.gates() if g["id"] == gate_id), None)
        if not gate:
            raise RuleError(f"Unknown release gate '{gate_id}'")
        return gate

    def check_gate(self, gate_id, task_ids) -> list[dict]:
        """Each condition of a gate, and whether it is met now."""
        gate, out = self._gate(gate_id), []
        if not isinstance(task_ids, list) or not task_ids:
            raise RuleError("Name the tasks that this release rests on")
        tasks = [self.eos.get(t) for t in dict.fromkeys(task_ids)]
        say = lambda label, problems: out.append({"check": label, "met": not problems, "detail": "; ".join(problems)})  # noqa: E731
        say("Every task is verified", [f"{t['id']} is {t['status'].replace('_', ' ')}" for t in tasks if t["status"] not in ("verified", "released")])
        say("Nothing is out of date", [f"{t['id']}: {t['stale_reason']}" for t in tasks if t["stale_reason"]])
        bad = []
        for t in tasks:
            if not t["evidence"]:
                bad.append(f"{t['id']} has no evidence")
            for e in t["evidence"]:
                try:
                    self.store.check_evidence(self.store.get(e["evidence_ref"]))
                except (RuleError, KeyError) as x:
                    bad.append(f"{t['id']}: {x}")
        say("The evidence files are unchanged", bad)
        needed = set(gate.get("artifact_types", []))
        if needed:
            have = {a["type"] for t in tasks for a in self.eos.artifacts.list(task_id=t["id"], status="current") if a["hash_source"] == "computed"}
            say("The required artifacts are recorded", [f"no current {k.replace('_', ' ')}" for k in sorted(needed - have)])
        if domains := gate.get("agents_any"):
            say("The right specialists did the work", [] if {t["accountable_agent"] for t in tasks} & set(domains) else [f"no task by {' or '.join(domains)}"])
        if gate.get("independent_task"):
            say("An independent verification task is included", [] if any(t["accountable_agent"] == "independent-verifier" for t in tasks) else ["no task by independent-verifier"])
        open_ = self.unresolved()
        say("The requirements that it rests on are settled", [open_[r] for r in dict.fromkeys([*gate.get("requires", []), *(x for t in tasks for x in t["contract"].get("requires", []))]) if r in open_])
        loose = [f"run {r['id']} is {r['status']}" for t in tasks for r in self.store.rows("SELECT id,status FROM runs WHERE task_id=? AND status IN ('pending','running')", t["id"])]
        say("No tool call is open", loose)
        return out

    def _release(self, row):
        return row | {"task_ids": json.loads(row["task_ids"]), "checks": json.loads(row["checks"])}

    def releases(self) -> list[dict]:
        return [self._release(r) for r in self.store.rows("SELECT * FROM engineering_releases ORDER BY created_at DESC, rowid DESC")]

    def recommend(self, actor, gate_id, task_ids, note="") -> dict:
        """Put a release before a person. This records a recommendation and releases nothing."""
        if not self.eos._leads(actor):
            raise RuleError("Only a person or the CTO supervisor may recommend a release")
        checks = self.check_gate(gate_id, task_ids)
        rid, ready = "REL-" + uuid.uuid4().hex[:12].upper(), all(c["met"] for c in checks)
        with self.store.tx():
            self.store.db.execute("INSERT INTO engineering_releases VALUES(?,?,?,?,'awaiting_decision',?,?,?,NULL,NULL,?,?)",
                                  (rid, gate_id, self._gate(gate_id)["label"], json.dumps(list(dict.fromkeys(task_ids))), json.dumps(checks), str(note)[:8000], actor, now(), now()))
            self.store.log(actor, "engineering-release-recommend", rid, {"gate": gate_id, "tasks": task_ids, "ready": ready})
        self.eos.alert("high", f"Engineering release {rid} waits for your decision.")
        return next(r for r in self.releases() if r["id"] == rid)

    def decide(self, actor, release_id, approve, confirm="", note="") -> dict:
        """The person's decision. The conditions are checked again at this moment, and no one can waive them here."""
        if not is_human(actor):
            raise RuleError("Only a person can decide on a release")
        with self.store.tx():
            rows = self.store.rows("SELECT * FROM engineering_releases WHERE id=?", release_id)
            if not rows:
                raise KeyError(release_id)
            r = self._release(rows[0])
            if r["status"] != "awaiting_decision":
                raise RuleError(f"This release is already {r['status']}")
            if not approve and not str(note).strip():
                raise RuleError("Say why the release is rejected")
            checks = self.check_gate(r["gate"], r["task_ids"])
            if approve:
                if open_ := [f"{c['check']}: {c['detail']}" for c in checks if not c["met"]]:
                    raise RuleError("The gate is not met. " + "; ".join(open_))
                if confirm != r["gate"]:
                    raise RuleError(f"Type {r['gate']} to confirm this release")
            self.store.db.execute("UPDATE engineering_releases SET status=?,checks=?,decided_by=?,decision_note=?,updated_at=? WHERE id=?",
                                  ("released" if approve else "rejected", json.dumps(checks), actor, str(note)[:8000], now(), release_id))
            self.store.log(actor, "engineering-release-decide", release_id, {"approve": bool(approve), "gate": r["gate"], "note": note})
            for t in r["task_ids"] if approve else ():
                if self.eos.get(t)["status"] == "verified":
                    self.eos._move(actor, t, "released", f"{release_id} ({r['gate']})")
        return next(x for x in self.releases() if x["id"] == release_id)

    # ---- connectors -----------------------------------------------------------------------------------
    def connectors(self, hub) -> list[dict]:
        """The registry, with what was really observed. A configured connector is not called working."""
        health, out = {r["connector"]: r for r in self.store.rows("SELECT * FROM engineering_connector_health")}, []
        for c in hub.overview():
            cfg, h = hub.connectors[c["id"]].cfg, health.get(c["id"])
            last = self.store.rows("SELECT max(finished_at) AS at FROM runs WHERE connector=? AND status='done'", c["id"])[0]["at"]
            own = c["id"] == "aerora"
            gone = "" if own or not c["enabled"] else getattr(hub.connectors[c["id"]], "missing", lambda: "")()
            out.append(c | {"kind": "built in" if own else "web address" if cfg.get("url") else "program", "timeout_s": cfg.get("timeout", 300), "policy": cfg.get("policy", {}), "credentials_from": [*cfg.get("env_from", []), *([cfg["token_env"]] if cfg.get("token_env") else [])],
                            "registry": cfg.get("registry", {}), "health": "built in" if own else "disabled" if not c["enabled"] else "not ready" if gone else h["state"] if h else "not checked", "drift": h["drift"] if h else "",
                            "checked_at": h and h["checked_at"], "reachable_at": h and h["reachable_at"], "last_successful_run": last, "health_error": gone or (h and h["error"]) or c["error"],
                            "discovered_tools": json.loads(h["tools"]) if h else []})
        return out

    async def probe(self, actor, hub, cid) -> dict:
        """Start a connector and read its tool list. It calls no tool, so it shows that the server answers and not that the program works."""
        if not is_human(actor):
            raise RuleError("Only a person can check a connector")
        cfg = hub._connector(cid).cfg
        state, error, tools = "reachable", "", []
        try:
            tools = await hub.tools(cid)
        except RuleError as e:
            state, error = "unreachable", str(e)[:600]
        shape = {t["name"]: hashlib.sha256(json.dumps(t["input_schema"], sort_keys=True, default=str).encode()).hexdigest()[:16] for t in tools}
        kept = [{"name": t["name"], "risk": t["risk"], "schema": shape[t["name"]]} for t in tools]
        digest = hashlib.sha256(json.dumps(shape, sort_keys=True).encode()).hexdigest() if tools else ""
        with self.store.tx():
            old, drift = self.store.rows("SELECT * FROM engineering_connector_health WHERE connector=?", cid), ""
            if old and not tools:
                kept, digest, drift = json.loads(old[0]["tools"]), old[0]["schema_hash"], old[0]["drift"]
            elif old and old[0]["schema_hash"] and old[0]["schema_hash"] != digest:
                before = {t["name"]: t["schema"] for t in json.loads(old[0]["tools"])}
                parts = {"added": sorted(shape.keys() - before.keys()), "removed": sorted(before.keys() - shape.keys()), "changed": sorted(k for k in shape.keys() & before.keys() if shape[k] != before[k])}
                drift = "; ".join(f"{k}: {', '.join(v[:12])}" for k, v in parts.items() if v)
            self.store.db.execute("INSERT INTO engineering_connector_health VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(connector) DO UPDATE SET state=excluded.state,tools=excluded.tools,schema_hash=excluded.schema_hash,drift=excluded.drift,error=excluded.error,checked_by=excluded.checked_by,checked_at=excluded.checked_at,reachable_at=coalesce(excluded.reachable_at,reachable_at)",
                                  (cid, state, json.dumps(kept), digest, drift, error, actor, now(), now() if tools else None))
            self.store.log(actor, "engineering-connector-check", cid, {"state": state, "tools": len(tools), "error": error, "drift": drift})
        return {"connector": cid, "label": cfg["label"], "state": state, "error": error, "drift": drift, "tools": kept}
