"""What the monitor sees: findings, the Claude Code hook log, the timeline and the operations report. It changes no design and no task."""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta

from .store import is_human, now

ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}
HOOKS = {"SubagentStart": "started", "SubagentStop": "stopped", "TaskCompleted": "task_completed", "TeammateIdle": "idle"}
WAIT_HOURS, AGENT_HOURS, LINES = 24, 6, 2000


class Monitor:
    def __init__(self, supervisor):
        self.eos, self.store = supervisor, supervisor.store

    # ---- findings -----------------------------------------------------------------------------
    def _look(self):
        """Every problem there is now, as (key, rule, severity, subject, detail, suggestion)."""
        eos, at = self.eos, datetime.now(UTC)
        hours = lambda text: (at - datetime.fromisoformat(text)).total_seconds() / 3600 if text else 0  # noqa: E731
        tasks = {t["id"]: t for t in eos.list()}
        names = eos.agent_names()
        for t in tasks.values():
            tid, state = t["id"], t["status"]
            if state in ("released", "cancelled"):
                if state == "released" and t["stale_reason"]:
                    yield f"released-stale:{tid}", "stale_release", "critical", tid, f"A released result is out of date: {t['stale_reason']}", "Decide whether the release still stands, and repeat the analysis on the new revision"
                continue
            if not is_human(t["human_owner"]):
                yield f"owner:{tid}", "no_human_owner", "medium", tid, f"The owner '{t['human_owner']}' is not a person in the form human:<name>", "Create the task again with a person as its owner"
            if t["accountable_agent"] not in names:
                yield f"agent:{tid}", "no_accountable_agent", "high", tid, f"{t['accountable_agent']} is not in the agent registry", "Cancel it and assign a registered specialist"
            if state in ("unknown", "requires_reconciliation"):
                yield f"unknown:{tid}", "unknown_outcome", "critical", tid, "The outcome is unknown, and the work may have taken effect", "Inspect the real program or file, then record what happened. Do not repeat the call"
            elif state == "failed":
                yield f"failed:{tid}", "failed_task", "high", tid, t["failure_reason"] or "The task failed", "Read its events, then retry it or cancel it"
            elif state in ("leased", "running") and not t["manual"] and hours(t["heartbeat_at"]) * 3600 > eos.lease_seconds * 0.8:
                yield f"heartbeat:{tid}", "stale_heartbeat", "high", tid, f"{t['lease_owner']} last reported at {t['heartbeat_at']}", "Check the agent. The task becomes unknown when its lease runs out"
            elif state == "awaiting_approval" and hours(t["waiting_since"]) > WAIT_HOURS:
                yield f"approval:{tid}", "waiting_for_person", "medium", tid, f"An approval has waited since {t['waiting_since']}", "Decide it on the Approvals page"
            elif state == "waiting_for_input":
                yield f"input:{tid}", "waiting_for_input", "medium", tid, t["blocked_reason"] or "Information is missing", "Supply the missing value or settle the requirement. Do not estimate it"
            elif state == "blocked" and (t["blocked_reason"] or "").startswith(("budget", "connector", "hold")):
                yield f"blocked:{tid}", "blocked", "medium", tid, t["blocked_reason"], "Raise the limit, set the connector up, or take the step over by hand"
            if t["stale_reason"] and state not in ("released", "cancelled"):
                yield f"stale:{tid}", "stale_evidence", "high", tid, t["stale_reason"], "Set the new baseline, which starts the work again"
            if t["deadline_at"] and state not in ("verified",) and datetime.fromisoformat(t["deadline_at"]) < at:
                yield f"deadline:{tid}", "overdue", "medium", tid, f"It was due at {t['deadline_at']}", "Change the priority or the deadline"
            for dep in t["dependencies"]:
                if tasks.get(dep, {}).get("status") in ("failed", "cancelled") and state not in ("verified",):
                    yield f"dependency:{tid}:{dep}", "dead_dependency", "high", tid, f"It waits for {dep}, which is {tasks[dep]['status']}", "Retry or replace that task, or remove the dependency"
            if state == "review_required":
                if gate := (eos.completion(tid) or {"completion_gate": "INSUFFICIENT_EVIDENCE"}).get("completion_gate"):
                    yield f"completion:{tid}", "incomplete_result", "high", tid, {"INSUFFICIENT_EVIDENCE": "It was reported as complete without usable evidence", "ACCEPTANCE_NOT_SHOWN": "Not every acceptance criterion was reported as passed"}.get(gate, gate), "Send it back with what is missing"
                last = self.store.rows("SELECT status,reviewer,created_at,note FROM engineering_reviews WHERE task_id=? AND status<>'superseded' ORDER BY id DESC LIMIT 1", tid)
                if not last:
                    yield f"review:{tid}", "no_reviewer", "high", tid, "Nobody is assigned to verify it", "Assign an independent reviewer"
                elif last[0]["status"] in ("rejected", "insufficient_evidence"):
                    yield f"rejected:{tid}", "failed_verification", "high", tid, f"{last[0]['reviewer']}: {last[0]['status'].replace('_', ' ')}. {last[0]['note']}"[:600], "Send it back with the reviewer's points, or cancel it"
                elif hours(last[0]["created_at"]) > WAIT_HOURS:
                    yield f"review-late:{tid}", "stalled_review", "medium", tid, f"{last[0]['reviewer']} has had it since {last[0]['created_at']}", "Start the review or assign somebody else"
        for c in eos.conflicts():
            yield "conflict:" + ":".join(c["tasks"]), "duplicate_or_conflict", "high", " / ".join(c["tasks"]), c["reason"], "Cancel one of them, or make one wait for the other"
        revisions = {}
        for a in eos.artifacts.list(status="proposed"):
            revisions.setdefault(a["name"], []).append(a)
        for name, found in revisions.items():
            if len({a["task_id"] for a in found}) > 1:
                yield f"revisions:{name}", "conflicting_revisions", "high", name, "Several tasks propose a new revision: " + ", ".join(f"{a['revision']} ({a['task_id']})" for a in found), "Decide which one goes on before either is verified"
        for r in eos.governance.releases():
            if r["status"] == "awaiting_decision" and (bad := [c for c in r["checks"] if not c["met"]]):
                yield f"release:{r['id']}", "release_not_ready", "high", r["id"], "; ".join(f"{c['check']}: {c['detail']}" for c in bad)[:600], "Meet the conditions, or reject the release"
        for q in eos.governance.requirements():
            if not q["resolved"]:
                yield f"requirement:{q['item']}", "open_requirement", "high", q["item"], q["detail"], "The engineering owner has to decide. Work that needs it waits"
        for h in self.store.rows("SELECT connector,state,error,drift FROM engineering_connector_health"):
            if h["state"] == "unreachable":
                yield f"connector:{h['connector']}", "connector_failed", "medium", h["connector"], h["error"], "Check the program and its settings under Tool connections"
            if h["drift"]:
                yield f"drift:{h['connector']}", "connector_changed", "high", h["connector"], f"Its tools changed since the last check. {h['drift']}", "Review its approval rules, then check it again"
        for r in self.store.rows("SELECT id,connector,tool FROM runs WHERE status='unknown' AND task_id IS NULL AND created_at>?", (at - timedelta(days=14)).isoformat(timespec="seconds")):
            yield f"run:{r['id']}", "unknown_call", "high", f"run {r['id']}", f"{r['connector']}: {r['tool']} gave no answer and may have taken effect", "Inspect the program before you repeat it"
        for a in self.activity():
            if a["open"] and hours(a["last_at"]) > AGENT_HOURS:
                yield f"session:{a['agent']}", "agent_never_stopped", "low", a["agent"], f"A Claude Code agent started at {a['last_at']} and its end was not seen", "Check that session. Its work is not recorded as complete"

    def refresh(self, errors=None) -> list[dict]:
        found = {k: (rule, severity, subject, detail, suggestion) for k, rule, severity, subject, detail, suggestion in self._look()}
        found |= {f"monitor:{k}": ("monitor_error", "high", k, v, "The monitor could not finish this check. See docs/ENGINEERINGOS_SUPERVISOR.md") for k, v in (errors or {}).items()}
        before, stamp, fresh = {r["key"]: r for r in self.store.rows("SELECT * FROM engineering_findings WHERE resolved_at IS NULL")}, now(), []
        with self.store.tx():
            for key, (rule, severity, subject, detail, suggestion) in found.items():
                if key not in before:
                    fresh.append((severity, subject, detail))
                self.store.db.execute("INSERT INTO engineering_findings VALUES(?,?,?,?,?,?,?,?,NULL) ON CONFLICT(key) DO UPDATE SET severity=excluded.severity,detail=excluded.detail,suggestion=excluded.suggestion,last_seen=excluded.last_seen,"
                                      "first_seen=CASE WHEN resolved_at IS NULL THEN first_seen ELSE excluded.first_seen END,resolved_at=NULL", (key, rule, severity, subject, str(detail)[:1000], suggestion, stamp, stamp))
            for key in before.keys() - found.keys():
                self.store.db.execute("UPDATE engineering_findings SET resolved_at=? WHERE key=?", (stamp, key))
        if critical := [f for f in fresh if f[0] == "critical"]:
            self.eos.alert("urgent", f"Engineering monitor: {critical[0][1]} needs you now." + (f" {len(critical) - 1} more." if len(critical) > 1 else ""))
        return self.open()

    def open(self) -> list[dict]:
        return sorted(self.store.rows("SELECT * FROM engineering_findings WHERE resolved_at IS NULL"), key=lambda f: (ORDER.get(f["severity"], 9), f["first_seen"], f["key"]))

    # ---- the hook log of Claude Code --------------------------------------------------------------
    def ingest_hooks(self) -> int:
        """Read new lines of the local hook log. The place is stored with the lines, so a restart neither skips nor repeats one."""
        path = self.store.workspace / ".aerora" / "engineering-agent-events.jsonl"
        if not path.is_file():
            return 0
        mark = self.store.setting("engineeringos.hooks", {"offset": 0, "head": ""})
        with path.open("rb") as f:
            head = hashlib.sha256(f.readline()).hexdigest()
            size = path.stat().st_size
            start = mark["offset"] if head == mark["head"] and mark["offset"] <= size else 0  # a new or shortened file is read from its start
            f.seek(start)
            lines, at = [], start
            for line in f:
                if not line.endswith(b"\n") or len(lines) >= LINES:
                    break  # a line that is still being written waits for the next pass
                lines.append((at, line))
                at += len(line)
        if at == mark["offset"] and head == mark["head"]:
            return 0
        kept = 0
        with self.store.tx():
            for offset, line in lines:
                try:
                    e = json.loads(line)
                    kind = HOOKS.get(e.get("event"))
                    stamp = datetime.fromisoformat(e["timestamp_utc"]).astimezone(UTC).isoformat(timespec="seconds")
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
                if not kind:
                    continue
                name = str(e.get("agent_type") or e.get("teammate_name") or "unknown")[:120]
                event_id = "hook:" + str(e.get("event_id") or hashlib.sha256(f"{offset}:".encode() + line).hexdigest())[:80]
                from .engineeringos import sanitize
                keep = sanitize({k: e[k] for k in ("agent_id", "task_id", "task_subject", "team_name", "reason") if k in e})
                kept += self.store.db.execute("INSERT OR IGNORE INTO engineering_agent_events VALUES(?,?,?,?,?,?,?)", (event_id, kind, name, str(e.get("session_id", ""))[:120], json.dumps(keep), stamp, now())).rowcount
            self.store.save_setting("engineeringos.hooks", {"offset": at, "head": head})
        return kept

    def activity(self) -> list[dict]:
        """The last sign of each agent in Claude Code. A start without a stop is open, which is not the same as working."""
        out = {}
        for r in self.store.rows("SELECT agent_name,event_type,occurred_at,payload FROM engineering_agent_events ORDER BY occurred_at, rowid"):
            a = out.setdefault(r["agent_name"], {"agent": r["agent_name"], "starts": 0, "stops": 0, "last_at": None, "_open": set()})
            who = json.loads(r["payload"]).get("agent_id", "")
            if r["event_type"] == "started":
                a["starts"] += 1
                a["_open"].add(who)
            elif r["event_type"] == "stopped":
                a["stops"] += 1
                a["_open"].discard(who)
            a["last_at"] = r["occurred_at"]
        return [{k: v for k, v in a.items() if k != "_open"} | {"open": len(a["_open"])} for a in out.values()]

    # ---- timeline and report --------------------------------------------------------------------------
    def timeline(self, *, agent=None, domain=None, task=None, connector=None, type=None, severity=None, since=None, until=None, limit=200) -> list[dict]:
        sql, params = "SELECT e.*, t.accountable_agent AS agent, t.domain, t.title FROM engineering_events e JOIN engineering_tasks t ON t.id=e.task_id WHERE 1=1", []
        for clause, value in (("t.accountable_agent=?", agent), ("t.domain=?", domain), ("e.task_id=?", task), ("json_extract(e.payload,'$.connector')=?", connector), ("e.severity=?", severity), ("e.occurred_at>=?", since), ("e.occurred_at<=?", until)):
            if value:
                sql += f" AND {clause}"; params.append(value)
        limit, kinds = min(max(int(limit), 1), 1000), [k for k in str(type or "").split(",") if k]
        if kinds:
            sql += f" AND e.event_type IN ({','.join('?' * len(kinds))})"; params += kinds
        rows = [r | {"payload": json.loads(r["payload"]), "title": r["title"] or None} for r in self.store.rows(sql + " ORDER BY e.occurred_at DESC, e.rowid DESC LIMIT ?", *params, limit)]
        if not (domain or task or connector) and severity in (None, "", "info"):
            sql, params = "SELECT * FROM engineering_agent_events WHERE 1=1", []
            for clause, value in (("agent_name=?", agent), ("occurred_at>=?", since), ("occurred_at<=?", until)):
                if value:
                    sql += f" AND {clause}"; params.append(value)
            if kinds:
                sql += f" AND event_type IN ({','.join('?' * len(kinds))})"; params += kinds
            rows += [{"event_id": r["event_id"], "task_id": None, "event_type": r["event_type"], "actor": f"claude-code:{r['agent_name']}", "agent": r["agent_name"], "domain": "", "title": None, "occurred_at": r["occurred_at"],
                      "severity": "info", "source": "hook", "payload": json.loads(r["payload"])} for r in self.store.rows(sql + " ORDER BY occurred_at DESC LIMIT ?", *params, limit)]
            rows = sorted(rows, key=lambda r: r["occurred_at"], reverse=True)[:limit]
        return rows

    def report(self, connectors=()) -> dict:
        """Counts and lists from the records, with the ID of everything it mentions. It gives no score."""
        eos, tasks = self.eos, self.eos.list()
        pick = lambda *states: [{k: t[k] for k in ("id", "title", "accountable_agent", "status", "blocked_reason", "failure_reason", "stale_reason")} for t in tasks if t["status"] in states]  # noqa: E731
        count, agents = {}, {}
        for t in tasks:
            count[t["status"]] = count.get(t["status"], 0) + 1
            a = agents.setdefault(t["accountable_agent"], {"agent": t["accountable_agent"], "tasks": 0, "verified": 0, "failed": 0, "spent_usd": 0.0, "tool_calls": 0})
            a["tasks"] += 1
            a["verified"] += t["status"] in ("verified", "released")
            a["failed"] += t["status"] == "failed"
            a["spent_usd"] = round(a["spent_usd"] + t["spent_usd"], 4)
            a["tool_calls"] += t["tool_calls"]
        at, findings = now(), self.open()
        took = sum(max(0, (datetime.fromisoformat(t["completed_at"] or at) - datetime.fromisoformat(t["started_at"])).total_seconds() - t["waited_seconds"]) for t in tasks if t["started_at"])
        return {"made_at": now(), "supervisor": eos.status(), "counts": count, "workflows": [{k: w[k] for k in ("id", "name", "status")} for w in eos.workflows() if w["status"] != "released"],
                "agents": sorted(agents.values(), key=lambda a: -a["tasks"]), "blocked": pick("blocked"), "waiting_for_input": pick("waiting_for_input"), "failed": pick("failed"), "unknown": pick("unknown", "requires_reconciliation"),
                "awaiting_approval": self.store.rows("SELECT id,connector,tool,risk,task_id,created_at FROM runs WHERE status='pending' ORDER BY id"), "reviews": [{k: r[k] for k in ("id", "task_id", "reviewer", "created_at")} for r in eos.reviews("queued")],
                "stale_tasks": [{"id": t["id"], "reason": t["stale_reason"]} for t in tasks if t["stale_reason"]], "stale_artifacts": [{k: a[k] for k in ("id", "name", "revision", "stale_reason")} for a in eos.artifacts.list(status="stale")],
                "budget": {"spent_usd": round(sum(t["spent_usd"] for t in tasks), 4), "tool_calls": sum(t["tool_calls"] for t in tasks), "work_seconds": round(took)},
                "connectors": [{k: c[k] for k in ("id", "label", "health", "last_successful_run")} for c in connectors], "risks": findings,
                "decisions": [{"kind": "requirement", "id": q["item"], "what": q["detail"]} for q in eos.governance.requirements() if not q["resolved"]]
                + [{"kind": "release", "id": r["id"], "what": r["subject"]} for r in eos.governance.releases() if r["status"] == "awaiting_decision"]
                + [{"kind": "reconcile", "id": t["id"], "what": t["title"]} for t in tasks if t["status"] in ("unknown", "requires_reconciliation")],
                "next_actions": [{"subject": f["subject"], "action": f["suggestion"]} for f in findings[:10]]}


