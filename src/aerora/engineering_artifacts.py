"""Engineering artifacts: exact revisions, what each was made from, and what becomes out of date when one changes."""
from __future__ import annotations

import json
import re
import uuid

from .errors import RuleError
from .store import is_human, now, sha256

TYPES = ("cad_model", "drawing", "pcb_source", "gerber", "bom", "firmware_source", "firmware_binary", "matlab_script", "simulink_model", "simulation_input", "simulation_result", "test_report",
         "hil_log", "fmea", "manufacturing_instruction", "inspection_result", "specification", "verification_evidence", "certification_evidence", "report", "tool_output", "other")


class Artifacts:
    """An agent's artifact is `proposed` until its task is verified. Only then does it become `current` and replace the revision before it."""

    def __init__(self, supervisor):
        self.eos, self.store, self._seen = supervisor, supervisor.store, {}

    def _out(self, row):
        row["inputs"] = [r["input_id"] for r in self.store.rows("SELECT input_id FROM engineering_artifact_inputs WHERE artifact_id=? ORDER BY input_id", row["id"])]
        return row

    def get(self, artifact_id) -> dict:
        rows = self.store.rows("SELECT * FROM engineering_artifacts WHERE id=?", artifact_id)
        if not rows:
            raise KeyError(artifact_id)
        return self._out(rows[0])

    def list(self, task_id=None, name=None, status=None) -> list[dict]:
        sql, params = "SELECT * FROM engineering_artifacts WHERE 1=1", []
        for column, value in (("task_id", task_id), ("name", name), ("status", status)):
            if value:
                sql += f" AND {column}=?"; params.append(value)
        return [self._out(r) for r in self.store.rows(sql + " ORDER BY created_at DESC, rowid DESC", *params)]

    def register(self, actor, *, name, revision, type, path=None, evidence_ref=None, storage=None, digest=None, task_id=None, domain="", tool="", inputs=()) -> dict:
        """A file in the workspace is hashed here. Anything stored elsewhere carries a declared hash and is marked so."""
        name, revision = str(name or "").strip(), str(revision or "").strip()
        if not name or not revision or len(name) > 200 or len(revision) > 200:
            raise RuleError("An artifact needs a name and an exact revision")
        if type not in TYPES:
            raise RuleError(f"The artifact type must be one of: {', '.join(TYPES)}")
        if not isinstance(inputs, (list, tuple)):
            raise RuleError("Inputs must be a list of artifact IDs")
        person, task = is_human(actor), None
        if not person:
            if not task_id:
                raise RuleError("An agent can register artifacts only for its own task")
            task = self.eos.get(task_id)
            if self.eos._actor_agent(actor) != task["accountable_agent"] or task["status"] not in ("leased", "running", "awaiting_approval"):
                raise RuleError("An agent can register artifacts only for a task that it holds")
        elif task_id:
            task = self.eos.get(task_id)
        sources = [self.get(i) for i in dict.fromkeys(inputs)]
        with self.store.tx():
            if path or evidence_ref:
                item = self.store.get(evidence_ref) if evidence_ref else self.store.add_evidence(actor, path, f"{name} {revision}")
                if item["kind"] != "evidence":
                    raise RuleError("An artifact file must be an evidence record")
                self.store.check_evidence(item)
                evidence_ref, storage, digest, how = item["ref"], item["data"]["path"], item["data"]["sha256"], "computed"
            else:
                digest, how = str(digest or "").lower().removeprefix("sha256:"), "declared"
                if not person:
                    raise RuleError("An agent has to give a file in the workspace, so that its checksum is computed")
                if not storage or not re.fullmatch(r"[0-9a-f]{64}", digest):
                    raise RuleError("Give a file in the workspace, or the place where it is stored and its SHA-256")
            if old := self.store.rows("SELECT id,sha256 FROM engineering_artifacts WHERE name=? AND revision=?", name, revision):
                if old[0]["sha256"] == digest:
                    return self.get(old[0]["id"])
                raise RuleError(f"{name} {revision} is already recorded with different contents. Use a new revision")
            artifact_id = "ART-" + uuid.uuid4().hex[:12].upper()
            stale = next((f"made from {i['name']} {i['revision']}, which is {i['status']}" for i in sources if i["status"] in ("superseded", "stale")), None)
            self.store.db.execute("INSERT INTO engineering_artifacts(id,name,revision,type,domain,storage,sha256,hash_source,evidence_ref,task_id,tool,status,stale_reason,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                  (artifact_id, name, revision, type, domain or (task or {}).get("domain", ""), str(storage)[:1000], digest, how, evidence_ref, task_id, str(tool)[:200], "stale" if stale else "proposed", stale, actor, now()))
            for i in sources:
                self.store.db.execute("INSERT INTO engineering_artifact_inputs VALUES(?,?)", (artifact_id, i["id"]))
            self.store.log(actor, "engineering-artifact", artifact_id, {"name": name, "revision": revision, "sha256": digest, "hash_source": how, "task": task_id, "inputs": [i["id"] for i in sources]})
            if task_id:
                self.eos.record(task_id, "artifact_created", actor, {"artifact_id": artifact_id, "name": name, "revision": revision, "sha256": digest})
                if evidence_ref:
                    self.eos.attach_evidence(actor, task_id, evidence_ref, "artifact")
            if person and not task_id and not stale:
                self._make_current(actor, self.get(artifact_id))
        return self.get(artifact_id)

    def promote(self, actor, task_id):
        """The task was verified, so its artifacts replace the revisions before them."""
        for a in self.list(task_id=task_id, status="proposed"):
            self._make_current(actor, a)

    def _make_current(self, actor, artifact):
        for old in self.store.rows("SELECT id FROM engineering_artifacts WHERE name=? AND status='current' AND id<>?", artifact["name"], artifact["id"]):
            self.store.db.execute("UPDATE engineering_artifacts SET status='superseded', stale_reason=? WHERE id=?", (f"replaced by {artifact['revision']}", old["id"]))
            self._spread(old["id"], f"{artifact['name']} changed to {artifact['revision']}", artifact["task_id"])
        self.store.db.execute("UPDATE engineering_artifacts SET status='current', stale_reason=NULL WHERE id=?", (artifact["id"],))
        self.set_source(actor, artifact["name"], artifact["revision"], artifact["task_id"])

    def _spread(self, artifact_id, why, but=None):
        """Everything made from this artifact, directly or through others, is out of date."""
        for child in self._below(artifact_id):
            self.store.db.execute("UPDATE engineering_artifacts SET status='stale', stale_reason=? WHERE id=? AND status<>'superseded'", (why, child["id"]))
            if child["task_id"] and child["task_id"] != but:
                self._stale_task(child["task_id"], why)

    def _below(self, artifact_id):
        out, todo = {}, [artifact_id]
        while todo:
            for r in self.store.rows("SELECT a.id,a.name,a.revision,a.task_id,a.status FROM engineering_artifact_inputs i JOIN engineering_artifacts a ON a.id=i.artifact_id WHERE i.input_id=?", todo.pop()):
                if r["id"] not in out:
                    out[r["id"]] = r
                    todo.append(r["id"])
        return list(out.values())

    def sources(self) -> list[dict]:
        return self.store.rows("SELECT * FROM engineering_sources ORDER BY name")

    def set_source(self, actor, name, revision, by_task=None) -> dict:
        """Record the revision that a source is at now. Work that was based on another one is marked out of date."""
        name, revision = str(name or "").strip(), str(revision or "").strip()
        if not name or not revision:
            raise RuleError("A source needs a name and an exact revision")
        with self.store.tx():
            old = self.store.rows("SELECT revision FROM engineering_sources WHERE name=?", name)
            if old and old[0]["revision"] == revision:
                return self.impact(name)
            self.store.db.execute("INSERT INTO engineering_sources VALUES(?,?,?,?) ON CONFLICT(name) DO UPDATE SET revision=excluded.revision,updated_by=excluded.updated_by,updated_at=excluded.updated_at", (name, revision, actor, now()))
            self.store.log(actor, "engineering-source", name, {"from": old[0]["revision"] if old else None, "to": revision})
            for t in self._users(name):
                if t["id"] != by_task and str(t["baseline"][name]) != revision:
                    self._stale_task(t["id"], f"{name} is now at {revision}, and this work used {t['baseline'][name]}")
        return self.impact(name)

    def _users(self, name):
        rows = self.store.rows("SELECT id,title,objective,status,baseline,stale_reason FROM engineering_tasks WHERE status<>'cancelled'")
        return [r | {"baseline": b} for r in rows if name in (b := json.loads(r["baseline"]))]

    def _stale_task(self, task_id, why):
        """Mark the task, and verified work that rests on it. A released result keeps its state but is flagged."""
        graph = {r["id"]: r | {"deps": json.loads(r["dependencies"])} for r in self.store.rows("SELECT id,status,dependencies,stale_reason FROM engineering_tasks")}
        todo = [(task_id, why)]
        while todo:
            at, reason = todo.pop()
            t = graph[at]
            if t["stale_reason"] or t["status"] == "cancelled":
                continue
            t["stale_reason"] = reason
            self.store.db.execute("UPDATE engineering_tasks SET stale_reason=?,updated_at=?,revision=revision+1 WHERE id=?", (reason, now(), at))
            self.eos.record(at, "stale", "system:engineering-supervisor", {"reason": reason}, "critical" if t["status"] == "released" else "warning")
            self.store.log("system:engineering-supervisor", "engineering-stale", at, {"reason": reason})
            if t["status"] in ("verified", "released", "review_required"):
                todo += [(x["id"], f"{at}, which it builds on, is out of date") for x in graph.values() if at in x["deps"] and x["status"] in ("verified", "released", "review_required", "running", "leased", "awaiting_approval")]

    def impact(self, name) -> dict:
        """What rests on a source or artifact, by name. Reading this changes nothing."""
        mine = self.list(name=name)
        below = {b["id"]: b for a in mine for b in self._below(a["id"])}
        direct = {t["id"] for t in self._users(name)} | {b["task_id"] for b in below.values() if b["task_id"]}
        tasks, reached, todo = self.eos.list(), set(direct), list(direct)
        while todo:
            at = todo.pop()
            for t in tasks:
                if at in t["dependencies"] and t["id"] not in reached:
                    reached.add(t["id"])
                    todo.append(t["id"])
        now_at = self.store.rows("SELECT revision FROM engineering_sources WHERE name=?", name)
        return {"source": name, "revision": now_at[0]["revision"] if now_at else None, "artifacts": list(below.values()),
                "tasks": [{k: t[k] for k in ("id", "title", "status", "stale_reason")} | {"direct": t["id"] in direct} for t in tasks if t["id"] in reached]}

    def check_files(self):
        """An evidence file that changed or went missing no longer supports the result that was verified with it."""
        for r in self.store.rows("SELECT t.id AS task_id, e.evidence_ref, e.sha256 FROM engineering_tasks t JOIN engineering_task_evidence e ON e.task_id=t.id WHERE t.status IN ('verified','released') AND t.stale_reason IS NULL"):
            path = self.store.inside(self.store.get(r["evidence_ref"])["data"]["path"])
            seen = (path.stat().st_mtime_ns, path.stat().st_size) if path.is_file() else None
            if seen and self._seen.get((path, r["sha256"])) == seen:
                continue  # unchanged since it was last hashed
            if seen and sha256(path) == r["sha256"]:
                self._seen[path, r["sha256"]] = seen
                continue
            with self.store.tx():
                self._stale_task(r["task_id"], f"The evidence file of {r['evidence_ref']} {'changed after it was recorded' if seen else 'is missing'}")
