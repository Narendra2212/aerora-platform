"""Runs EngineeringOS work with the agents that Aerora already has. This is the only place where a task meets a model.

A specialist, the verifier and the CTO run on the Agents engine, under their own identity and with the prompt from
.claude/agents. Their tool calls go through Hub like all others, so a person still approves every change.
Claude Code sessions are the other way to work: a person starts one with that agent's token, and it claims its task itself.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import uuid
from datetime import UTC, datetime, timedelta

from .agents import _tool
from .engineering_artifacts import TYPES
from .engineeringos import ACTIVE, CTO, DONE, SCOPED, SYSTEM, WAITING, _stamp
from .errors import RuleError
from .store import is_human, now

TEXT, LIST, OBJECT = {"type": "string"}, {"type": "array", "items": {"type": "string"}}, {"type": "object"}
RESULTS = {"type": "array", "items": {"type": "object", "properties": {"criterion": TEXT, "result": {"type": "string", "enum": ["pass", "fail", "not_shown"]}, "evidence": LIST, "note": TEXT}, "required": ["criterion", "result"], "additionalProperties": False}}
DEFAULTS = {"auto_dispatch": False, "auto_review": False, "max_parallel": 2}

HERE = """

## In this runtime

You run inside Aerora and have only the tools listed for this job. There is no shell, no file editor and no web access, whatever the text above says.
{how}"""
SPECIALIST = """- Call task_brief first. It holds your contract: the exact source revisions, the limits and what counts as done.
- Work only on that task. Use only the connectors that it allows.
- Keep what you find: save_report for your own analysis, save_run_output for the answer of a tool call. Each returns an evidence ID.
- If a value is missing, or two sources disagree, call request_input with the question and stop. Never estimate a requirement, load, limit or material value.
- End with complete_task. Give a result for every acceptance criterion, copied word for word, with the evidence that shows it. Say not_shown when you could not show it. A reviewer checks it."""
VERIFIER = """- Call review_brief first. You did not do this work. Judge it from the evidence and not from the author's summary.
- Use read_evidence for the files. Check the revision, the units, the method, the assumptions and every acceptance criterion.
- End with submit_review. Choose verified only if the evidence shows every criterion. Choose insufficient_evidence when you cannot tell."""
SUPERVISOR = """- Call operations_report first, then open the tasks that matter with read_task.
- You plan, delegate, question and block. You never approve: a person decides on tool calls, budgets, missing requirements and releases.
- Give each task one specialist, exact source revisions, limits, acceptance criteria that can be checked, and the evidence that you expect.
- Put text in missing_information when an input does not exist yet. The task then waits for a person.
- End with a decision package: facts with their record IDs, risks, what you started, and the decisions that only the engineering owner can make."""

SPECIALIST_TOOLS = [
    _tool("task_brief", "Your task: contract, baseline, earlier results it builds on, and the notes of reviewers.", {}),
    _tool("report_progress", "Record a short note on how far the work is.", {"note": TEXT}, ["note"]),
    _tool("request_input", "Ask a person for a value that is missing or contradictory. The task waits. Finish after this call.", {"question": TEXT}, ["question"]),
    _tool("save_report", "Save your analysis as a new text file and record it as evidence and as an artifact of this task.", {"name": TEXT, "text": TEXT, "type": {"type": "string", "enum": list(TYPES)}, "made_from": LIST}, ["name", "text"]),
    _tool("save_run_output", "Save the full answer of one of this task's finished tool calls as evidence.", {"run_id": {"type": "integer"}}, ["run_id"]),
    _tool("register_artifact", "Record a file that a tool made inside the project folder, with its exact revision.", {"name": TEXT, "revision": TEXT, "type": {"type": "string", "enum": list(TYPES)}, "path": TEXT, "tool": TEXT, "made_from": LIST}, ["name", "revision", "type", "path"]),
    _tool("complete_task", "Report the work as finished. It then goes to an independent reviewer.",
          {"result_summary": TEXT, "acceptance_results": RESULTS, "evidence_ids": LIST, "assumptions": LIST, "deviations": LIST, "remaining_risks": LIST, "recommended_next_step": TEXT}, ["result_summary", "acceptance_results", "evidence_ids", "assumptions", "deviations", "remaining_risks"]),
]
VERIFIER_TOOLS = [
    _tool("review_brief", "The task under review: contract, completion report, evidence and artifacts.", {}),
    _tool("read_evidence", "Part of a text evidence file of this task, after its checksum was checked.", {"evidence_id": TEXT, "first_line": {"type": "integer", "minimum": 1}}, ["evidence_id"]),
    _tool("submit_review", "Your decision. It can be made once.", {"result": {"type": "string", "enum": ["verified", "rejected", "insufficient_evidence"]}, "evidence_ids": LIST, "criteria": RESULTS, "note": TEXT}, ["result", "evidence_ids", "criteria", "note"]),
]
CTO_TOOLS = [
    _tool("operations_report", "Counts, open findings, queues, workflows, connector health and the decisions that are needed.", {}),
    _tool("agent_registry", "The specialists with their field, skills and allowed connectors.", {}),
    _tool("read_task", "One task with its events, evidence, reviews and blockers.", {"task_id": TEXT}, ["task_id"]),
    _tool("change_impact", "What rests on a source or artifact, by name.", {"source": TEXT}, ["source"]),
    _tool("create_task", "Give one specialist a bounded task.", {
        "title": TEXT, "objective": TEXT, "agent": TEXT, "baseline": OBJECT, "depends_on": LIST, "priority": {"type": "integer", "minimum": 1, "maximum": 5}, "inputs": OBJECT, "units": OBJECT, "exclusions": LIST, "assumptions": LIST, "missing_information": LIST,
        "acceptance": LIST, "verification": TEXT, "outputs": LIST, "connectors": LIST, "writes": LIST, "risk": {"type": "string", "enum": ["read", "write", "critical"]}, "timeout_seconds": {"type": "integer", "minimum": 60}, "rollback": TEXT},
        ["title", "objective", "agent", "baseline", "acceptance", "verification", "outputs", "connectors", "risk", "timeout_seconds", "rollback"]),
    _tool("start_task", "Start the specialist of a task that is ready.", {"task_id": TEXT}, ["task_id"]),
    _tool("assign_review", "Choose the independent reviewer of finished work.", {"task_id": TEXT, "reviewer": TEXT, "note": TEXT}, ["task_id", "reviewer"]),
    _tool("request_revision", "Send finished work back with what has to change.", {"task_id": TEXT, "note": TEXT}, ["task_id", "note"]),
    _tool("retry_task", "Retry a task that failed cleanly.", {"task_id": TEXT, "note": TEXT}, ["task_id", "note"]),
    _tool("block_task", "Hold back a task that has not started, with the reason. An empty reason lifts your own block.", {"task_id": TEXT, "reason": TEXT}, ["task_id", "reason"]),
    _tool("set_priority", "1 is first, 5 is last.", {"task_id": TEXT, "priority": {"type": "integer", "minimum": 1, "maximum": 5}}, ["task_id", "priority"]),
    _tool("cancel_task", "Cancel a task.", {"task_id": TEXT, "note": TEXT}, ["task_id", "note"]),
    _tool("recommend_release", "Put a release before the engineering owner. This releases nothing.", {"gate": TEXT, "task_ids": LIST, "note": TEXT}, ["gate", "task_ids", "note"]),
]


class Execution:
    def __init__(self, supervisor, agents, hub, alert=lambda p, t: None):
        self.eos, self.agents, self.hub, self.store, self.alert, self._cli = supervisor, agents, hub, supervisor.store, alert, None
        agents.on_end = self._ended
        agents.extra |= {"task_brief": self._brief, "report_progress": self._progress, "request_input": self._ask, "save_report": self._save_report, "save_run_output": self._save_run, "register_artifact": self._register, "complete_task": self._complete,
                         "review_brief": self._review_brief, "read_evidence": self._read_evidence, "submit_review": self._submit,
                         "operations_report": lambda rid, s, a: self.eos.monitor.report(self.eos.governance.connectors(self.hub)), "agent_registry": lambda rid, s, a: [{k: x[k] for k in ("name", "department", "description", "skills", "allowed_connectors")} for x in self.eos.registry()["agents"]],
                         "read_task": lambda rid, s, a: self.eos.detail(a["task_id"]), "change_impact": lambda rid, s, a: self.eos.artifacts.impact(a["source"]), "create_task": self._create, "start_task": lambda rid, s, a: self.dispatch(s["identity"], a["task_id"]),
                         "assign_review": lambda rid, s, a: self.eos.request_review(s["identity"], a["task_id"], a["reviewer"], note=a.get("note", "")), "request_revision": lambda rid, s, a: self.eos.request_revision(s["identity"], a["task_id"], a["note"]),
                         "retry_task": lambda rid, s, a: self.eos.retry(s["identity"], a["task_id"], a["note"]), "block_task": lambda rid, s, a: self.eos.hold(s["identity"], a["task_id"], a["reason"]),
                         "set_priority": lambda rid, s, a: self.eos.update(s["identity"], a["task_id"], priority=a["priority"]), "cancel_task": lambda rid, s, a: self.cancel(s["identity"], a["task_id"], a["note"]),
                         "recommend_release": lambda rid, s, a: self.eos.governance.recommend(s["identity"], a["gate"], a["task_ids"], a["note"])}

    # ---- what can run here -------------------------------------------------------------------------
    def settings(self) -> dict:
        return DEFAULTS | self.store.setting("engineeringos.execution", {})

    def save_settings(self, actor, b) -> dict:
        if not is_human(actor):
            raise RuleError("Only a person can change how agents are started")
        s = self.settings() | {k: b[k] is True for k in ("auto_dispatch", "auto_review") if k in b}
        if "max_parallel" in b:
            if isinstance(b["max_parallel"], bool) or b["max_parallel"] not in range(1, 9):
                raise RuleError("Between 1 and 8 agents can work at the same time")
            s["max_parallel"] = int(b["max_parallel"])
        with self.store.tx():
            self.store.save_setting("engineeringos.execution", s)
            self.store.log(actor, "engineering-execution", "settings", s)
        return s

    def backends(self) -> list[dict]:
        on = self.agents.settings()["on"]
        done = self.store.rows("SELECT max(updated_at) AS at FROM agent_runs WHERE status='done'")[0]["at"]
        if self._cli is None:  # asked once: starting the program takes a moment
            path, version = shutil.which("claude"), ""
            if path:
                try:
                    version = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=15).stdout.strip()[:80]
                except (OSError, subprocess.SubprocessError):
                    version = "did not answer"
            self._cli = {"installed": bool(path), "version": version}
        return [{"id": "aerora-agents", "label": "Aerora's own agents", "available": on, "detail": "Turned on. A Claude sign-in is checked when a job starts." if on else "Turned off under Jobs and limits", "last_success": done},
                {"id": "claude-code", "label": "Claude Code session", "available": self._cli["installed"], "version": self._cli["version"],
                 "detail": "Started by a person with that agent's token. Aerora does not start it." if self._cli["installed"] else "The claude program is not installed on this computer", "last_success": None}]

    def fleet(self) -> list[dict]:
        """Each registered agent with what it does now. Nobody is called available because a prompt file exists."""
        on, tasks, seen = self.agents.settings()["on"], self.eos.list(), {a["agent"]: a for a in self.eos.monitor.activity()}
        known, out = {c: v.cfg.get("enabled", True) for c, v in self.hub.connectors.items()}, []
        for a in self.eos.registry()["agents"]:
            mine = [t for t in tasks if t["accountable_agent"] == a["name"]]
            held = next((t for t in mine if t["status"] in ACTIVE), None)
            runs = self.store.rows("SELECT id,status,note,spent,updated_at FROM agent_runs WHERE role=? ORDER BY id DESC LIMIT 200", a["name"])
            busy = next((r for r in runs if r["status"] == "running"), None)
            allowed = [c for c in a["allowed_connectors"] if c != "*"]
            out.append(a | {"status": "working" if busy or held and held["status"] != "awaiting_approval" else "waiting for approval" if held else "ready" if on and a["definition_available"] else "not available",
                            "why": "" if on and a["definition_available"] else "No agent definition" if not a["definition_available"] else "Aerora's agents are off. A Claude Code session with its token can still work.",
                            "task": held and {"id": held["id"], "title": held["title"], "status": held["status"]}, "heartbeat_at": held and held["heartbeat_at"], "connectors": [{"id": c, "enabled": bool(known.get(c))} for c in allowed],
                            "jobs": len(runs), "spent_usd": round(sum(r["spent"] for r in runs), 4), "last_success": next((r["updated_at"] for r in runs if r["status"] == "done"), None), "last_problem": next(({"at": r["updated_at"], "note": r["note"]} for r in runs if r["status"] in ("failed", "refused", "limit")), None),
                            "verified": sum(t["status"] in DONE for t in mine), "open": sum(t["status"] not in DONE | {"cancelled"} for t in mine), "claude_code": seen.get(a["name"]), "runtime_verified": any(r["status"] == "done" for r in runs)})
        return out

    def _prompt(self, name, how) -> tuple[str, dict]:
        """The agent's own definition, and which version of it was used."""
        spec = next((a for a in self.eos.registry()["agents"] if a["name"] == name), None)
        if not spec or not spec["definition_available"]:
            raise RuleError(f"There is no definition for the agent {name}")
        text = (self.store.workspace / spec["prompt"]["path"]).read_text(encoding="utf-8")
        body = text.split("---", 2)[2] if text.startswith("---") else text
        return body.split("## Agent-specific connector context")[0].strip() + HERE.format(how=how), spec

    # ---- starting work ----------------------------------------------------------------------------------
    def dispatch(self, actor, task_id) -> dict:
        """Claim a ready task for its specialist and start it."""
        self.eos._lead(actor, "start a task")
        self.agents._allowed()
        task = self.eos.get(task_id)
        if task["manual"]:
            raise RuleError("A person took this task over")
        if task["status"] not in WAITING:
            raise RuleError(f"Task is {task['status'].replace('_', ' ')} and cannot be started")
        if why := self.eos.blockers(task):
            raise RuleError("Task is blocked: " + "; ".join(b["detail"] for b in why))
        left = task["contract"]["budget"].get("usd", 0) - task["spent_usd"]
        if left <= 0:
            raise RuleError("This task has no money for a model. A person can set its budget")
        prompt, spec = self._prompt(task["accountable_agent"], SPECIALIST)
        before = self.agents.get_row(task["agent_run_id"]) if task["agent_run_id"] else None
        with self.store.tx():
            self.eos.claim(SYSTEM, task_id, task["accountable_agent"])
            if before and before["status"] in ("done", "waiting", "limit"):  # it stopped for an answer or for its budget, so its work so far is still good
                self.store.db.execute("UPDATE agent_runs SET setup=? WHERE id=?", (json.dumps(json.loads(before["setup"]) | {"limit_usd": before["spent"] + left}, ensure_ascii=False), before["id"]))
                job = self.agents.resume(actor, before["id"], "A person answered or changed a limit. Read task_brief again and go on.")
            else:
                job = self.agents.start_assigned(actor, name=spec["name"], label=spec["department"], prompt=prompt, task=f"Do EngineeringOS task {task_id}: {task['title']}", tools=SPECIALIST_TOOLS,
                                                 connectors=sorted({e.split(":")[0] for e in task["contract"]["tool_allowlist"]}), identity=SCOPED + spec["name"], task_id=task_id, purpose="task", limit_usd=left, prompt_sha256=spec["prompt"]["sha256"])
            self.store.db.execute("UPDATE engineering_tasks SET agent_run_id=? WHERE id=?", (job["id"], task_id))
            self.eos.ingest(SYSTEM, task_id, f"agent-{job['id']}:started:{task['revision']}", "started", {"agent_job": job["id"], "prompt_sha256": spec["prompt"]["sha256"]})
        return self.eos.get(task_id)

    def start_review(self, actor, review_id) -> dict:
        self.eos._lead(actor, "start a review")
        review = self.eos.review(review_id)
        if review["status"] != "queued" or is_human(review["reviewer"]):
            raise RuleError("A person has to do this review" if is_human(review["reviewer"]) else f"This review is {review['status'].replace('_', ' ')}")
        if any(r["purpose"] == "review" and r["review_id"] == review_id for r in self._live()):
            raise RuleError("The reviewer is already working on it")
        prompt, spec = self._prompt(review["reviewer"], VERIFIER)
        return self.agents.start_assigned(actor, name=spec["name"], label=spec["department"], prompt=prompt, task=f"Review EngineeringOS task {review['task_id']} (review {review_id})", tools=VERIFIER_TOOLS, base=False,
                                          identity=SCOPED + spec["name"], task_id=review["task_id"], purpose="review", review_id=review_id, prompt_sha256=spec["prompt"]["sha256"])

    def start_cto(self, actor, text) -> dict:
        """One working session of the AI CTO. It ends with a report; it is not a process that keeps running."""
        if not is_human(actor):
            raise RuleError("Only a person can start the CTO")
        if not 5 <= len(text := str(text or "").strip()) <= 20_000:
            raise RuleError("Describe what the CTO should look at in at least a few words")
        if any(r["purpose"] == "cto" for r in self._live()):
            raise RuleError("The CTO is already working")
        prompt, spec = self._prompt(CTO, SUPERVISOR)
        return self.agents.start_assigned(actor, name=CTO, label="AI CTO", prompt=prompt, task=text, tools=CTO_TOOLS, base=False, identity=SCOPED + CTO, purpose="cto", prompt_sha256=spec["prompt"]["sha256"])

    def cancel(self, actor, task_id, note="") -> dict:
        task = self.eos.cancel(actor, task_id, note)
        if task["agent_run_id"] in self.agents._tasks:
            self.agents.stop(actor, task["agent_run_id"])
        elif task["agent_run_id"] and task["status"] == "cancel_requested":
            self._ended(task["agent_run_id"], "stopped", "Cancelled")
        return self.eos.get(task_id)

    def _live(self) -> list[dict]:
        out = []
        for rid in list(self.agents._tasks):
            setup = json.loads(self.agents.get_row(rid)["setup"])
            if setup.get("purpose"):
                out.append({"id": rid} | {k: setup.get(k) for k in ("purpose", "task_id", "review_id")})
        return out

    # ---- the pass in this process ----------------------------------------------------------------------------
    def pump(self):
        """Keep the leases of working agents alive, continue the ones whose approval was decided, and start what is ready."""
        for t in self.store.rows(f"SELECT id,status,agent_run_id,accountable_agent FROM engineering_tasks WHERE agent_run_id IS NOT NULL AND status IN ({','.join('?' * (len(ACTIVE) + 2))})", *sorted(ACTIVE), "cancel_requested", "unknown"):
            rid, at_work = t["agent_run_id"], t["agent_run_id"] in self.agents._tasks
            run = self.agents.get_row(rid)
            if t["status"] == "unknown":
                if at_work:
                    self.agents.stop(SYSTEM, rid)
            elif at_work:
                if t["status"] != "cancel_requested":
                    self._beat(t)
            elif t["status"] == "cancel_requested":
                self._ended(rid, "stopped", "Cancelled")
            elif run["status"] == "waiting" and t["status"] == "running" and not any(self.hub.run(c)["status"] in ("pending", "running") for c in json.loads(run["calls"])):
                if self.agents.settings()["on"] and self.eos.wanted() != "stopped":
                    self._beat(t)
                    self.agents.resume(SYSTEM, rid)
            elif run["status"] == "waiting":
                if t["status"] == "running":
                    self._beat(t)
            else:
                self._ended(rid, run["status"], run["note"])
        s = self.settings()
        if not self.agents.settings()["on"] or self.eos.wanted() != "running":
            return
        free = s["max_parallel"] - len([r for r in self._live() if r["purpose"] != "cto"])
        if s["auto_dispatch"]:
            for r in self.store.rows("SELECT id FROM engineering_tasks WHERE status='queued' AND manual=0 ORDER BY priority, created_at, rowid"):
                task = self.eos.get(r["id"])
                if free <= 0:
                    break
                if task["contract"]["budget"].get("usd", 0) - task["spent_usd"] <= 0:
                    continue
                try:
                    self.dispatch(SYSTEM_CTO, r["id"])
                    free -= 1
                except RuleError:
                    continue  # the task shows what it waits for; one that cannot start must not hold up the next
        if s["auto_review"]:
            for r in self.eos.reviews("queued"):
                if free > 0 and not is_human(r["reviewer"]) and not self._tried(r["id"]):
                    try:
                        self.start_review(SYSTEM_CTO, r["id"])
                        free -= 1
                    except RuleError:
                        continue

    def _tried(self, review_id):
        """A reviewer that ended without a decision is not started again by itself."""
        return any(json.loads(r["setup"]).get("review_id") == review_id for r in self.store.rows("SELECT setup FROM agent_runs WHERE task_id=?", self.eos.review(review_id)["task_id"]))

    def _beat(self, t):
        until = _stamp(datetime.now(UTC) + timedelta(seconds=max(self.eos.lease_seconds, 3 * self.eos.poll_seconds)))
        with self.store.tx():
            self.store.db.execute("UPDATE engineering_tasks SET heartbeat_at=?, lease_until=CASE WHEN status='awaiting_approval' THEN NULL ELSE ? END WHERE id=? AND lease_owner=?", (now(), until, t["id"], t["accountable_agent"]))

    def recover(self):
        """After a start: jobs of the last session have ended, so settle the tasks that they held."""
        self.eos.sync_runs()
        for t in self.store.rows(f"SELECT id,agent_run_id,status FROM engineering_tasks WHERE agent_run_id IS NOT NULL AND status IN ({','.join('?' * (len(ACTIVE) + 1))})", *sorted(ACTIVE), "cancel_requested"):
            run = self.agents.get_row(t["agent_run_id"])
            if run["status"] not in ("running", "waiting"):
                self._ended(run["id"], run["status"], run["note"])

    def _ended(self, rid, status, note):
        """An agent job stopped. What its task becomes depends on what is known, never on hope."""
        setup = json.loads(self.agents.get_row(rid)["setup"])
        if setup.get("purpose") != "task":
            return
        with self.store.tx():
            task = self.eos.get(setup["task_id"])
            if task["agent_run_id"] != rid or task["status"] not in ACTIVE | {"cancel_requested"} or status == "waiting":
                return
            move, detail = lambda s, why, **c: self.eos._move(SYSTEM, task["id"], s, why, **c), f"Agent job {rid}: {note or status}"[:600]
            open_ = self.store.rows("SELECT id,status FROM runs WHERE task_id=? AND status IN ('pending','running')", task["id"])
            if any(r["status"] == "running" for r in open_):
                return  # an approved call is still at work; the next pass looks again
            if task["status"] == "cancel_requested":
                move("cancelled", detail)
            elif status == "done":  # it finished without complete_task, so nothing was shown
                self.eos.ingest(SYSTEM, task["id"], f"agent-{rid}:ended:{task['revision']}", "completed", {"note": "The agent stopped without a completion report"})
            elif status == "limit":
                move("blocked", detail, blocked_reason=f"budget: {note}", hold_reason="The agent reached a limit. Raise it, then lift this block")
            else:
                move("failed", detail, failure_reason=detail)

    # ---- tools of the specialist ---------------------------------------------------------------------------------
    def _brief(self, rid, setup, a):
        t = self.eos.get(setup["task_id"])
        earlier = [{"task": d["id"], "title": d["title"], "status": d["status"], "summary": (self.eos.completion(d["id"]) or {}).get("result_summary", ""), "evidence": [e["evidence_ref"] for e in d["evidence"]],
                    "artifacts": [{k: x[k] for k in ("id", "name", "revision", "type", "storage", "sha256", "status")} for x in self.eos.artifacts.list(task_id=d["id"])]} for d in map(self.eos.get, t["dependencies"])]
        return {k: t[k] for k in ("id", "title", "objective", "domain", "human_owner", "baseline", "attempt", "contract", "deadline_at", "spent_usd")} | {"evidence": t["evidence"], "builds_on": earlier, "stale_reason": t["stale_reason"], "open_requirements": self.eos.governance.unresolved()}

    def _report(self, rid, setup, kind, payload):
        return self.eos.ingest(setup["identity"], setup["task_id"], f"agent-{rid}:{kind}:{uuid.uuid4().hex[:12]}", kind, payload)

    def _progress(self, rid, setup, a):
        return self._report(rid, setup, "progress", {"note": a["note"]})

    def _ask(self, rid, setup, a):
        self._report(rid, setup, "waiting_for_input", {"question": a["question"][:500]})
        return {"status": "waiting_for_input", "next": "Finish now with one sentence. You are started again when a person has answered."}

    def _folder(self, task_id):
        folder = self.store.inside(f"reports/engineeringos/{task_id}")
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _write(self, task_id, name, text, suffix):
        """Always a new file. Evidence that was recorded before must not change."""
        base, n = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.")[:80] or "report", 1
        while True:
            path = self._folder(task_id) / f"{base}-{n}{suffix}"
            try:
                with path.open("x", encoding="utf-8", newline="\n") as f:
                    f.write(text)
                return path.relative_to(self.store.workspace).as_posix(), n
            except FileExistsError:
                n += 1

    def _save_report(self, rid, setup, a):
        if not a["text"].strip() or len(a["text"]) > 400_000:
            raise RuleError("A report needs text, up to 400,000 characters")
        path, n = self._write(setup["task_id"], a["name"], a["text"], ".md")
        art = self.eos.artifacts.register(setup["identity"], name=f"{setup['task_id']}/{a['name'][:120]}", revision=str(n), type=a.get("type", "report"), path=path, task_id=setup["task_id"], tool=f"Aerora agent job {rid}, {setup['model']}", inputs=a.get("made_from", []))
        return {k: art[k] for k in ("id", "evidence_ref", "sha256", "revision")} | {"path": path}

    def _save_run(self, rid, setup, a):
        run = self.hub.run(a["run_id"])
        if run["task_id"] != setup["task_id"]:
            raise RuleError("That tool call belongs to another task")
        if run["status"] != "done":
            raise RuleError(f"That call is {run['status']}, so it has no result to keep")
        head = json.dumps({k: run[k] for k in ("id", "connector", "tool", "args", "risk", "requested_by", "decided_by", "created_at", "finished_at")}, indent=1, ensure_ascii=False)
        path, _ = self._write(setup["task_id"], f"run-{run['id']}", f"{head}\n\n{run['result'] or ''}", ".txt")
        art = self.eos.artifacts.register(setup["identity"], name=f"{setup['task_id']}/run-{run['id']}", revision=path.rsplit("-", 1)[1].split(".")[0], type="tool_output", path=path, task_id=setup["task_id"], tool=f"{run['connector']}: {run['tool']}")
        return {k: art[k] for k in ("id", "evidence_ref", "sha256")} | {"path": path}

    def _register(self, rid, setup, a):
        return self.eos.artifacts.register(setup["identity"], name=a["name"], revision=a["revision"], type=a["type"], path=a["path"], task_id=setup["task_id"], tool=a.get("tool", ""), inputs=a.get("made_from", []))

    def _complete(self, rid, setup, a):
        tid = setup["task_id"]
        if left := self.store.rows("SELECT id FROM runs WHERE task_id=? AND status IN ('pending','running')", tid):
            raise RuleError(f"Run {', '.join(str(r['id']) for r in left)} has not ended. Finish now; you are started again after the decision")
        hashes = []
        for ref in a["evidence_ids"]:
            hashes.append(self.store.get(ref)["data"].get("sha256", ""))
        runs = [r["id"] for r in self.store.rows("SELECT id FROM runs WHERE task_id=? ORDER BY id", tid)]
        t, arts = self.eos.get(tid), self.eos.artifacts.list(task_id=tid)
        self._report(rid, setup, "completed", a | {"task_id": tid, "agent_id": t["accountable_agent"], "artifact_hashes": hashes, "tool_execution_ids": runs, "source_revision": t["baseline"], "modified_artifacts": [x["id"] for x in arts], "output_revision": {x["name"]: x["revision"] for x in arts}})
        done = self.eos.completion(tid)
        return {"status": self.eos.get(tid)["status"], "gate": done.get("completion_gate", "complete"), "not_shown": done.get("acceptance_open", [])}

    # ---- tools of the verifier and the CTO ---------------------------------------------------------------------------
    def _review_brief(self, rid, setup, a):
        t = self.eos.detail(setup["task_id"])
        return {k: t[k] for k in ("id", "title", "objective", "accountable_agent", "baseline", "contract", "completion", "evidence", "artifacts", "runs", "stale_reason", "attempt")} | {"review": self.eos.review(setup["review_id"]), "open_requirements": self.eos.governance.unresolved()}

    def _read_evidence(self, rid, setup, a):
        if a["evidence_id"] not in {e["evidence_ref"] for e in self.eos.get(setup["task_id"])["evidence"]}:
            raise RuleError("That evidence is not attached to the task under review")
        item = self.store.get(a["evidence_id"])
        self.store.check_evidence(item)
        path = self.store.inside(item["data"]["path"])
        with path.open("rb") as f:
            if b"\0" in f.read(4096) or path.stat().st_size > 20 * 2**20:
                raise RuleError("This file is not text that can be read here. Say so, and do not verify what rests on it")
        lines, first = path.read_text(encoding="utf-8", errors="replace").splitlines(), a.get("first_line", 1)
        return {"path": item["data"]["path"], "sha256": item["data"]["sha256"], "lines": len(lines), "text": "\n".join(lines[first - 1:first + 399])}

    def _submit(self, rid, setup, a):
        wanted = [str(c) for c in self.eos.get(setup["task_id"])["contract"]["acceptance"]]
        shown = {c["criterion"] for c in a["criteria"] if c["result"] == "pass"}
        if a["result"] == "verified" and (open_ := [c for c in wanted if c not in shown]):
            raise RuleError("You can verify only if you passed every criterion, copied word for word. Open: " + "; ".join(open_))
        note = a["note"] + "".join(f"\n- {c['result']}: {c['criterion']}{'. ' + c['note'] if c.get('note') else ''}" for c in a["criteria"])
        return self.eos.decide_review(setup["identity"], setup["review_id"], a["result"], a["evidence_ids"], note)

    def _create(self, rid, setup, a):
        owner = self.agents.get_row(rid)["created_by"]  # the person who started the CTO answers for what it plans
        contract = {"inputs": a.get("inputs", {}), "units": a.get("units", {}), "exclusions": a.get("exclusions", []), "assumptions": a.get("assumptions", []), "missing_information": a.get("missing_information", []), "acceptance": a["acceptance"], "verification": a["verification"],
                    "outputs": a["outputs"], "tool_allowlist": a["connectors"], "writes": a.get("writes", []), "risk": a["risk"], "budget": {"usd": 0, "retries": 1}, "timeout_seconds": a["timeout_seconds"], "approvals": [] if a["risk"] == "read" else ["A person approves each change in Aerora"], "rollback": a["rollback"]}
        t = self.eos.create(setup["identity"], title=a["title"], objective=a["objective"], accountable_agent=a["agent"], human_owner=owner, baseline=a["baseline"], dependencies=a.get("depends_on", []), priority=a.get("priority", 3), contract=contract)
        return {k: t[k] for k in ("id", "status", "accountable_agent")} | {"note": "Its budget is 0 until a person sets one."}


SYSTEM_CTO = SCOPED + CTO  # automatic starts act with the supervisor's authority, which ends where a person's begins
