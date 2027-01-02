"""The engineering supervisor: durable tasks, leases, events and independent reviews.

It records and checks orchestration state. It never runs a connector tool and never calls a model; Hub and
Agents do that (see engineering_execution.py). Its rules hold whichever process or person drives it.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .errors import RuleError
from .store import Store, is_human, now

CTO = "aerora-cto"
SYSTEM = "system:engineering-supervisor"
SCOPED = "agent:engineeringos/"  # an identity that came from an issued token or from Aerora's own agent runner

# Every move a task can make. Anything else is refused, whoever asks.
TRANSITIONS = {
    "queued": {"leased", "running", "blocked", "waiting_for_input", "paused", "cancelled"},
    "blocked": {"queued", "waiting_for_input", "paused", "cancelled", "running"},
    "waiting_for_input": {"queued", "running", "blocked", "paused", "cancelled"},
    "paused": {"queued", "cancelled"},
    "leased": {"running", "queued", "waiting_for_input", "awaiting_approval", "blocked", "review_required", "failed", "unknown", "cancel_requested", "cancelled"},
    "running": {"waiting_for_input", "awaiting_approval", "blocked", "review_required", "failed", "unknown", "cancel_requested", "cancelled"},
    "awaiting_approval": {"running", "waiting_for_input", "blocked", "review_required", "failed", "unknown", "cancel_requested", "cancelled"},
    "cancel_requested": {"cancelled", "failed", "unknown"},
    "review_required": {"verified", "queued", "cancelled"},
    "failed": {"queued", "cancelled"},
    "unknown": {"requires_reconciliation", "queued", "review_required"},
    "requires_reconciliation": {"queued", "review_required"},
    "verified": {"released", "queued"},
    "released": set(),
    "cancelled": set(),
}
TASK_STATES = set(TRANSITIONS)
ACTIVE = {"leased", "running", "awaiting_approval"}  # somebody holds the task
WAITING = {"queued", "blocked", "waiting_for_input"}  # nobody holds it, and the monitor decides which of these it is
DONE = {"verified", "released"}
EVENT_TYPES = {"started", "progress", "tool_requested", "tool_completed", "completed", "failed", "idle", "timeout", "review_requested", "review_completed", "cancelled", "waiting_for_input"}
REQUIRED_CONTRACT = ("inputs", "assumptions", "acceptance", "verification", "outputs", "tool_allowlist", "risk", "budget", "timeout_seconds", "approvals", "rollback")
RISKS = ("read", "write", "critical")
BUDGETS = {"usd": "US$", "tool_calls": "tool calls", "retries": "retries"}
MAX_PAYLOAD = 16_000
# The connector names in the supplied agent manifest, and the Hub connectors that serve them today.
CONNECTORS = {"fusion": "fusion", "fusion-official-if-validated": "fusion-official", "ansys": "structures", "ansys-mapdl": "structures", "openfoam": "airflow", "kicad": "kicad", "matlab": "matlab",
              "simulink": "simulink", "suppliers": "suppliers", "debugger": "debugger", "aws-simulation": "simulation", "ros2": "ros2", "gazebo-if-configured": "gazebo", "isaacsim": "simulation", "isaacsim-live-if-validated": "simulation",
              "aerora-core": "aerora", "artifact-registry": "aerora", "requirements": "aerora", "engineering-knowledge": "aerora", "test-bench": "aerora",
              "all engineering connectors": "*", "all configured connectors": "*", "read-only engineering connectors": "*"}
SECRET_KEY = re.compile(r"(?i)pass(word|wd)|secret|token|api[-_ ]?key|credential|authorization|cookie|private[-_ ]?key|transcript")
SECRET_TEXT = re.compile(r"sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{12,}|(?i:bearer)\s+[A-Za-z0-9._~+/-]{12,}|-----BEGIN [A-Z ]*PRIVATE KEY-----")


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _dt(text):
    at = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def _stamp(at):
    return at.isoformat(timespec="seconds")


def sanitize(value, depth=0):
    """What may be kept from a reported event: no secrets, no transcripts and no long tool output."""
    if depth > 6:
        return "[cut]"
    if isinstance(value, dict):
        return {str(k)[:80]: "[redacted]" if SECRET_KEY.search(str(k)) and isinstance(v, (str, dict, list)) else sanitize(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [sanitize(v, depth + 1) for v in value[:200]]
    if isinstance(value, str):
        text = SECRET_TEXT.sub("[redacted]", value)
        return text if len(text) <= 2000 else text[:2000] + " [cut]"
    return value


class EngineeringSupervisor:
    def __init__(self, store: Store, lease_seconds: int = 300, alert=None, poll_seconds: int = 20, standby: bool = False, connectors=None, host: str = "desktop"):
        """`connectors` returns {id: config} for this computer. Without it, connector availability is not judged."""
        from .engineering_artifacts import Artifacts
        from .engineering_governance import Governance
        from .engineering_monitor import Monitor
        self.store, self.lease_seconds = store, lease_seconds
        self.alert, self.poll_seconds, self._task = alert or (lambda priority, message: None), poll_seconds, None
        self._process_lock, self.standby, self.connectors, self.host = None, standby, connectors, host
        self._wake, self._names, self._started_at = None, (None, set()), None
        self.local_work = []  # functions run on every pass of this process's loop, whichever process holds the monitor lock
        self.artifacts, self.governance, self.monitor = Artifacts(self), Governance(self), Monitor(self)

    # ---- one monitor per database ------------------------------------------------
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

    # ---- the agents ------------------------------------------------------------------
    def _manifest(self):
        path = self.store.workspace / "config" / "engineering-agents.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None

    def agent_names(self) -> set:
        """Kept until the manifest changes, because every agent request needs it."""
        path = self.store.workspace / "config" / "engineering-agents.json"
        seen = path.stat().st_mtime_ns if path.is_file() else None
        if seen != self._names[0]:
            self._names = (seen, {a.get("name", "") for a in (self._manifest() or {}).get("agents", [])})
        return self._names[1]

    def allowed_connectors(self, spec) -> list:
        mapped = [CONNECTORS.get(c) for c in spec.get("preferred_connectors", [])]
        return ["*"] if "*" in mapped else sorted({c for c in mapped if c} | {"aerora"})

    def registry(self):
        manifest = self._manifest()
        if manifest is None:
            return {"status": "unavailable", "agents": [], "in_app_roles": []}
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
            there = definition.is_file()
            model = re.search(r"^model:\s*(\S+)", definition.read_text(encoding="utf-8"), re.M) if there else None
            agents.append({"name": name, "department": spec.get("department", ""), "description": spec.get("description", ""),
                           "role": "supervisor" if name == manifest.get("supervisor") else "specialist", "supervisor": spec.get("supervisor"), "skills": spec.get("skills", []),
                           "preferred_connectors": spec.get("preferred_connectors", []), "allowed_connectors": self.allowed_connectors(spec),
                           "connectors_not_available": [c for c in spec.get("preferred_connectors", []) if c not in CONNECTORS],
                           "declared_model": model.group(1) if model else None, "may_delegate": name == manifest.get("supervisor"),
                           "prompt": {"path": f".claude/agents/{name}.md", "sha256": hashlib.sha256(definition.read_bytes()).hexdigest()} if there else None,
                           "definition_available": there, "execution_backend": "claude-code-definition" if there else "unavailable",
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

    # ---- reading -----------------------------------------------------------------------
    def _row(self, task_id):
        rows = self.store.rows("SELECT * FROM engineering_tasks WHERE id=?", task_id)
        if not rows:
            raise KeyError(task_id)
        r = rows[0]
        for key in ("dependencies", "contract", "baseline"):
            r[key] = json.loads(r[key])
        r["title"] = r["title"] or r["objective"][:100]
        r["evidence"] = self.store.rows("SELECT evidence_ref,sha256,role,attached_by,attached_at FROM engineering_task_evidence WHERE task_id=? ORDER BY attached_at,evidence_ref", task_id)
        r |= self.usage(task_id)
        return r

    def usage(self, task_id) -> dict:
        reported = sum(float(json.loads(e["payload"]).get("cost_usd", 0) or 0) for e in self.store.rows("SELECT payload FROM engineering_events WHERE task_id=? AND event_type='tool_completed'", task_id))
        model = self.store.rows("SELECT coalesce(sum(spent),0) AS n FROM agent_runs WHERE task_id=?", task_id)[0]["n"]
        calls = self.store.rows("SELECT count(*) AS n FROM runs WHERE task_id=? AND status<>'rejected' AND requested_by NOT LIKE 'workflow:%'", task_id)[0]["n"]
        return {"spent_usd": round(reported + model, 6), "tool_calls": calls}

    @staticmethod
    def _actor_agent(actor):
        """The agent an actor is. A name that only came from a request header is never a registry identity."""
        if not actor.startswith("agent:"):
            return None
        return actor.removeprefix(SCOPED) if actor.startswith(SCOPED) else actor.removeprefix("agent:")

    def _leads(self, actor):
        return is_human(actor) or self._actor_agent(actor) == CTO

    def list(self):
        return [self._row(r["id"]) for r in self.store.rows("SELECT id FROM engineering_tasks ORDER BY priority, created_at DESC, rowid DESC")]

    def get(self, task_id):
        return self._row(task_id)

    def detail(self, task_id) -> dict:
        """All that a person needs to judge one task."""
        t = self._row(task_id)
        return t | {"blockers": [] if t["status"] in DONE | ACTIVE | {"cancelled"} else self.blockers(t), "events": self.events(task_id, internal=True), "artifacts": self.artifacts.list(task_id=task_id),
                    "reviews": [self.review(r["id"]) for r in self.store.rows("SELECT id FROM engineering_reviews WHERE task_id=? ORDER BY id DESC", task_id)],
                    "runs": self.store.rows("SELECT id,connector,tool,risk,status,created_at,finished_at FROM runs WHERE task_id=? ORDER BY id", task_id),
                    "agent_runs": self.store.rows("SELECT id,role,status,note,spent,created_at FROM agent_runs WHERE task_id=? ORDER BY id", task_id),
                    "dependents": [x["id"] for x in self.list() if task_id in x["dependencies"]], "completion": self.completion(task_id),
                    "allowed": sorted(TRANSITIONS[t["status"]])}

    def completion(self, task_id) -> dict | None:
        rows = self.store.rows("SELECT payload FROM engineering_events WHERE task_id=? AND event_type='completed' ORDER BY rowid DESC LIMIT 1", task_id)
        return json.loads(rows[0]["payload"]) if rows else None

    # ---- the one way a task changes state ----------------------------------------------
    def record(self, task_id, kind, actor, payload=None, severity="info", event_id=None):
        """An event that the platform itself saw, as opposed to one that an agent reported. Returns False for a repeat."""
        return bool(self.store.db.execute("INSERT OR IGNORE INTO engineering_events(event_id,task_id,event_type,actor,payload,occurred_at,received_at,severity,source) VALUES(?,?,?,?,?,?,?,?,'platform')",
                                          (event_id or "sys:" + uuid.uuid4().hex, task_id, kind, actor, _json(sanitize(payload or {})), now(), now(), severity)).rowcount)

    def _move(self, actor, task_id, status, reason="", **columns):
        """Must run inside a transaction. Refuses a move that the table above does not allow."""
        task = self.store.rows("SELECT status,waiting_since,waited_seconds FROM engineering_tasks WHERE id=?", task_id)[0]
        old = task["status"]
        if status != old and status not in TRANSITIONS[old]:
            raise RuleError(f"Task {task_id} is {old.replace('_', ' ')} and cannot become {status.replace('_', ' ')}")
        if status not in ACTIVE:
            columns = {"lease_owner": None, "lease_until": None, "lease_id": None} | columns
        # Time spent waiting for a person does not count against the task's own time limit.
        if status in ("awaiting_approval", "waiting_for_input") and not task["waiting_since"]:
            columns["waiting_since"] = now()
        elif status not in ("awaiting_approval", "waiting_for_input") and task["waiting_since"]:
            waited = (datetime.now(UTC) - _dt(task["waiting_since"])).total_seconds()
            columns |= {"waiting_since": None, "waited_seconds": task["waited_seconds"] + max(waited, 0)}
        columns = {"status": status, "updated_at": now()} | columns
        self.store.db.execute(f"UPDATE engineering_tasks SET {', '.join(f'{k}=?' for k in columns)}, revision=revision+1 WHERE id=?", (*columns.values(), task_id))
        if status != old:
            self.record(task_id, "state", actor, {"from": old, "to": status, "reason": reason}, "critical" if status == "unknown" else "warning" if status in ("failed", "blocked") else "info")
            self.store.log(actor, "engineering-task-state", task_id, {"from": old, "to": status, "reason": reason})
        if status not in ACTIVE | {"review_required"}:
            self._withdraw(task_id, f"Task {task_id} is {status.replace('_', ' ')}")

    def _withdraw(self, task_id, why):
        """A call that still waits for approval must not outlive the work that asked for it."""
        for r in self.store.rows("SELECT id FROM runs WHERE task_id=? AND status='pending'", task_id):
            self.store.db.execute("UPDATE runs SET status='rejected', decided_by=?, result=?, finished_at=? WHERE id=?", (SYSTEM, f"Withdrawn. {why}.", now(), r["id"]))
            self.store.log(SYSTEM, "withdraw", f"run-{r['id']}", {"reason": why})
            self.record(task_id, "approval_withdrawn", SYSTEM, {"run_id": r["id"], "reason": why}, event_id=f"run-{r['id']}:rejected")

    # ---- planning ------------------------------------------------------------------------
    def _check_contract(self, contract):
        missing = [k for k in REQUIRED_CONTRACT if k not in contract]
        if missing:
            raise RuleError("Task contract is missing: " + ", ".join(missing))
        if not isinstance(contract["budget"], dict) or not isinstance(contract["inputs"], (dict, list)):
            raise RuleError("Task budget must be an object and task inputs must be an object or list")
        for key in ("assumptions", "acceptance", "outputs", "tool_allowlist", "approvals"):
            if not isinstance(contract[key], list):
                raise RuleError(f"Task contract field '{key}' must be a list")
        for key in ("writes", "requires", "missing_information", "exclusions"):
            if not isinstance(contract.setdefault(key, []), list) or any(not isinstance(x, str) or not x.strip() for x in contract[key]):
                raise RuleError(f"Task contract field '{key}' must be a list of texts")
        if not isinstance(contract.setdefault("units", {}), dict):
            raise RuleError("Task contract field 'units' must be an object")
        if not contract["acceptance"] or not contract["outputs"] or not str(contract["verification"]).strip() or not str(contract["rollback"]).strip():
            raise RuleError("Task acceptance, verification, output and rollback requirements cannot be empty")
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 for v in contract["budget"].values()):
            raise RuleError("Task budget limits must be non-negative numbers")
        if unknown := set(contract["budget"]) - set(BUDGETS):
            raise RuleError(f"Unknown budget limit: {', '.join(sorted(unknown))}. Use {', '.join(BUDGETS)}")
        if any(not isinstance(x, str) for key in ("tool_allowlist", "approvals") for x in contract[key]):
            raise RuleError("Tool allowlist and approval entries must be strings")
        try:
            timeout = int(contract["timeout_seconds"])
        except (TypeError, ValueError):
            raise RuleError("Task timeout_seconds must be a positive integer") from None
        if timeout < 1 or timeout > 7 * 24 * 3600:
            raise RuleError("Task timeout_seconds must be between 1 second and 7 days")
        if contract["risk"] not in (*RISKS, "deny"):
            raise RuleError("Task risk must be read, write, critical or deny")

    def create(self, actor, *, objective, accountable_agent, requesting_agent=CTO, human_owner, baseline=None,
               dependencies=(), contract=None, title="", domain="", priority=3, deadline_at=None, reviewed=False):
        """`reviewed` is for a workflow template from the repository, whose tool lists were reviewed there."""
        if not self._leads(actor):
            raise RuleError("Only a person or the CTO supervisor may assign EngineeringOS tasks")
        objective = str(objective or "").strip()
        if not objective or not accountable_agent or not human_owner:
            raise RuleError("Objective, accountable agent and human owner are required")
        if contract is not None and not isinstance(contract, dict):
            raise RuleError("Task contract must be an object")
        contract = json.loads(_json(contract or {}))
        self._check_contract(contract)
        registered = {x["name"]: x for x in self.registry()["agents"]}
        if accountable_agent not in registered or requesting_agent not in registered:
            raise RuleError("Accountable and requesting agents must exist in the engineering registry")
        if not is_human(actor) and accountable_agent == CTO:
            raise RuleError("The CTO delegates work and may not assign it to itself")
        allowed = registered[accountable_agent]["allowed_connectors"]
        beyond = [e for e in contract["tool_allowlist"] if "*" not in allowed and e.split(":")[0] not in allowed]
        if beyond and not is_human(actor) and not reviewed:
            raise RuleError(f"{accountable_agent} may not use {', '.join(beyond)}. A person can assign this task if it is really needed")
        self._check_baseline(baseline)
        if not isinstance(dependencies, (list, tuple)):
            raise RuleError("Task dependencies must be a list of task IDs")
        deps = list(dict.fromkeys(str(x) for x in dependencies))
        if any(x == "" for x in deps):
            raise RuleError("Dependency IDs must be non-empty")
        for dep in deps:
            if not self.store.rows("SELECT id FROM engineering_tasks WHERE id=?", dep):
                raise RuleError(f"Unknown dependency '{dep}'")
        priority, deadline_at = self._priority(priority), self._deadline(deadline_at)
        task_id, stamp = "ENG-" + uuid.uuid4().hex[:12].upper(), now()
        with self.store.tx():
            self.store.db.execute("INSERT INTO engineering_tasks(id,objective,accountable_agent,requesting_agent,human_owner,status,baseline,dependencies,contract,created_by,created_at,updated_at,title,domain,priority,deadline_at) "
                                  "VALUES(?,?,?,?,?,'queued',?,?,?,?,?,?,?,?,?,?)",
                                  (task_id, objective, accountable_agent, requesting_agent, human_owner, _json(baseline), _json(deps), _json(contract), actor, stamp, stamp,
                                   str(title or "").strip()[:200], str(domain or registered[accountable_agent]["department"])[:120], priority, deadline_at))
            self.record(task_id, "created", actor, {"agent": accountable_agent, "dependencies": deps})
            self.store.log(actor, "engineering-task-create", task_id, {"owner": accountable_agent, "dependencies": deps})
        return self.get(task_id)

    @staticmethod
    def _check_baseline(baseline):
        if not isinstance(baseline or {}, dict):
            raise RuleError("Task baseline must be an object containing exact source revisions")
        if not baseline:
            raise RuleError("Task baseline must contain at least one exact source revision")
        if any(not isinstance(source, str) or not source.strip() or not revision or not isinstance(revision, (str, int, float)) for source, revision in baseline.items()):
            raise RuleError("Each task baseline source must have a non-empty exact revision")

    @staticmethod
    def _priority(value):
        if isinstance(value, bool) or value not in (1, 2, 3, 4, 5):
            raise RuleError("Priority must be a whole number from 1 (first) to 5 (last)")
        return int(value)

    @staticmethod
    def _deadline(value):
        if not value:
            return None
        try:
            return _stamp(_dt(str(value)))
        except ValueError:
            raise RuleError("The deadline must be an ISO 8601 date and time") from None

    def update(self, actor, task_id, *, title=None, priority=None, deadline_at=None, budget=None, add_dependency=None, remove_dependency=None, note="") -> dict:
        if not self._leads(actor):
            raise RuleError("Only a person or the CTO supervisor may change a task")
        with self.store.tx():
            task, columns = self._row(task_id), {}
            if task["status"] in ("released", "cancelled"):
                raise RuleError(f"Task is {task['status']} and can no longer change")
            if title is not None:
                columns["title"] = str(title).strip()[:200]
            if priority is not None:
                columns["priority"] = self._priority(priority)
            if deadline_at is not None:
                columns["deadline_at"] = self._deadline(deadline_at)
            if budget is not None:
                if not is_human(actor):
                    raise RuleError("Only a person can change a task's budget")
                contract = task["contract"] | {"budget": budget}
                self._check_contract(contract)
                columns["contract"] = _json(contract)
            deps = list(task["dependencies"])
            if add_dependency or remove_dependency:
                if task["status"] not in WAITING | {"paused"}:
                    raise RuleError("Dependencies can change only before the work starts")
                if remove_dependency:
                    if remove_dependency not in deps:
                        raise RuleError(f"{remove_dependency} is not a dependency of {task_id}")
                    if not is_human(actor):
                        raise RuleError("Only a person can remove a dependency")
                    deps.remove(remove_dependency)
                if add_dependency and add_dependency not in deps:
                    self._no_cycle(task_id, add_dependency)
                    deps.append(add_dependency)
                columns["dependencies"] = _json(deps)
            if columns:
                self.store.db.execute(f"UPDATE engineering_tasks SET {', '.join(f'{k}=?' for k in columns)},updated_at=?,revision=revision+1 WHERE id=?", (*columns.values(), now(), task_id))
                detail = {k: v for k, v in columns.items() if k != "contract"} | ({"budget": budget} if budget is not None else {}) | ({"note": note} if note else {})
                self.record(task_id, "dependency_changed" if "dependencies" in columns else "updated", actor, detail)
                self.store.log(actor, "engineering-task-update", task_id, detail)
        return self.get(task_id)

    def _no_cycle(self, task_id, dep):
        graph = {r["id"]: json.loads(r["dependencies"]) for r in self.store.rows("SELECT id,dependencies FROM engineering_tasks")}
        if dep not in graph:
            raise RuleError(f"Unknown dependency '{dep}'")
        todo, seen = [dep], set()
        while todo:
            at = todo.pop()
            if at == task_id:
                raise RuleError(f"{dep} already depends on {task_id}, so this would make a circle")
            if at not in seen:
                seen.add(at)
                todo += graph.get(at, [])

    # ---- what stands in the way --------------------------------------------------------------
    def over_budget(self, task) -> str:
        """The limit that is used up, or nothing."""
        for key, spent in (("usd", task["spent_usd"]), ("tool_calls", task["tool_calls"])):
            limit = task["contract"]["budget"].get(key)
            if limit is not None and spent > limit:
                return f"{spent:g} of {limit:g} {BUDGETS[key]} used"
        return ""

    def blockers(self, task, connectors=True) -> list[dict]:
        out = []
        say = lambda code, detail: out.append({"code": code, "detail": detail})  # noqa: E731
        for dep in task["dependencies"]:
            d = self._row(dep)
            if d["status"] not in DONE:
                say("dependency", f"Waiting for {dep}, which is {d['status'].replace('_', ' ')}")
            elif d["stale_reason"]:
                say("dependency", f"{dep} was verified, but is out of date: {d['stale_reason']}")
        if task["stale_reason"]:
            say("stale", task["stale_reason"])
        if task["hold_reason"]:
            say("hold", task["hold_reason"])
        if used := self.over_budget(task):
            say("budget", f"The task is over its limit: {used}")
        for text in task["contract"].get("missing_information", []):
            say("input", text)
        if required := task["contract"].get("requires"):
            open_ = self.governance.unresolved()
            for item in required:
                if item in open_:
                    say("requirement", open_[item])
        if connectors and self.connectors and not task["manual"]:
            known = self.connectors()
            for cid in dict.fromkeys(e.split(":")[0] for e in task["contract"]["tool_allowlist"]):
                if why := self._connector_gone(known, cid):
                    say("connector", why)
        return out

    def _connector_gone(self, known, cid) -> str:
        """Why a connector cannot be used on this computer, as far as that can be seen without starting it."""
        if cid == "aerora":
            return ""
        if cid not in known:
            return f"The connector '{cid}' is not set up"
        cfg, label = known[cid], known[cid].get("label", cid)
        if not cfg.get("enabled", True):
            return f"{label} is turned off on this computer. {cfg.get('setup', '')}".strip()
        if gone := cfg.get("missing", lambda: "")():
            return f"{label} is not ready on this computer. {gone}. {cfg.get('setup', '')}".strip()
        bad = self.store.rows("SELECT error,checked_at FROM engineering_connector_health WHERE connector=? AND state='unreachable'", cid)
        return f"{label} did not answer when it was checked at {bad[0]['checked_at']}: {bad[0]['error']}. Check it again under Connectors" if bad else ""

    @staticmethod
    def _rest(blockers):
        """The state of a task that nobody holds, given what stands in its way."""
        codes = {b["code"] for b in blockers}
        return "queued" if not codes else "waiting_for_input" if codes <= {"input", "requirement"} else "blocked"

    @staticmethod
    def resources(task) -> set:
        """What a task may change. Two tasks that share one of these never run together: most programs hold one open design."""
        if task["contract"]["risk"] == "read":
            return set()
        return set(task["contract"].get("writes", [])) | {"connector:" + e.split(":")[0] for e in task["contract"]["tool_allowlist"] if e.split(":")[0] not in ("aerora", "suppliers")}

    def _lease(self, actor, task, agent, seconds, status="leased", **columns):
        """Give an unheld task to its agent, inside the caller's transaction."""
        if task["status"] not in WAITING:
            raise RuleError(f"Task is leased by {task['lease_owner']}" if task["status"] in ACTIVE else f"Task {task['id']} is {task['status'].replace('_', ' ')} and cannot be claimed")
        if why := self.blockers(task, connectors=False):
            kind = "blocked by incomplete dependency" if why[0]["code"] == "dependency" else "blocked"
            raise RuleError(f"Task is {kind}: " + "; ".join(w["detail"] for w in why))
        if task["status"] != "queued" and (why := self.blockers(task)):
            raise RuleError("Task is blocked: " + "; ".join(w["detail"] for w in why))
        mine = self.resources(task)
        for other in self.store.rows(f"SELECT id FROM engineering_tasks WHERE id<>? AND status IN ({','.join('?' * len(ACTIVE | {'unknown', 'requires_reconciliation', 'cancel_requested'}))})", task["id"], *sorted(ACTIVE | {"unknown", "requires_reconciliation", "cancel_requested"})):
            if shared := mine & self.resources(self._row(other["id"])):
                raise RuleError(f"{other['id']} holds {', '.join(sorted(shared))}. Finish or reconcile it first")
        if task["status"] != "queued":
            self._move(SYSTEM, task["id"], "queued", "Nothing stands in the way any more", blocked_reason=None)
        # A person who does the work by hand sends no heartbeat, so that task has no lease to run out.
        until = None if task["manual"] else _stamp(datetime.now(UTC) + timedelta(seconds=seconds))
        self._move(actor, task["id"], status, f"Claimed by {agent}", lease_owner=agent, lease_until=until, lease_id=secrets.token_hex(8), heartbeat_at=now(),
                   blocked_reason=None, failure_reason=None, waited_seconds=0, waiting_since=None, completed_at=None, started_at=None, **columns)
        self.store.log(actor, "engineering-task-lease", task["id"], {"agent": agent, "lease_until": until})

    def claim(self, actor, task_id, agent, lease_seconds=None):
        if not agent:
            raise RuleError("An agent name is required")
        duration = min(max(int(lease_seconds or self.lease_seconds), 30), 3600)
        with self.store.tx():
            task = self._row(task_id)
            if task["accountable_agent"] != agent:
                raise RuleError(f"Task {task_id} is assigned to {task['accountable_agent']}")
            if (me := self._actor_agent(actor)) and me not in (agent, task["requesting_agent"]):
                raise RuleError("An agent may claim only its own task or a task it requested")
            self._lease(actor, task, agent, duration)
        return self.get(task_id)

    def heartbeat(self, actor, task_id, agent):
        with self.store.tx():
            stamp, task = datetime.now(UTC), self._row(task_id)
            if task["status"] == "cancel_requested":
                raise RuleError("Task cancellation was requested; stop safely and report the final state")
            if task["status"] not in ACTIVE:
                raise RuleError(f"Task is {task['status'].replace('_', ' ')}; its lease cannot be renewed")
            waiting = task["status"] == "awaiting_approval"
            if task["lease_owner"] != agent or not waiting and (not task["lease_until"] or _dt(task["lease_until"]) <= stamp):
                raise RuleError("The task lease is missing or expired")
            beat = {"heartbeat_at": _stamp(stamp), "lease_until": None if waiting else _stamp(stamp + timedelta(seconds=self.lease_seconds))}
            if task["status"] == "leased":
                self._move(actor, task_id, "running", "First heartbeat", started_at=_stamp(stamp), **beat)
            else:
                self.store.db.execute("UPDATE engineering_tasks SET heartbeat_at=?,lease_until=? WHERE id=?", (beat["heartbeat_at"], beat["lease_until"], task_id))
        return self.get(task_id)

    # ---- reported events ------------------------------------------------------------------------
    def ingest(self, actor, task_id, event_id, event_type, payload=None, occurred_at=None):
        if event_type not in EVENT_TYPES:
            raise RuleError(f"Unknown engineering event type '{event_type}'")
        if not event_id or not isinstance(event_id, str) or len(event_id) > 200:
            raise RuleError("A stable event ID is required for deduplication")
        if event_id.startswith(("sys:", "run-")):
            raise RuleError("This form of event ID is kept for the platform")
        if payload is not None and not isinstance(payload, dict):
            raise RuleError("Engineering event payload must be an object")
        payload = sanitize(dict(payload or {}))
        if len(_json(payload)) > MAX_PAYLOAD:
            raise RuleError("The event is too large. Keep files as evidence and send their IDs")
        stamp = occurred_at or now()
        try:
            event_time = _dt(stamp)
        except (TypeError, ValueError, AttributeError):
            raise RuleError("Event occurred_at must be an ISO 8601 timestamp") from None
        if event_time > datetime.now(UTC) + timedelta(minutes=5):
            raise RuleError("The event lies in the future. Check the clock of the computer that sent it")
        stamp = _stamp(event_time.astimezone(UTC))
        for gate in ("budget_gate", "completion_gate", "state_note"):
            payload.pop(gate, None)  # only the platform writes these
        with self.store.tx():
            task, agent = self._row(task_id), self._actor_agent(actor)
            if agent and agent not in (task["accountable_agent"], task["requesting_agent"]):
                raise RuleError("An agent may report events only for its own task or a task it requested")
            if agent and agent != task["accountable_agent"] and event_type not in ("progress", "idle"):
                raise RuleError("Only the accountable agent can report this about its own work")
            if old := self.store.rows("SELECT task_id,event_type FROM engineering_events WHERE event_id=?", event_id):
                if old[0] != {"task_id": task_id, "event_type": event_type}:
                    raise RuleError(f"Event ID {event_id} was already used for another event")
                return {"accepted": False, "event_id": event_id}
            if event_type == "tool_completed":
                cost = payload.get("cost_usd", 0)
                if isinstance(cost, bool) or not isinstance(cost, (int, float)) or not math.isfinite(cost) or cost < 0:
                    raise RuleError("Tool completion cost_usd must be a non-negative number")
            allowed = {"started": WAITING | ACTIVE, "failed": ACTIVE | {"cancel_requested"}, "timeout": ACTIVE | {"cancel_requested"}, "cancelled": ACTIVE | {"cancel_requested"},
                       "review_requested": {"running", "review_required"}, "review_completed": set()}.get(event_type, ACTIVE)
            late = task["status"] not in allowed or event_time < _dt(task["created_at"])
            if late:
                payload["state_note"] = "Late event retained; task state requires reconciliation"
            elif event_type == "started" and task["status"] in WAITING:
                self._lease(actor, task, task["accountable_agent"], self.lease_seconds)  # the same checks as a claim
            if event_type == "completed" and not late:
                payload |= self._completion_gate(actor, task, payload)
            self.store.db.execute("INSERT INTO engineering_events(event_id,task_id,event_type,actor,payload,occurred_at,received_at,severity) VALUES(?,?,?,?,?,?,?,?)",
                                  (event_id, task_id, event_type, actor, _json(payload), stamp, now(), "warning" if event_type in ("failed", "timeout") or late else "info"))
            self.store.log(actor, "engineering-event", task_id, {"event_id": event_id, "type": event_type})
            if not late:
                self._apply(actor, task_id, event_id, event_type, payload, event_time)
        return {"accepted": True, "event_id": event_id}

    def _apply(self, actor, task_id, event_id, kind, payload, at):
        why = str(payload.get("reason") or payload.get("note") or payload.get("question") or "")[:500]
        if kind in ("started", "progress", "tool_requested", "tool_completed", "idle"):
            self.store.db.execute("UPDATE engineering_tasks SET heartbeat_at=?,updated_at=? WHERE id=?", (now(), now(), task_id))
        if kind == "started" and self._row(task_id)["status"] == "leased":
            self._move(actor, task_id, "running", "Started", started_at=_stamp(at))
        elif kind == "completed":
            self._move(actor, task_id, "review_required", payload.get("completion_gate", "Reported complete"), completed_at=now())
        elif kind == "failed":
            self._move(actor, task_id, "failed", why, failure_reason=why or "The agent reported a failure")
        elif kind == "timeout":
            self._move(actor, task_id, "unknown", why or "No answer; the work may have taken effect")
        elif kind == "cancelled":
            self._move(actor, task_id, "cancelled", why)
        elif kind == "review_requested":
            self._move(actor, task_id, "review_required", why)
        elif kind == "waiting_for_input":
            self._ask(actor, task_id, why)
        elif kind == "tool_completed" and (used := self.over_budget(self._row(task_id))):
            payload["budget_gate"] = "OVER_BUDGET"
            self.store.db.execute("UPDATE engineering_events SET payload=?,severity='warning' WHERE event_id=?", (_json(payload), event_id))
            self._move(actor, task_id, "blocked", f"Over its limit: {used}", blocked_reason=f"budget: {used}")

    def _ask(self, actor, task_id, question):
        if not question:
            raise RuleError("Say what information is missing")
        contract = self._row(task_id)["contract"]
        contract["missing_information"] = [*contract.get("missing_information", []), question]
        self._move(actor, task_id, "waiting_for_input", question, contract=_json(contract), blocked_reason=f"input: {question}")
        self.alert("high", f"Engineering task {task_id} needs an answer from you.")

    def _completion_gate(self, actor, task, payload):
        """A claim of completion is measured against the contract. It is stored either way; only a review can verify it."""
        refs, hashes = payload.get("evidence_ids"), payload.get("artifact_hashes")
        attached = isinstance(refs, list) and bool(refs)
        for ref in refs if attached else ():
            try:
                self.attach_evidence(actor, task["id"], ref)
            except (KeyError, RuleError, TypeError):
                attached = False
        if not attached or not hashes or not self._valid_evidence(task["id"], refs, hashes):
            return {"completion_gate": "INSUFFICIENT_EVIDENCE"}
        results = payload.get("acceptance_results")
        results = {str(r.get("criterion")): r.get("result") for r in results if isinstance(r, dict)} if isinstance(results, list) else {}
        open_ = [str(c) for c in task["contract"]["acceptance"] if results.get(str(c)) != "pass"]
        return {"completion_gate": "ACCEPTANCE_NOT_SHOWN", "acceptance_open": open_} if open_ else {}

    def events(self, task_id=None, internal=False, limit=None):
        """What agents and people reported. With `internal`, also what the platform saw."""
        sql, params = "SELECT * FROM engineering_events WHERE 1=1", []
        if task_id:
            self._row(task_id)
            sql += " AND task_id=?"; params.append(task_id)
        if not internal:
            sql += " AND source='reported'"
        sql += " ORDER BY occurred_at DESC, rowid DESC" + (" LIMIT ?" if limit else "")
        rows = self.store.rows(sql, *params, *([limit] if limit else []))
        return [r | {"payload": json.loads(r["payload"])} for r in reversed(rows)]

    # ---- tool calls, as the Hub sees them -----------------------------------------------------------
    def authorize_call(self, actor, cid, tool, args, risk, task_id):
        """The Hub asks this before it records a call. A specialist works only inside its own task's limits."""
        scoped = actor.startswith(SCOPED)
        if not scoped:
            if task_id:
                self._row(task_id)
                if not is_human(actor):
                    raise RuleError("A call for a task needs that specialist's own identity")
            return
        agent = self._actor_agent(actor)
        if agent == CTO:
            if risk != "read":
                raise RuleError("The CTO delegates changes to a specialist and does not make them itself")
            return
        if not task_id:
            raise RuleError("Name the EngineeringOS task that this call belongs to")
        task = self._row(task_id)
        if task["accountable_agent"] != agent:
            if risk == "read" and self.store.rows("SELECT id FROM engineering_reviews WHERE task_id=? AND reviewer=? AND status='queued'", task_id, agent):
                return
            raise RuleError(f"Task {task_id} is not assigned to {agent}")
        if task["status"] not in ACTIVE:
            raise RuleError(f"Task {task_id} is {task['status'].replace('_', ' ')}. Claim it before you use a tool")
        if task["lease_until"] and _dt(task["lease_until"]) <= datetime.now(UTC):
            raise RuleError("The task lease has expired")
        if not any(e in (cid, f"{cid}:{tool}") for e in task["contract"]["tool_allowlist"]):
            raise RuleError(f"{cid}: {tool} is not in this task's tool list")
        if task["contract"]["risk"] not in RISKS or RISKS.index(risk) > RISKS.index(task["contract"]["risk"]):
            raise RuleError(f"This task allows {task['contract']['risk']} work, and {tool} is {risk}")
        if risk != "read" and task["stale_reason"]:
            raise RuleError(f"The task's source changed: {task['stale_reason']}")
        limit = task["contract"]["budget"].get("tool_calls")
        if limit is not None and task["tool_calls"] >= limit:
            raise RuleError(f"The task has used its {limit:g} tool calls")

    def check_approval(self, run):
        """The world may have moved while a call waited for a person."""
        if not run["task_id"]:
            return
        task = self._row(run["task_id"])
        if task["status"] not in ACTIVE | {"review_required"} and run["requested_by"].startswith(SCOPED):
            raise RuleError(f"Task {task['id']} is {task['status'].replace('_', ' ')}, so this call may no longer run")
        if task["stale_reason"]:
            raise RuleError(f"The source of {task['id']} changed after this was asked: {task['stale_reason']}")

    def on_run(self, run):
        """Called on every change of a tool call, and again by the monitor for changes this process did not see."""
        if not run.get("task_id"):
            return
        kind, severity = {"pending": ("approval_requested", "info"), "running": ("tool_started", "info"), "rejected": ("approval_rejected", "warning"), "done": ("tool_completed", "info"),
                          "failed": ("tool_failed", "warning"), "unknown": ("tool_unknown", "critical")}[run["status"]]
        with self.store.tx():
            task_id, detail = run["task_id"], {k: run[k] for k in ("connector", "tool", "risk", "requested_by", "decided_by")} | {"run_id": run["id"]}
            if not self.record(task_id, kind, SYSTEM, detail, severity, f"run-{run['id']}:{run['status']}"):
                return
            state = self._row(task_id)["status"]
            if run["status"] == "unknown" and "unknown" in TRANSITIONS[state]:
                self._move(SYSTEM, task_id, "unknown", f"{run['connector']}: {run['tool']} gave no answer and may have taken effect (run {run['id']})")
                self.alert("urgent", f"Engineering task {task_id} has a tool call with an unknown outcome. Inspect the program before anything is repeated.")
            elif run["status"] == "pending" and state in ("leased", "running"):
                self._move(SYSTEM, task_id, "awaiting_approval", f"Run {run['id']} waits for a person", lease_until=None)
            elif state == "awaiting_approval" and run["status"] not in ("pending", "running") and not self.store.rows("SELECT id FROM runs WHERE task_id=? AND status IN ('pending','running')", task_id):
                self._move(SYSTEM, task_id, "running", f"Run {run['id']} is {run['status']}", lease_until=_stamp(datetime.now(UTC) + timedelta(seconds=self.lease_seconds)), heartbeat_at=now(),
                           started_at=self._row(task_id)["started_at"] or now())

    def sync_runs(self):
        """Catch up with calls whose end was not seen, for example because Aerora closed while one was running."""
        for r in self.store.rows("SELECT r.* FROM runs r WHERE r.task_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM engineering_events e WHERE e.event_id='run-'||r.id||':'||r.status)"):
            self.on_run(r)

    # ---- evidence -----------------------------------------------------------------------------------------
    def attach_evidence(self, actor, task_id, evidence_ref, role="output"):
        if role not in ("input", "output", "verification", "artifact"):
            raise RuleError("Evidence role must be input, output, verification or artifact")
        task = self._row(task_id)
        actor_agent = self._actor_agent(actor)
        if not is_human(actor) and actor != SYSTEM and actor_agent not in (task["accountable_agent"], task["requesting_agent"]):
            raise RuleError("Only the task owner, requesting supervisor or a human can attach task evidence")
        if task["status"] in ("released", "cancelled"):
            raise RuleError(f"Task is {task['status']}, so its evidence is closed")
        item = self.store.get(evidence_ref)
        if item["kind"] != "evidence":
            raise RuleError("Engineering task evidence must reference an Aerora evidence record")
        self.store.check_evidence(item)
        stamp, digest = now(), item["data"]["sha256"]
        with self.store.tx():
            self.store.db.execute("INSERT INTO engineering_task_evidence(task_id,evidence_ref,sha256,role,attached_by,attached_at) VALUES(?,?,?,?,?,?) ON CONFLICT(task_id,evidence_ref,role) DO UPDATE SET sha256=excluded.sha256,attached_by=excluded.attached_by,attached_at=excluded.attached_at",
                                  (task_id, evidence_ref, digest, role, actor, stamp))
            self.record(task_id, "evidence_attached", actor, {"evidence": evidence_ref, "sha256": digest, "role": role})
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

    # ---- independent review ----------------------------------------------------------------------------------
    def request_review(self, actor, task_id, reviewer, evidence=(), note=""):
        if not self._leads(actor) and actor != SYSTEM:
            raise RuleError("Only a person or the CTO supervisor may assign a review")
        with self.store.tx():
            task = self._row(task_id)
            if not isinstance(reviewer, str) or not reviewer or reviewer == task["accountable_agent"]:
                raise RuleError("Independent review requires a different reviewer")
            if reviewer == CTO or reviewer == task["requesting_agent"]:
                raise RuleError("The CTO asked for this work, so it cannot be its independent reviewer")
            if not is_human(reviewer) and reviewer not in self.agent_names():
                raise RuleError(f"Unknown reviewer '{reviewer}'. Use a registered agent, or human:<name>")
            if task["status"] not in ("running", "review_required"):
                raise RuleError(f"Task is {task['status'].replace('_', ' ')}. Only work that was done can be reviewed" + ("; reconcile it first" if task["status"] in ("unknown", "requires_reconciliation") else ""))
            if self._reported(task_id, reviewer):
                raise RuleError(f"{reviewer} reported this work as complete, so somebody else must review it")
            stamp = now()
            self.store.db.execute("UPDATE engineering_reviews SET status='superseded',updated_at=? WHERE task_id=? AND status='queued'", (stamp, task_id))
            rid = self.store.db.execute("INSERT INTO engineering_reviews(task_id,reviewer,status,evidence,note,created_at,updated_at) VALUES(?,?,'queued',?,?,?,?)",
                                        (task_id, reviewer, _json(list(evidence)), note, stamp, stamp)).lastrowid
            if task["status"] != "review_required":
                self._move(actor, task_id, "review_required", "Review requested")
            self.record(task_id, "verification_requested", actor, {"review_id": rid, "reviewer": reviewer})
            self.store.log(actor, "engineering-review-request", task_id, {"review_id": rid, "reviewer": reviewer})
        return self.review(rid)

    def _reported(self, task_id, who) -> bool:
        return bool(self.store.rows("SELECT event_id FROM engineering_events WHERE task_id=? AND actor=? AND event_type='completed'", task_id, who))

    def decide_review(self, actor, review_id, result, evidence=(), note=""):
        if result not in ("verified", "rejected", "insufficient_evidence"):
            raise RuleError("Review result must be verified, rejected or insufficient_evidence")
        if not isinstance(evidence, (list, tuple)) or any(not isinstance(x, str) for x in evidence):
            raise RuleError("Review evidence must be a list of evidence IDs or artifact hashes")
        evidence = list(evidence)
        with self.store.tx():
            review = self.review(review_id)
            task, by = self._row(review["task_id"]), review["reviewer"]
            if actor != by if is_human(by) else self._actor_agent(actor) != by:
                raise RuleError("Only the assigned independent reviewer may submit this review")
            if self._reported(task["id"], actor):  # it can have been reported after the review was assigned
                raise RuleError("You reported this work as complete, so an independent person or agent must review it")
            if review["status"] != "queued":
                raise RuleError(f"This review is already {review['status'].replace('_', ' ')}")
            if task["status"] != "review_required":
                raise RuleError(f"Task {task['id']} is {task['status'].replace('_', ' ')} and does not wait for a review")
            if result == "verified":
                if not evidence:
                    raise RuleError("Verification requires evidence IDs or artifact hashes")
                if not self._valid_evidence(task["id"], evidence, evidence):
                    raise RuleError("Verification evidence is missing, stale or does not match a recorded evidence hash")
                if task["stale_reason"]:
                    raise RuleError(f"The task's source changed, so this result cannot be verified: {task['stale_reason']}")
                if self.store.rows("SELECT id FROM runs WHERE task_id=? AND status IN ('pending','running')", task["id"]):
                    raise RuleError("A tool call of this task has not ended yet")
                if not is_human(by) and (gate := (self.completion(task["id"]) or {"completion_gate": "no completion report"}).get("completion_gate")):
                    raise RuleError(f"The completion report does not meet the contract ({gate}). Return insufficient_evidence, or ask a person to review it")
            stamp = now()
            self.store.db.execute("UPDATE engineering_reviews SET status=?,evidence=?,note=?,updated_at=? WHERE id=?", (result, _json(evidence), str(note)[:8000], stamp, review_id))
            self.record(task["id"], "verification_completed", actor, {"review_id": review_id, "result": result, "evidence": evidence, "note": note}, "info" if result == "verified" else "warning")
            self.store.log(actor, "engineering-review-result", task["id"], {"review_id": review_id, "result": result, "evidence": evidence})
            if result == "verified":
                self._move(actor, task["id"], "verified", f"Review {review_id}")
                self.artifacts.promote(actor, task["id"])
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
        return [self.review(r["id"]) for r in self.store.rows(sql + " ORDER BY created_at DESC, id DESC", *params)]

    def assign_reviews(self) -> list:
        """Give finished work to somebody else. Critical work, and the verifier's own, goes to the person who owns it."""
        made = []
        for r in self.store.rows("SELECT id FROM engineering_tasks WHERE status='review_required'"):
            task = self._row(r["id"])
            last = self.store.rows("SELECT status,updated_at FROM engineering_reviews WHERE task_id=? AND status<>'superseded' ORDER BY id DESC LIMIT 1", task["id"])
            if last and (last[0]["status"] == "queued" or last[0]["updated_at"] >= (task["completed_at"] or "")):
                continue  # one is open, or this same result was already judged
            person = task["human_owner"] if is_human(task["human_owner"]) else None
            reviewer = person if task["contract"]["risk"] == "critical" or "independent-verifier" in (task["accountable_agent"], task["requesting_agent"]) else "independent-verifier"
            if reviewer:
                made.append(self.request_review(SYSTEM, task["id"], reviewer, note="Assigned by the monitor")["id"])
        return made

    # ---- steering -----------------------------------------------------------------------------------------------
    def _lead(self, actor, what):
        if not self._leads(actor):
            raise RuleError(f"Only a person or the CTO supervisor may {what}")

    def request_revision(self, actor, task_id, note):
        """Send reviewed work back. What was done and its evidence stay in the record."""
        self._lead(actor, "send work back")
        if not str(note or "").strip():
            raise RuleError("Say what has to change")
        with self.store.tx():
            task = self._row(task_id)
            if task["status"] not in ("review_required", "verified"):
                raise RuleError(f"Task is {task['status'].replace('_', ' ')}. Only finished work can be sent back")
            self._use_retry(actor, task)
            self.store.db.execute("UPDATE engineering_reviews SET status='superseded',updated_at=? WHERE task_id=? AND status='queued'", (now(), task_id))
            self._again(actor, task, note)
        return self.get(task_id)

    def _use_retry(self, actor, task):
        limit = task["contract"]["budget"].get("retries", 2)
        if task["attempt"] > limit and not is_human(actor):
            raise RuleError(f"The task has used its {limit:g} retries. A person has to decide how to go on")

    def _again(self, actor, task, note):
        contract = task["contract"] | {"revision_notes": [*task["contract"].get("revision_notes", []), f"Attempt {task['attempt']}: {str(note).strip()[:2000]}"]}
        self._move(actor, task["id"], "queued", note, contract=_json(contract), attempt=task["attempt"] + 1, agent_run_id=None)

    def retry(self, actor, task_id, note=""):
        """Only after a clean failure. Work with an unknown outcome goes through reconcile() first."""
        self._lead(actor, "retry a task")
        with self.store.tx():
            task = self._row(task_id)
            if task["status"] != "failed":
                raise RuleError("Reconcile the unknown outcome first" if task["status"] in ("unknown", "requires_reconciliation") else f"Task is {task['status'].replace('_', ' ')}. Only a failed task can be retried")
            self._use_retry(actor, task)
            self._again(actor, task, note or "Retry after a failure")
        return self.get(task_id)

    def pause(self, actor, task_id, note=""):
        self._lead(actor, "pause a task")
        with self.store.tx():
            if (state := self._row(task_id)["status"]) not in WAITING:
                raise RuleError(f"Task is {state.replace('_', ' ')}. Only work that has not started can be paused; cancel it instead")
            self._move(actor, task_id, "paused", note)
        return self.get(task_id)

    def resume(self, actor, task_id):
        self._lead(actor, "resume a task")
        with self.store.tx():
            if self._row(task_id)["status"] != "paused":
                raise RuleError("Only a paused task can be resumed")
            self._move(actor, task_id, "queued", "Resumed")
        return self.get(task_id)

    def hold(self, actor, task_id, reason):
        """Block work that has not started, or lift that block with an empty reason."""
        self._lead(actor, "block a task")
        reason = str(reason or "").strip()[:500] or None
        with self.store.tx():
            task = self._row(task_id)
            if task["status"] not in WAITING:
                raise RuleError(f"Task is {task['status'].replace('_', ' ')} and cannot be blocked")
            if not reason and not is_human(actor) and is_human(str(self._held_by(task_id))):
                raise RuleError("A person blocked this task, so a person has to lift it")
            self.store.db.execute("UPDATE engineering_tasks SET hold_reason=? WHERE id=?", (reason, task_id))
            self.record(task_id, "held" if reason else "hold_lifted", actor, {"reason": reason})
            self.store.log(actor, "engineering-task-hold", task_id, {"reason": reason})
            self._settle(self._row(task_id))
        return self.get(task_id)

    def _held_by(self, task_id):
        rows = self.store.rows("SELECT actor FROM engineering_events WHERE task_id=? AND event_type='held' ORDER BY rowid DESC LIMIT 1", task_id)
        return rows[0]["actor"] if rows else ""

    def _settle(self, task):
        """Put an unheld task in the state that its blockers call for. Returns the new state if it changed."""
        why = self.blockers(task)
        state, text = self._rest(why), "; ".join(f"{b['code']}: {b['detail']}" for b in why)[:2000] or None
        if state == task["status"] and text == task["blocked_reason"]:
            return None
        self._move(SYSTEM, task["id"], state, text or "Nothing stands in the way any more", blocked_reason=text)
        return state if state != task["status"] else None

    def set_manual(self, actor, task_id, note):
        """A person takes over a step whose program is not connected here. The same evidence and review still apply."""
        if not is_human(actor):
            raise RuleError("Only a person can take a task over")
        if not str(note or "").strip():
            raise RuleError("Say how the work will be done")
        with self.store.tx():
            task = self._row(task_id)
            if task["status"] not in WAITING:
                raise RuleError(f"Task is {task['status'].replace('_', ' ')} and cannot be taken over")
            self.store.db.execute("UPDATE engineering_tasks SET manual=1 WHERE id=?", (task_id,))
            self.record(task_id, "manual", actor, {"note": note})
            self.store.log(actor, "engineering-task-manual", task_id, {"note": note})
            self._settle(self._row(task_id))
        return self.get(task_id)

    def provide_input(self, actor, task_id, answers):
        """A person answers what was missing. `answers` is {question or input name: value}."""
        if not is_human(actor):
            raise RuleError("Only a person can supply a missing engineering input")
        if not isinstance(answers, dict) or not answers or any(v in (None, "") for v in answers.values()):
            raise RuleError("Give a value for each missing input")
        with self.store.tx():
            task = self._row(task_id)
            if task["status"] not in WAITING | {"paused"}:
                raise RuleError(f"Task is {task['status'].replace('_', ' ')} and does not wait for input")
            contract = task["contract"]
            inputs = contract["inputs"] if isinstance(contract["inputs"], dict) else {"listed": contract["inputs"]}
            contract |= {"inputs": inputs | {"supplied": inputs.get("supplied", {}) | answers}, "missing_information": [m for m in contract.get("missing_information", []) if m not in answers]}
            self.store.db.execute("UPDATE engineering_tasks SET contract=?,updated_at=? WHERE id=?", (_json(contract), now(), task_id))
            self.record(task_id, "input_provided", actor, {"items": sorted(answers)})
            self.store.log(actor, "engineering-task-input", task_id, {"answers": answers})
            if task["status"] != "paused":
                self._settle(self._row(task_id))
        return self.get(task_id)

    def rebaseline(self, actor, task_id, baseline, note=""):
        """Redo a task against new source revisions. Its old evidence stays attached to the record of the old ones."""
        if not is_human(actor):
            raise RuleError("Only a person can change the baseline that a task rests on")
        self._check_baseline(baseline)
        with self.store.tx():
            task = self._row(task_id)
            if task["status"] not in WAITING | {"paused", "failed", "review_required", "verified"}:
                raise RuleError(f"Task is {task['status'].replace('_', ' ')} and its baseline cannot change now")
            merged = task["baseline"] | baseline
            current = {r["name"]: r["revision"] for r in self.store.rows("SELECT name,revision FROM engineering_sources")}
            if old := [f"{k} is at {current[k]}" for k, v in merged.items() if k in current and str(v) != current[k]]:
                raise RuleError("This baseline is out of date: " + "; ".join(old))
            self.store.db.execute("UPDATE engineering_reviews SET status='superseded',updated_at=? WHERE task_id=? AND status='queued'", (now(), task_id))
            inputs = task["contract"]["inputs"]
            contract = task["contract"] | ({"inputs": inputs | {"baseline": merged}} if isinstance(inputs, dict) and "baseline" in inputs else {})
            self.store.db.execute("UPDATE engineering_tasks SET baseline=?,contract=?,stale_reason=NULL WHERE id=?", (_json(merged), _json(contract), task_id))
            self.record(task_id, "rebaselined", actor, {"from": task["baseline"], "to": merged, "note": note})
            self.store.log(actor, "engineering-task-rebaseline", task_id, {"from": task["baseline"], "to": merged, "note": note})
            if task["status"] in WAITING:
                self._settle(self._row(task_id))
            elif task["status"] != "paused":
                self._again(actor, self._row(task_id), note or "The source changed")
        return self.get(task_id)

    def expire_leases(self):
        stamp, expired = datetime.now(UTC), []
        for r in self.store.rows("SELECT id FROM engineering_tasks WHERE status IN ('leased','running','cancel_requested') AND lease_until IS NOT NULL AND lease_until<?", _stamp(stamp)):
            with self.store.tx():
                task = self._row(r["id"])  # a heartbeat may have arrived since
                if task["lease_until"] and _dt(task["lease_until"]) < stamp:
                    self.ingest(SYSTEM, r["id"], f"lease-expired:{r['id']}:{task['lease_id'] or stamp.strftime('%Y%m%d%H%M%S')}", "timeout", {"reason": "lease expired"})
                    expired.append(r["id"])
        return expired

    def cancel(self, actor, task_id, note=""):
        with self.store.tx():
            task = self._row(task_id)
            if not is_human(actor) and self._actor_agent(actor) != task["requesting_agent"]:
                raise RuleError("Only the human owner or requesting supervisor may cancel this task")
            if task["status"] in ("unknown", "requires_reconciliation"):
                raise RuleError("The outcome of this task is unknown. Reconcile it before it is closed")
            if task["status"] in DONE | {"cancelled", "cancel_requested"}:
                raise RuleError(f"Task is already {task['status'].replace('_', ' ')}")
            # The holder keeps its lease until it reports that it stopped. If it never does, the lease runs out and the outcome is unknown.
            held = task["status"] in ACTIVE and not task["manual"]
            keep = {"lease_owner": task["lease_owner"], "lease_id": task["lease_id"], "lease_until": task["lease_until"] or _stamp(datetime.now(UTC) + timedelta(seconds=self.lease_seconds))}
            self._move(actor, task_id, "cancel_requested" if held else "cancelled", note, **(keep if held else {}))
            self.store.log(actor, "engineering-task-cancel", task_id, {"note": note})
        return self.get(task_id)

    def reconcile(self, actor, task_id, outcome, evidence_ids=(), artifact_hashes=(), note=""):
        if not is_human(actor):
            raise RuleError("Only a person can reconcile an unknown task outcome")
        if outcome not in ("no_effect", "effect_confirmed", "still_unknown"):
            raise RuleError("Reconciliation outcome must be no_effect, effect_confirmed or still_unknown")
        with self.store.tx():
            task = self._row(task_id)
            if task["status"] not in ("unknown", "requires_reconciliation"):
                raise RuleError("Only an unknown task can be reconciled")
            if outcome == "effect_confirmed" and not self._valid_evidence(task_id, evidence_ids, artifact_hashes):
                raise RuleError("Confirmed task effects require current evidence IDs and artifact hashes")
            detail = {"outcome": outcome, "evidence_ids": list(evidence_ids), "artifact_hashes": list(artifact_hashes), "note": note}
            self.record(task_id, "reconciled", actor, detail)
            self.store.log(actor, "engineering-task-reconcile", task_id, detail)
            if outcome == "no_effect":
                self._again(actor, task, note or "Checked: the lost call had no effect")
            else:
                self._move(actor, task_id, "review_required" if outcome == "effect_confirmed" else "requires_reconciliation", note, **({"completed_at": now()} if outcome == "effect_confirmed" else {}))
        return self.get(task_id)

    def conflicts(self):
        active = [t for t in self.list() if t["status"] in WAITING | ACTIVE | {"review_required", "unknown", "requires_reconciliation"}]
        out = []
        for index, left in enumerate(active):
            for right in active[index + 1:]:
                same = lambda key: " ".join(left[key].casefold().split()) == " ".join(right[key].casefold().split())  # noqa: E731, B023
                if same("objective") and left["baseline"] == right["baseline"]:
                    out.append({"tasks": [left["id"], right["id"]], "reason": "duplicate objective on the same baseline"})
                elif (shared := set(left["contract"].get("writes", [])) & set(right["contract"].get("writes", []))) and right["id"] not in left["dependencies"] and left["id"] not in right["dependencies"]:
                    out.append({"tasks": [left["id"], right["id"]], "reason": f"both change {', '.join(sorted(shared))}, and neither waits for the other"})
        return out

    # ---- workflows ---------------------------------------------------------------------------------------------------
    def workflow_templates(self):
        path = self.store.workspace / "config" / "engineering-workflows.json"
        if not path.is_file():
            return []
        templates = json.loads(path.read_text(encoding="utf-8")).get("workflows", [])
        known = self.connectors() if self.connectors else None
        for t in templates:
            needs = sorted({e.split(":")[0] for s in t["steps"] for e in s["tools"]} - {"aerora"})
            off = [c for c in needs if known is not None and self._connector_gone(known, c)]
            t |= {"connectors": needs, "connectors_off": off}
        return templates

    def workflows(self):
        results = []
        for row in self.store.rows("SELECT * FROM engineering_workflows ORDER BY created_at DESC, rowid DESC"):
            for key in ("baseline", "inputs", "task_ids", "template"):
                row[key] = json.loads(row[key])
            row["name"] = row.pop("template").get("name", row["template_id"])
            results.append(row)
        return results

    def run_workflow(self, actor, template_id, human_owner, baseline, inputs, budget_usd=None):
        """Turn a template into tasks. `budget_usd` is a person's limit for the model cost of each step."""
        if not self._leads(actor):
            raise RuleError("Only a person or the CTO supervisor may create an EngineeringOS workflow")
        templates = {t["id"]: t for t in self.workflow_templates()}
        if template_id not in templates:
            raise RuleError(f"Unknown engineering workflow '{template_id}'")
        template = templates[template_id]
        if not isinstance(inputs, dict) or not isinstance(baseline, dict):
            raise RuleError("Workflow inputs and baseline must be objects")
        if budget_usd is not None and (not is_human(actor) or isinstance(budget_usd, bool) or not isinstance(budget_usd, (int, float)) or not 0 <= budget_usd <= 1000):
            raise RuleError("Only a person can set the budget of a workflow, from 0 to 1000 US$ for each step")
        missing = [key for key in template.get("required_inputs", []) if not inputs.get(key)]
        if missing:
            raise RuleError("Workflow is blocked until these inputs are supplied: " + ", ".join(missing))
        if any(step["agent"] not in self.agent_names() for step in template["steps"]):
            raise RuleError("Workflow template refers to an agent that is not in the registry")
        workflow_id, stamp = "EWF-" + uuid.uuid4().hex[:12].upper(), now()
        task_ids, step_ids = [], {}
        kept = {k: v for k, v in template.items() if k not in ("connectors", "connectors_off")}
        with self.store.tx():
            self.store.db.execute("INSERT INTO engineering_workflows(id,template_id,template_revision,status,baseline,inputs,task_ids,created_by,created_at,updated_at,template) VALUES(?,?,?,'active',?,?,?,?,?,?,?)",
                                  (workflow_id, template_id, template.get("revision", "1"), _json(baseline), _json(inputs), "[]", actor, stamp, stamp, _json(kept)))
            for step in template["steps"]:
                dependencies = []
                for dep_name in step.get("depends_on", []):
                    if dep_name not in step_ids:
                        raise RuleError(f"Workflow {template_id} has a missing or out-of-order dependency {dep_name}")
                    dependencies.append(step_ids[dep_name])
                contract = {"inputs": {"baseline": baseline, **inputs}, "assumptions": [], "acceptance": step.get("acceptance") or [step["objective"]],
                            "verification": step["verification"], "outputs": step["outputs"], "tool_allowlist": step["tools"],
                            "risk": step["risk"], "budget": step["budget"] | ({} if budget_usd is None else {"usd": budget_usd}), "timeout_seconds": step["timeout_seconds"],
                            "approvals": step["approvals"], "rollback": step["rollback"], "writes": step.get("writes", []), "requires": step.get("requires", []),
                            "workflow_id": workflow_id, "workflow_step": step["id"]}
                task = self.create(actor, objective=step["objective"], accountable_agent=step["agent"], human_owner=human_owner, baseline=baseline, dependencies=dependencies, contract=contract,
                                   title=step.get("title", ""), domain=step.get("domain", ""), reviewed=True)
                task_ids.append(task["id"]); step_ids[step["id"]] = task["id"]
                if dependencies:
                    self._move(actor, task["id"], "blocked", "Waits for earlier steps", blocked_reason="dependency: waits for earlier steps")
            self.store.db.execute("UPDATE engineering_workflows SET task_ids=?,updated_at=? WHERE id=?", (_json(task_ids), now(), workflow_id))
            self.store.log(actor, "engineering-workflow-create", workflow_id, {"template": template_id, "tasks": task_ids, "baseline": baseline})
        return next(w for w in self.workflows() if w["id"] == workflow_id)

    def workflow(self, workflow_id):
        for w in self.workflows():
            if w["id"] == workflow_id:
                return w
        raise KeyError(workflow_id)

    # ---- the monitor ---------------------------------------------------------------------------------------------------
    def check_deadlines(self):
        late = []
        for r in self.store.rows("SELECT id FROM engineering_tasks WHERE status IN ('leased','running') AND started_at IS NOT NULL AND manual=0"):
            task = self._row(r["id"])
            if (datetime.now(UTC) - _dt(task["started_at"])).total_seconds() - task["waited_seconds"] >= int(task["contract"]["timeout_seconds"]):
                if self.ingest(SYSTEM, task["id"], f"deadline:{task['id']}:{task['attempt']}", "timeout", {"reason": "task execution deadline exceeded"})["accepted"]:
                    late.append(task["id"])
        return late

    def settle_waiting(self):
        blocked, unblocked = [], []
        for r in self.store.rows("SELECT id FROM engineering_tasks WHERE status IN ('queued','blocked','waiting_for_input') ORDER BY priority, created_at"):
            with self.store.tx():
                if (task := self._row(r["id"]))["status"] in WAITING and (state := self._settle(task)):
                    (unblocked if state == "queued" else blocked).append(task["id"])
        return blocked, unblocked

    def settle_workflows(self):
        for workflow in self.workflows():
            states = [self._row(task_id)["status"] for task_id in workflow["task_ids"]]
            first = lambda *wanted: next((w for w in wanted if w in states), None)  # noqa: E731, B023
            state = "released" if states and set(states) == {"released"} else "verified" if states and set(states) <= DONE else first("unknown", "requires_reconciliation", "failed", "cancelled") \
                or ("active" if first("leased", "running", "queued") else first("awaiting_approval", "review_required", "waiting_for_input", "blocked", "paused") or "active")
            if state != workflow["status"]:
                with self.store.tx():
                    self.store.db.execute("UPDATE engineering_workflows SET status=?,updated_at=? WHERE id=?", (state, now(), workflow["id"]))
                    self.store.log(SYSTEM, "engineering-workflow-state", workflow["id"], {"status": state})

    def tick(self):
        """One pass of the monitor. A part that fails is reported as a finding and does not stop the others."""
        errors = {}

        def part(name, fn, empty):
            try:
                return fn()
            except Exception as e:  # noqa: BLE001
                errors[name] = f"{type(e).__name__}: {e}"[:300]
                return empty
        part("tool calls", self.sync_runs, None)
        expired, deadlines = part("leases", self.expire_leases, []), part("deadlines", self.check_deadlines, [])
        part("evidence", self.artifacts.check_files, None)
        blocked, unblocked = part("dependencies", self.settle_waiting, ([], []))
        reviews = part("reviews", self.assign_reviews, [])
        part("workflows", self.settle_workflows, None)
        part("hook log", self.monitor.ingest_hooks, 0)
        for task_id in expired:
            self.alert("urgent", f"Engineering task {task_id} lost its lease and needs reconciliation.")
        for task_id in deadlines:
            self.alert("urgent", f"Engineering task {task_id} exceeded its execution deadline and needs reconciliation.")
        for task_id in blocked:
            self.alert("default", f"Engineering task {task_id} is blocked. Aerora shows what it waits for.")
        findings = part("findings", lambda: self.monitor.refresh(errors), [])
        return {"expired_leases": expired, "deadlines": deadlines, "blocked": blocked, "unblocked": unblocked, "reviews": reviews, "findings": len(findings), "errors": errors}

    # ---- the monitor's own life --------------------------------------------------------------------------------------------
    def _say(self, state, **more):
        self.store.save_setting("engineeringos.supervisor", {"state": state, "host": self.host, "pid": os.getpid(), "started_at": self._started_at, "heartbeat_at": now(), "poll_seconds": self.poll_seconds} | more)

    def wanted(self):
        return self.store.setting("engineeringos.control", {"state": "running"})["state"]

    def control(self, actor, action):
        """Start, stop, pause or resume the monitor in whichever process it runs. Every process follows the stored wish."""
        if not is_human(actor):
            raise RuleError("Only a person can control the supervisor")
        state = {"start": "running", "resume": "running", "pause": "paused", "stop": "stopped"}.get(action)
        if not state:
            raise RuleError("The action must be start, stop, pause or resume")
        with self.store.tx():
            self.store.save_setting("engineeringos.control", {"state": state, "by": actor, "at": now()})
            self.store.log(actor, "engineering-supervisor", action)
        if self._wake:
            self._wake.set()
        return self.status()

    def status(self):
        """What the monitor is really doing. A process that died cannot say so, so an old heartbeat counts as not running."""
        s = {"state": "stopped"} | self.store.setting("engineeringos.supervisor", {})
        beat, age = s.get("heartbeat_at") or s.get("started_at"), None
        if beat:
            age = max(0, round((datetime.now(UTC) - _dt(beat)).total_seconds()))
        alive = s["state"] in ("running", "paused", "error") and age is not None and age <= 3 * max(s.get("poll_seconds", self.poll_seconds), 1) + 10
        if s["state"] != "stopped" and not alive:
            s["state"] = "not_running"
        return s | {"wanted": self.wanted(), "alive": alive, "heartbeat_age_s": age, "this_process_monitors": bool(self._process_lock),
                    "coverage": "The monitor works only while Aerora or the separate aerora-supervisor program is running on this computer."}

    async def start(self):
        if self._task and not self._task.done():
            return bool(self._process_lock)
        self._wake = asyncio.Event()
        if self.wanted() != "stopped" and not self._acquire_process_lock() and not self.standby:
            return False
        if self._process_lock:
            self._started_at = now()
            self._say("running")
        self._task = asyncio.create_task(self._loop())
        return bool(self._process_lock)

    def _pass(self):
        wanted = self.wanted()
        if wanted == "stopped":
            if self._process_lock:
                self._say("stopped")
                self._release_process_lock()
            return
        if not self._process_lock:
            if not self._acquire_process_lock():
                return
            self._started_at = now()
        if wanted == "paused":
            return self._say("paused")
        errors = self.tick()["errors"]
        self._say("error" if errors else "running", **({"error": "; ".join(f"{k}: {v}" for k, v in errors.items())[:600]} if errors else {}))

    async def _loop(self):
        while True:
            self._wake.clear()
            for job in (self._pass, *self.local_work):
                try:
                    out = job()
                    if asyncio.iscoroutine(out):
                        await out
                except Exception as exc:  # noqa: BLE001 - a locked or broken database must not end the loop
                    try:
                        self._say("error", error=f"{type(exc).__name__}: {exc}"[:300])
                        self.alert("urgent", "Engineering supervisor monitor encountered an error; inspect its status in Aerora.")
                    except Exception:  # noqa: BLE001
                        pass
            try:
                await asyncio.wait_for(self._wake.wait(), self.poll_seconds)
            except TimeoutError:
                pass

    async def stop(self):
        task, self._task = self._task, None
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if self._process_lock:
            self._say("stopped", stopped_at=now())
            self._release_process_lock()

    def overview(self):
        counts = {s: 0 for s in sorted(TASK_STATES)} | {r["status"]: r["n"] for r in self.store.rows("SELECT status, count(*) AS n FROM engineering_tasks GROUP BY status")}
        return {"tasks": self.list(), "events": self.events(limit=100), "reviews": self.reviews("queued"), "registry": self.registry(),
                "supervisor": self.status(), "workflow_templates": self.workflow_templates(), "workflows": self.workflows(),
                "conflicts": self.conflicts(), "findings": self.monitor.open(), "requirements": self.governance.requirements(), "releases": self.governance.releases(),
                "gates": self.governance.gates(), "counts": counts}
