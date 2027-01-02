"""Persistent task and event foundation for engineering supervision.

This service records orchestration state. It does not execute specialist agents
or connector tools; those remain owned by Agents and Hub respectively.
"""
from __future__ import annotations

import json
import uuid
import asyncio
import math
import os
import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .errors import RuleError
from .store import Store, is_human, now

TASK_STATES = {"queued", "leased", "running", "cancel_requested", "review_required", "blocked", "completed", "failed", "unknown", "cancelled"}
EVENT_TYPES = {"started", "progress", "tool_requested", "tool_completed", "completed", "failed", "idle", "timeout", "review_requested", "review_completed", "cancelled"}
REQUIRED_CONTRACT = ("inputs", "assumptions", "acceptance", "verification", "outputs", "tool_allowlist", "risk", "budget", "timeout_seconds", "approvals", "rollback")


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _dt(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


class EngineeringSupervisor:
    """Durable task leases, lifecycle events and independent review assignments."""

    def __init__(self, store: Store, lease_seconds: int = 300, alert=None, poll_seconds: int = 20, standby: bool = False):
        self.store, self.lease_seconds = store, lease_seconds
        self.alert, self.poll_seconds, self._task = alert or (lambda priority, message: None), poll_seconds, None
        self._process_lock, self.standby = None, standby

    def _acquire_process_lock(self):
        """Allow exactly one embedded or standalone monitor per SQLite database."""
        db_path = self.store.db.execute("PRAGMA database_list").fetchone()[2]
        if not db_path:
            return True  # in-memory stores are isolated to this process
        lock_path = Path(db_path + ".engineeringos.lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(lock_path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0, os.SEEK_END)
                if handle.tell() == 0:
                    handle.write(b"\0")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (OSError, BlockingIOError):
            handle.close()
            return False
        self._process_lock = handle
        return True

    def _release_process_lock(self):
        handle, self._process_lock = self._process_lock, None
        if not handle:
            return
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()

    def registry(self):
        path = self.store.workspace / "config" / "engineering-agents.json"
        if not path.is_file():
            return {"status": "unavailable", "agents": [], "in_app_roles": []}
        manifest = json.loads(path.read_text(encoding="utf-8"))
        if manifest.get("scope") != "engineering-only" or manifest.get("agent_count") != len(manifest.get("agents", [])):
            raise RuleError("Engineering agent registry manifest is invalid")
        agents, seen = [], set()
        for spec in manifest["agents"]:
            name = spec.get("name", "")
            if not name or name in seen:
                raise RuleError("Engineering agent registry contains a missing or duplicate name")
            seen.add(name)
            if name != manifest.get("supervisor") and spec.get("supervisor") != manifest.get("supervisor"):
                raise RuleError(f"Agent {name} is not assigned to the CTO supervisor")
            definition = self.store.workspace / ".claude" / "agents" / f"{name}.md"
            agents.append({"name": name, "department": spec.get("department", ""), "description": spec.get("description", ""),
                           "supervisor": spec.get("supervisor"), "skills": spec.get("skills", []),
                           "preferred_connectors": spec.get("preferred_connectors", []),
                           "definition_available": definition.is_file(), "execution_backend": "claude-code-definition" if definition.is_file() else "unavailable",
                           "runtime_verified": False})
        in_app_path = self.store.workspace / "config" / "agents.json"
        roles = list(json.loads(in_app_path.read_text(encoding="utf-8")).get("roles", {})) if in_app_path.is_file() else []
        return {"status": "loaded", "supervisor": manifest["supervisor"], "agent_count": len(agents), "agents": agents,
                "in_app_roles": [{"name": name, "runtime": "Aerora Agents", "configured": True, "runtime_verified": False} for name in roles]}

    def issue_agent_token(self, actor, agent_name):
        if not is_human(actor):
            raise RuleError("Only a person can issue a specialist identity token")
        if agent_name not in {agent["name"] for agent in self.registry()["agents"]}:
            raise RuleError(f"Unknown engineering agent '{agent_name}'")
        token, token_id, stamp = secrets.token_urlsafe(32), "EAT-" + uuid.uuid4().hex[:12].upper(), now()
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        with self.store.tx():
            self.store.db.execute("INSERT INTO engineering_agent_tokens(token_id,agent_name,token_hash,created_by,created_at) VALUES(?,?,?,?,?)",
                                  (token_id, agent_name, digest, actor, stamp))
            self.store.log(actor, "engineering-agent-token-issue", token_id, {"agent": agent_name})
        return {"token_id": token_id, "agent_name": agent_name, "token": token, "created_at": stamp}

    def list_agent_tokens(self, actor):
        if not is_human(actor):
            raise RuleError("Only a person can inspect specialist identity tokens")
        return self.store.rows("SELECT token_id,agent_name,created_by,created_at,revoked_at FROM engineering_agent_tokens ORDER BY created_at DESC")

    def revoke_agent_token(self, actor, token_id):
        if not is_human(actor):
            raise RuleError("Only a person can revoke a specialist identity token")
        rows = self.store.rows("SELECT agent_name,revoked_at FROM engineering_agent_tokens WHERE token_id=?", token_id)
        if not rows:
            raise KeyError(token_id)
        if not rows[0]["revoked_at"]:
            stamp = now()
            with self.store.tx():
                self.store.db.execute("UPDATE engineering_agent_tokens SET revoked_at=? WHERE token_id=?", (stamp, token_id))
                self.store.log(actor, "engineering-agent-token-revoke", token_id, {"agent": rows[0]["agent_name"]})
        return {"token_id": token_id, "agent_name": rows[0]["agent_name"], "revoked": True}

    def agent_for_token(self, token):
        if not token:
            return None
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        rows = self.store.rows("SELECT agent_name FROM engineering_agent_tokens WHERE token_hash=? AND revoked_at IS NULL", digest)
        return rows[0]["agent_name"] if rows else None

    def _row(self, task_id):
        rows = self.store.rows("SELECT * FROM engineering_tasks WHERE id=?", task_id)
        if not rows:
            raise KeyError(task_id)
        r = rows[0]
        for key in ("dependencies", "contract"):
            r[key] = json.loads(r[key])
        r["evidence"] = self.store.rows("SELECT evidence_ref,sha256,role,attached_by,attached_at FROM engineering_task_evidence WHERE task_id=? ORDER BY attached_at,evidence_ref", task_id)
        r["spent_usd"] = sum(float(json.loads(e["payload"]).get("cost_usd", 0) or 0) for e in self.store.rows("SELECT payload FROM engineering_events WHERE task_id=? AND event_type='tool_completed'", task_id))
        return r

    @staticmethod
    def _actor_agent(actor):
        if not actor.startswith("agent:"):
            return None
        return actor.removeprefix("agent:").rsplit("/", 1)[-1]

    def list(self):
        return [self._row(r["id"]) for r in self.store.rows("SELECT id FROM engineering_tasks ORDER BY created_at DESC")]

    def get(self, task_id):
        return self._row(task_id)

    def create(self, actor, *, objective, accountable_agent, requesting_agent="aerora-cto", human_owner, baseline=None,
               dependencies=(), contract=None):
        actor_agent = self._actor_agent(actor)
        if not is_human(actor) and actor_agent != "aerora-cto":
            raise RuleError("Only a person or the CTO supervisor may assign EngineeringOS tasks")
        objective = str(objective or "").strip()
        if not objective or not accountable_agent or not human_owner:
            raise RuleError("Objective, accountable agent and human owner are required")
        if contract is not None and not isinstance(contract, dict):
            raise RuleError("Task contract must be an object")
        contract = dict(contract or {})
        missing = [k for k in REQUIRED_CONTRACT if k not in contract]
        if missing:
            raise RuleError("Task contract is missing: " + ", ".join(missing))
        registry = self.registry()
        registered = {x["name"] for x in registry["agents"]}
        if accountable_agent not in registered or requesting_agent not in registered:
            raise RuleError("Accountable and requesting agents must exist in the engineering registry")
        if not isinstance(baseline or {}, dict):
            raise RuleError("Task baseline must be an object containing exact source revisions")
        if not baseline:
            raise RuleError("Task baseline must contain at least one exact source revision")
        if any(not isinstance(source, str) or not source.strip() or not revision for source, revision in baseline.items()):
            raise RuleError("Each task baseline source must have a non-empty exact revision")
        if not isinstance(dependencies, (list, tuple)):
            raise RuleError("Task dependencies must be a list of task IDs")
        if not isinstance(contract["budget"], dict) or not isinstance(contract["inputs"], (dict, list)):
            raise RuleError("Task budget must be an object and task inputs must be an object or list")
        for key in ("assumptions", "acceptance", "outputs", "tool_allowlist", "approvals"):
            if not isinstance(contract[key], list):
                raise RuleError(f"Task contract field '{key}' must be a list")
        if not contract["acceptance"] or not contract["outputs"] or not str(contract["verification"]).strip() or not str(contract["rollback"]).strip():
            raise RuleError("Task acceptance, verification, output and rollback requirements cannot be empty")
        if any(not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0 for value in contract["budget"].values()):
            raise RuleError("Task budget limits must be non-negative numbers")
        if any(not isinstance(x, str) for key in ("tool_allowlist", "approvals") for x in contract[key]):
            raise RuleError("Tool allowlist and approval entries must be strings")
        try:
            timeout = int(contract["timeout_seconds"])
        except (TypeError, ValueError):
            raise RuleError("Task timeout_seconds must be a positive integer") from None
        if timeout < 1 or timeout > 7 * 24 * 3600:
            raise RuleError("Task timeout_seconds must be between 1 second and 7 days")
        if contract["risk"] not in ("read", "write", "critical", "deny"):
            raise RuleError("Task risk must be read, write, critical or deny")
        deps = list(dict.fromkeys(str(x) for x in dependencies))
        if any(x == "" for x in deps):
            raise RuleError("Dependency IDs must be non-empty")
        for dep in deps:
            if not self.store.rows("SELECT id FROM engineering_tasks WHERE id=?", dep):
                raise RuleError(f"Unknown dependency '{dep}'")
        baseline = baseline or {}
        task_id, stamp = "ENG-" + uuid.uuid4().hex[:12].upper(), now()
        with self.store.tx():
            self.store.db.execute("INSERT INTO engineering_tasks(id,objective,accountable_agent,requesting_agent,human_owner,status,baseline,dependencies,contract,created_by,created_at,updated_at) VALUES(?,?,?,?,?,'queued',?,?,?,?,?,?)",
                                  (task_id, objective, accountable_agent, requesting_agent, human_owner, _json(baseline or {}), _json(deps), _json(contract), actor, stamp, stamp))
            self.store.log(actor, "engineering-task-create", task_id, {"owner": accountable_agent, "dependencies": deps})
        return self.get(task_id)

    def claim(self, actor, task_id, agent, lease_seconds=None):
        if not agent:
            raise RuleError("An agent name is required")
        duration = min(max(int(lease_seconds or self.lease_seconds), 30), 3600)
        stamp, until = datetime.now(UTC), datetime.now(UTC) + timedelta(seconds=duration)
        with self.store.tx():
            task = self._row(task_id)
            if task["accountable_agent"] != agent:
                raise RuleError(f"Task {task_id} is assigned to {task['accountable_agent']}")
            actor_agent = self._actor_agent(actor)
            if actor_agent and actor_agent not in (agent, task["requesting_agent"]):
                raise RuleError("An agent may claim only its own task or a task it requested")
            if task["status"] not in ("queued", "leased", "running"):
                raise RuleError(f"Task {task_id} is {task['status']} and cannot be claimed")
            for dep in task["dependencies"]:
                if self._row(dep)["status"] != "completed":
                    raise RuleError(f"Task is blocked by incomplete dependency {dep}")
            if task["lease_owner"] and task["lease_owner"] != agent and task["lease_until"] and _dt(task["lease_until"]) > stamp:
                raise RuleError(f"Task is leased by {task['lease_owner']}")
            self.store.db.execute("UPDATE engineering_tasks SET status='leased',lease_owner=?,lease_until=?,heartbeat_at=?,updated_at=?,revision=revision+1 WHERE id=?",
                                  (agent, until.isoformat(timespec="seconds"), stamp.isoformat(timespec="seconds"), stamp.isoformat(timespec="seconds"), task_id))
            self.store.log(actor, "engineering-task-lease", task_id, {"agent": agent, "lease_until": until.isoformat(timespec="seconds")})
        return self.get(task_id)

    def heartbeat(self, actor, task_id, agent):
        stamp = datetime.now(UTC)
        task = self._row(task_id)
        if task["lease_owner"] != agent or not task["lease_until"] or _dt(task["lease_until"]) <= stamp:
            raise RuleError("The task lease is missing or expired")
        if task["status"] == "cancel_requested":
            raise RuleError("Task cancellation was requested; stop safely and report the final state")
        if task["status"] not in ("leased", "running"):
            raise RuleError(f"Task is {task['status']}; its lease cannot be renewed")
        until = stamp + timedelta(seconds=self.lease_seconds)
        with self.store.tx():
            self.store.db.execute("UPDATE engineering_tasks SET status='running',lease_until=?,heartbeat_at=?,updated_at=? WHERE id=?",
                                  (until.isoformat(timespec="seconds"), stamp.isoformat(timespec="seconds"), stamp.isoformat(timespec="seconds"), task_id))
        return self.get(task_id)

    def ingest(self, actor, task_id, event_id, event_type, payload=None, occurred_at=None):
        if event_type not in EVENT_TYPES:
            raise RuleError(f"Unknown engineering event type '{event_type}'")
        if not event_id:
            raise RuleError("A stable event ID is required for deduplication")
        task = self._row(task_id)
        actor_agent = self._actor_agent(actor)
        if actor_agent and actor_agent not in (task["accountable_agent"], task["requesting_agent"]):
            raise RuleError("An agent may report events only for its own task or a task it requested")
        if payload is not None and not isinstance(payload, dict):
            raise RuleError("Engineering event payload must be an object")
        payload = dict(payload or {})
        stamp = occurred_at or now()
        try:
            event_time = _dt(stamp)
        except (TypeError, ValueError):
            raise RuleError("Event occurred_at must be an ISO 8601 timestamp") from None
        with self.store.tx():
            task = self._row(task_id)
            cur = self.store.db.execute("INSERT OR IGNORE INTO engineering_events(event_id,task_id,event_type,actor,payload,occurred_at,received_at) VALUES(?,?,?,?,?,?,?)",
                                        (event_id, task_id, event_type, actor, _json(payload), stamp, now()))
            if cur.rowcount:
                if event_type == "tool_completed":
                    cost = payload.get("cost_usd", 0)
                    if not isinstance(cost, (int, float)) or not math.isfinite(cost) or cost < 0:
                        raise RuleError("Tool completion cost_usd must be a non-negative number")
                    task["spent_usd"] += float(cost)
                    limit = task["contract"].get("budget", {}).get("usd")
                    if limit is not None and task["spent_usd"] > limit:
                        payload["budget_gate"] = "OVER_BUDGET"
                        self.store.db.execute("UPDATE engineering_events SET payload=? WHERE event_id=?", (_json(payload), event_id))
                attachments_valid = True
                if event_type == "completed" and isinstance(payload.get("evidence_ids"), list):
                    for ref in payload["evidence_ids"]:
                        try:
                            self.attach_evidence(actor, task_id, ref)
                        except (KeyError, RuleError, TypeError):
                            attachments_valid = False
                if event_type == "completed" and (not payload.get("evidence_ids") or not payload.get("artifact_hashes") or
                                                    not attachments_valid or not self._valid_evidence(task_id, payload.get("evidence_ids", []), payload.get("artifact_hashes", []))):
                    payload["completion_gate"] = "INSUFFICIENT_EVIDENCE"
                    self.store.db.execute("UPDATE engineering_events SET payload=? WHERE event_id=?", (_json(payload), event_id))
                status = {"started": "running", "completed": "review_required", "failed": "failed", "timeout": "unknown", "review_requested": "review_required", "cancelled": "cancelled"}.get(event_type)
                if payload.get("budget_gate") == "OVER_BUDGET":
                    status = "blocked"
                allowed = {
                    "started": {"queued", "leased", "running"},
                    "progress": {"leased", "running"}, "tool_requested": {"leased", "running"}, "tool_completed": {"leased", "running"}, "idle": {"leased", "running"},
                    "completed": {"leased", "running"}, "failed": {"leased", "running", "cancel_requested"}, "timeout": {"leased", "running", "cancel_requested"},
                    "review_requested": {"running", "review_required"}, "cancelled": {"leased", "running", "cancel_requested"},
                }
                if task["status"] not in allowed.get(event_type, set()) or event_time < _dt(task["created_at"]):
                    payload["state_note"] = "Late event retained; task state requires reconciliation"
                    self.store.db.execute("UPDATE engineering_events SET payload=? WHERE event_id=?", (_json(payload), event_id))
                    status = None
                if status:
                    if status in ("blocked", "review_required", "failed", "unknown", "cancelled"):
                        self.store.db.execute("UPDATE engineering_tasks SET status=?,lease_owner=NULL,lease_until=NULL,updated_at=?,revision=revision+1 WHERE id=?", (status, now(), task_id))
                    else:
                        self.store.db.execute("UPDATE engineering_tasks SET status=?,updated_at=?,revision=revision+1 WHERE id=?", (status, now(), task_id))
                if event_type in ("started", "progress", "tool_requested", "tool_completed", "idle"):
                    self.store.db.execute("UPDATE engineering_tasks SET heartbeat_at=?,updated_at=? WHERE id=?", (now(), now(), task_id))
                self.store.log(actor, "engineering-event", task_id, {"event_id": event_id, "type": event_type})
        return {"accepted": bool(cur.rowcount), "event_id": event_id}

    def events(self, task_id=None):
        sql, params = "SELECT * FROM engineering_events", []
        if task_id:
            self._row(task_id)
            sql += " WHERE task_id=?"; params.append(task_id)
        return [dict(r) | {"payload": json.loads(r["payload"])} for r in self.store.rows(sql + " ORDER BY occurred_at,event_id", *params)]

    def attach_evidence(self, actor, task_id, evidence_ref, role="output"):
        if role not in ("input", "output", "verification", "artifact"):
            raise RuleError("Evidence role must be input, output, verification or artifact")
        task = self._row(task_id)
        actor_agent = self._actor_agent(actor)
        if not is_human(actor) and actor_agent not in (task["accountable_agent"], task["requesting_agent"]):
            raise RuleError("Only the task owner, requesting supervisor or a human can attach task evidence")
        item = self.store.get(evidence_ref)
        if item["kind"] != "evidence":
            raise RuleError("Engineering task evidence must reference an Aerora evidence record")
        self.store.check_evidence(item)
        stamp, digest = now(), item["data"]["sha256"]
        with self.store.tx():
            self.store.db.execute("INSERT INTO engineering_task_evidence(task_id,evidence_ref,sha256,role,attached_by,attached_at) VALUES(?,?,?,?,?,?) ON CONFLICT(task_id,evidence_ref,role) DO UPDATE SET sha256=excluded.sha256,attached_by=excluded.attached_by,attached_at=excluded.attached_at",
                                  (task_id, evidence_ref, digest, role, actor, stamp))
            self.store.log(actor, "engineering-task-evidence", task_id, {"evidence": evidence_ref, "sha256": digest, "role": role})
        return {"task_id": task_id, "evidence_ref": evidence_ref, "sha256": digest, "role": role, "attached_at": stamp}

    def _valid_evidence(self, task_id, evidence_ids, artifact_hashes):
        if not isinstance(evidence_ids, list) or not isinstance(artifact_hashes, list):
            return False
        if any(not isinstance(x, str) for x in [*evidence_ids, *artifact_hashes]):
            return False
        evidence = []
        for value in dict.fromkeys([*evidence_ids, *artifact_hashes]):
            digest = value.removeprefix("sha256:")
            if value.startswith("EVD-"):
                try:
                    item = self.store.get(value)
                except KeyError:
                    return False
                if item["kind"] != "evidence":
                    return False
            else:
                item = next((r for r in self.store.items("evidence") if r["data"].get("sha256") == digest), None)
                if not item:
                    return False
            try:
                self.store.check_evidence(item)
            except (RuleError, KeyError):
                return False
            evidence.append(item)
        attached = self.store.rows("SELECT evidence_ref,sha256 FROM engineering_task_evidence WHERE task_id=?", task_id)
        hashes, refs = {x["sha256"] for x in attached}, {x["evidence_ref"] for x in attached}
        return bool(evidence) and all(x in refs for x in evidence_ids) and all(x in refs or x.removeprefix("sha256:") in hashes for x in artifact_hashes)

    def request_review(self, actor, task_id, reviewer, evidence=(), note=""):
        task = self._row(task_id)
        if not reviewer or reviewer == task["accountable_agent"]:
            raise RuleError("Independent review requires a different reviewer")
        stamp = now()
        with self.store.tx():
            rid = self.store.db.execute("INSERT INTO engineering_reviews(task_id,reviewer,status,evidence,note,created_at,updated_at) VALUES(?,?,'queued',?,?,?,?)",
                                        (task_id, reviewer, _json(list(evidence)), note, stamp, stamp)).lastrowid
            self.store.db.execute("UPDATE engineering_tasks SET status='review_required',lease_owner=NULL,lease_until=NULL,updated_at=? WHERE id=?", (stamp, task_id))
            self.store.log(actor, "engineering-review-request", task_id, {"review_id": rid, "reviewer": reviewer})
        return self.review(rid)

    def decide_review(self, actor, review_id, result, evidence=(), note=""):
        if result not in ("verified", "rejected", "insufficient_evidence"):
            raise RuleError("Review result must be verified, rejected or insufficient_evidence")
        review = self.review(review_id)
        if actor != review["reviewer"] and not actor.endswith("/" + review["reviewer"]):
            raise RuleError("Only the assigned independent reviewer may submit this review")
        if not isinstance(evidence, (list, tuple)) or any(not isinstance(x, str) for x in evidence):
            raise RuleError("Review evidence must be a list of evidence IDs or artifact hashes")
        evidence = list(evidence)
        if result == "verified" and not evidence:
            raise RuleError("Verification requires evidence IDs or artifact hashes")
        if result == "verified" and not self._valid_evidence(review["task_id"], evidence, evidence):
            raise RuleError("Verification evidence is missing, stale or does not match a recorded evidence hash")
        stamp = now()
        with self.store.tx():
            self.store.db.execute("UPDATE engineering_reviews SET status=?,evidence=?,note=?,updated_at=? WHERE id=? AND status='queued'",
                                  (result, _json(evidence), note, stamp, review_id))
            if result == "verified":
                self.store.db.execute("UPDATE engineering_tasks SET status='completed',lease_owner=NULL,lease_until=NULL,updated_at=?,revision=revision+1 WHERE id=?", (stamp, review["task_id"]))
            elif result == "rejected":
                self.store.db.execute("UPDATE engineering_tasks SET status='review_required',lease_owner=NULL,lease_until=NULL,updated_at=? WHERE id=?", (stamp, review["task_id"]))
            self.store.log(actor, "engineering-review-result", review["task_id"], {"review_id": review_id, "result": result, "evidence": evidence})
        return self.review(review_id)

    def review(self, review_id):
        rows = self.store.rows("SELECT * FROM engineering_reviews WHERE id=?", review_id)
        if not rows:
            raise KeyError(review_id)
        r = rows[0]; r["evidence"] = json.loads(r["evidence"])
        return r

    def reviews(self, status=None):
        sql, params = "SELECT id FROM engineering_reviews", []
        if status:
            sql += " WHERE status=?"; params.append(status)
        return [self.review(r["id"]) for r in self.store.rows(sql + " ORDER BY created_at DESC", *params)]

    def expire_leases(self):
        stamp = datetime.now(UTC)
        expired = [r["id"] for r in self.store.rows("SELECT id FROM engineering_tasks WHERE status IN ('leased','running') AND lease_until IS NOT NULL AND lease_until<?", stamp.isoformat(timespec="seconds"))]
        for task_id in expired:
            self.ingest("system:engineering-supervisor", task_id, "lease-expired:" + task_id + ":" + stamp.strftime("%Y%m%d%H%M%S"), "timeout", {"reason": "lease expired"})
        return expired

    def cancel(self, actor, task_id, note=""):
        task = self._row(task_id)
        actor_agent = self._actor_agent(actor)
        if not is_human(actor) and actor_agent != task["requesting_agent"]:
            raise RuleError("Only the human owner or requesting supervisor may cancel this task")
        if task["status"] in ("completed", "failed", "cancelled"):
            raise RuleError(f"Task is already {task['status']}")
        active = task["status"] in ("leased", "running")
        result = "cancel_requested" if active else "cancelled"
        with self.store.tx():
            self.store.db.execute("UPDATE engineering_tasks SET status=?,lease_owner=CASE WHEN ?='cancelled' THEN NULL ELSE lease_owner END,lease_until=CASE WHEN ?='cancelled' THEN NULL ELSE lease_until END,updated_at=?,revision=revision+1 WHERE id=?",
                                  (result, result, result, now(), task_id))
            self.store.log(actor, "engineering-task-cancel", task_id, {"status": result, "note": note})
        return self.get(task_id)

    def reconcile(self, actor, task_id, outcome, evidence_ids=(), artifact_hashes=(), note=""):
        if not is_human(actor):
            raise RuleError("Only a person can reconcile an unknown task outcome")
        if outcome not in ("no_effect", "effect_confirmed", "still_unknown"):
            raise RuleError("Reconciliation outcome must be no_effect, effect_confirmed or still_unknown")
        task = self._row(task_id)
        if task["status"] != "unknown":
            raise RuleError("Only an unknown task can be reconciled")
        if outcome == "effect_confirmed" and not self._valid_evidence(task_id, evidence_ids, artifact_hashes):
            raise RuleError("Confirmed task effects require current evidence IDs and artifact hashes")
        state = {"no_effect": "queued", "effect_confirmed": "review_required", "still_unknown": "unknown"}[outcome]
        with self.store.tx():
            self.store.db.execute("UPDATE engineering_tasks SET status=?,lease_owner=NULL,lease_until=NULL,updated_at=?,revision=revision+1 WHERE id=?",
                                  (state, now(), task_id))
            self.store.log(actor, "engineering-task-reconcile", task_id, {"outcome": outcome, "evidence_ids": evidence_ids, "artifact_hashes": artifact_hashes, "note": note})
            event_id = "reconcile:" + uuid.uuid4().hex
            self.store.db.execute("INSERT INTO engineering_events(event_id,task_id,event_type,actor,payload,occurred_at,received_at) VALUES(?,?,?,?,?,?,?)",
                                  (event_id, task_id, "progress", actor, _json({"reconciliation": outcome, "note": note}), now(), now()))
        return self.get(task_id)

    def conflicts(self):
        active = [t for t in self.list() if t["status"] in ("queued", "leased", "running", "review_required", "unknown")]
        out = []
        for index, left in enumerate(active):
            for right in active[index + 1:]:
                same_objective = " ".join(left["objective"].casefold().split()) == " ".join(right["objective"].casefold().split())
                same_baseline = left["baseline"] == right["baseline"]
                if same_objective and same_baseline:
                    out.append({"tasks": [left["id"], right["id"]], "reason": "duplicate objective on the same baseline"})
        return out

    def workflow_templates(self):
        path = self.store.workspace / "config" / "engineering-workflows.json"
        if not path.is_file():
            return []
        config = json.loads(path.read_text(encoding="utf-8"))
        return config.get("workflows", [])

    def workflows(self):
        results = []
        for row in self.store.rows("SELECT * FROM engineering_workflows ORDER BY created_at DESC"):
            row["baseline"], row["inputs"], row["task_ids"] = json.loads(row["baseline"]), json.loads(row["inputs"]), json.loads(row["task_ids"])
            results.append(row)
        return results

    def run_workflow(self, actor, template_id, human_owner, baseline, inputs):
        actor_agent = self._actor_agent(actor)
        if not is_human(actor) and actor_agent != "aerora-cto":
            raise RuleError("Only a person or the CTO supervisor may create an EngineeringOS workflow")
        templates = {t["id"]: t for t in self.workflow_templates()}
        if template_id not in templates:
            raise RuleError(f"Unknown engineering workflow '{template_id}'")
        template = templates[template_id]
        if not isinstance(inputs, dict) or not isinstance(baseline, dict):
            raise RuleError("Workflow inputs and baseline must be objects")
        missing = [key for key in template.get("required_inputs", []) if not inputs.get(key)]
        if missing:
            raise RuleError("Workflow is blocked until these inputs are supplied: " + ", ".join(missing))
        names = {a["name"] for a in self.registry()["agents"]}
        if any(step["agent"] not in names for step in template["steps"]):
            raise RuleError("Workflow template refers to an agent that is not in the registry")
        workflow_id = "EWF-" + uuid.uuid4().hex[:12].upper()
        task_ids, step_ids = [], {}
        stamp = now()
        with self.store.tx():
            self.store.db.execute("INSERT INTO engineering_workflows(id,template_id,template_revision,status,baseline,inputs,task_ids,created_by,created_at,updated_at) VALUES(?,?,?,'active',?,?,?,?,?,?)",
                                  (workflow_id, template_id, template.get("revision", "1"), _json(baseline), _json(inputs), "[]", actor, stamp, stamp))
            for step in template["steps"]:
                dependencies = []
                for dep_name in step.get("depends_on", []):
                    if dep_name not in step_ids:
                        raise RuleError(f"Workflow {template_id} has a missing or out-of-order dependency {dep_name}")
                    dependencies.append(step_ids[dep_name])
                contract = {"inputs": {"baseline": baseline, **inputs}, "assumptions": [], "acceptance": [step["objective"]],
                            "verification": step["verification"], "outputs": step["outputs"], "tool_allowlist": step["tools"],
                            "risk": step["risk"], "budget": step["budget"], "timeout_seconds": step["timeout_seconds"],
                            "approvals": step["approvals"], "rollback": step["rollback"],
                            "workflow_id": workflow_id, "workflow_step": step["id"]}
                task = self.create(actor, objective=step["objective"], accountable_agent=step["agent"], requesting_agent="aerora-cto",
                                   human_owner=human_owner, baseline=baseline, dependencies=dependencies, contract=contract)
                task_ids.append(task["id"]); step_ids[step["id"]] = task["id"]
                if dependencies:
                    self.store.db.execute("UPDATE engineering_tasks SET status='blocked' WHERE id=?", (task["id"],))
            self.store.db.execute("UPDATE engineering_workflows SET task_ids=?,updated_at=? WHERE id=?", (_json(task_ids), now(), workflow_id))
            self.store.log(actor, "engineering-workflow-create", workflow_id, {"template": template_id, "tasks": task_ids, "baseline": baseline})
        return next(w for w in self.workflows() if w["id"] == workflow_id)

    def tick(self):
        expired = self.expire_leases()
        deadlines = []
        for task in self.list():
            if task["status"] not in ("leased", "running"):
                continue
            starts = self.store.rows("SELECT occurred_at FROM engineering_events WHERE task_id=? AND event_type='started' ORDER BY occurred_at LIMIT 1", task["id"])
            if not starts:
                continue
            try:
                start_at = _dt(starts[0]["occurred_at"])
            except (TypeError, ValueError):
                continue
            if datetime.now(UTC) - start_at >= timedelta(seconds=int(task["contract"]["timeout_seconds"])):
                result = self.ingest("system:engineering-supervisor", task["id"], "deadline:" + task["id"], "timeout", {"reason": "task execution deadline exceeded"})
                if result["accepted"]:
                    deadlines.append(task["id"])
        newly_blocked, newly_unblocked = [], []
        for task in self.list():
            if task["status"] not in ("queued", "blocked") or not task["dependencies"]:
                continue
            ready = all(self._row(dep)["status"] == "completed" for dep in task["dependencies"])
            next_status = "queued" if ready else "blocked"
            if task["status"] != next_status:
                with self.store.tx():
                    self.store.db.execute("UPDATE engineering_tasks SET status=?,updated_at=?,revision=revision+1 WHERE id=?", (next_status, now(), task["id"]))
                    self.store.log("system:engineering-supervisor", "engineering-dependency-state", task["id"], {"status": next_status, "dependencies": task["dependencies"]})
                (newly_unblocked if ready else newly_blocked).append(task["id"])
        for task_id in expired:
            self.alert("urgent", f"Engineering task {task_id} lost its lease and needs reconciliation.")
        for task_id in deadlines:
            self.alert("urgent", f"Engineering task {task_id} exceeded its execution deadline and needs reconciliation.")
        for task_id in newly_blocked:
            self.alert("default", f"Engineering task {task_id} is blocked by unfinished dependencies.")
        for workflow in self.workflows():
            tasks = [self._row(task_id) for task_id in workflow["task_ids"]]
            state = "completed" if tasks and all(t["status"] == "completed" for t in tasks) else "failed" if any(t["status"] == "failed" for t in tasks) else "unknown" if any(t["status"] == "unknown" for t in tasks) else "blocked" if any(t["status"] == "blocked" for t in tasks) else "active"
            if state != workflow["status"]:
                with self.store.tx():
                    self.store.db.execute("UPDATE engineering_workflows SET status=?,updated_at=? WHERE id=?", (state, now(), workflow["id"]))
                    self.store.log("system:engineering-supervisor", "engineering-workflow-state", workflow["id"], {"status": state})
        return {"expired_leases": expired, "deadlines": deadlines, "blocked": newly_blocked, "unblocked": newly_unblocked}

    async def start(self):
        if self._task and not self._task.done():
            return bool(self._process_lock)
        if not self._acquire_process_lock():
            if not self.standby:
                return False
        else:
            self.store.save_setting("engineeringos.supervisor", {"state": "running", "started_at": now(), "poll_seconds": self.poll_seconds})
        self._task = asyncio.create_task(self._loop())
        return bool(self._process_lock)

    async def _loop(self):
        while True:
            if not self._process_lock:
                if not self._acquire_process_lock():
                    await asyncio.sleep(self.poll_seconds)
                    continue
                self.store.save_setting("engineeringos.supervisor", {"state": "running", "started_at": now(), "poll_seconds": self.poll_seconds})
            try:
                self.tick()
                self.store.save_setting("engineeringos.supervisor", {"state": "running", "heartbeat_at": now(), "poll_seconds": self.poll_seconds})
            except Exception as exc:  # keep the lifecycle loop alive and visible after a bad poll
                self.store.save_setting("engineeringos.supervisor", {"state": "error", "heartbeat_at": now(), "error": str(exc)[:300]})
                self.alert("urgent", "Engineering supervisor monitor encountered an error; inspect its status in Aerora.")
            await asyncio.sleep(self.poll_seconds)

    async def stop(self):
        task, self._task = self._task, None
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if self._process_lock:
            self.store.save_setting("engineeringos.supervisor", {"state": "stopped", "stopped_at": now()})
            self._release_process_lock()

    def overview(self):
        return {"tasks": self.list(), "events": self.events()[-100:], "reviews": self.reviews("queued"), "registry": self.registry(),
                "supervisor": self.store.setting("engineeringos.supervisor", {"state": "stopped"}),
                "workflow_templates": self.workflow_templates(), "workflows": self.workflows(),
                "conflicts": self.conflicts(),
                "counts": {s: len(self.store.rows("SELECT id FROM engineering_tasks WHERE status=?", s)) for s in sorted(TASK_STATES)}}
