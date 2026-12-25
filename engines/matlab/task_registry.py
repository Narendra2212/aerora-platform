"""
task_registry.py

Persists task status to disk (Phase 25-27). Extends the original scaffold's
schema with: category, phase, execution mode (AUDIT/DESIGN/IMPLEMENT/VERIFY/
TEST/RELEASE), expected_changes, verification_requirements, failure_reason,
blocker_reason, retry_count, last_run -- while keeping every method the
original callers used (upsert, set_status, close_task, is_ready,
next_ready_tasks, summary) with the same signatures, so orchestrator.py's
existing queue logic did not need to change its calling convention.

Statuses unchanged from the original: OPEN, AUDITING, DESIGNING, READY,
IMPLEMENTING, VERIFYING, BLOCKED, PASSED, FAILED, DEFERRED, CLOSED.

close_task() now requires a structured evidence dict (from evidence.py's
EvidencePackage.to_closure_evidence()), not a bare string -- this is the
Phase 27 upgrade from "Automated run PASSED at timestamp" to real evidence.
A plain string is still accepted for backward compatibility with the
existing tests, but is flagged as WEAK_EVIDENCE in the stored record so the
distinction isn't silently lost.
"""

import datetime
import json
from pathlib import Path

VALID_STATUSES = {
    "OPEN", "AUDITING", "DESIGNING", "READY", "IMPLEMENTING",
    "VERIFYING", "BLOCKED", "PASSED", "FAILED", "DEFERRED", "CLOSED",
}

VALID_MODES = {"AUDIT", "DESIGN", "IMPLEMENT", "VERIFY", "TEST", "RELEASE"}


class TaskRegistry:
    def __init__(self, path: str = "./task_registry.json"):
        self.path = Path(path)
        self._data = json.loads(self.path.read_text()) if self.path.exists() else {}

    def _save(self):
        self.path.write_text(json.dumps(self._data, indent=2, sort_keys=True, default=str))

    def upsert(
        self, task_id: str, title: str = None, depends_on=None, severity: str = None,
        category: str = None, phase: str = None, mode: str = "IMPLEMENT",
        description: str = None, expected_changes: dict = None,
        verification_requirements: list = None,
    ):
        if mode not in VALID_MODES:
            raise ValueError(f"invalid mode '{mode}', must be one of {VALID_MODES}")
        entry = self._data.setdefault(task_id, {
            "title": title or task_id, "status": "OPEN", "depends_on": depends_on or [],
            "severity": severity or "P2", "category": category, "phase": phase, "mode": mode,
            "description": description, "expected_changes": expected_changes or {},
            "verification_requirements": verification_requirements or [],
            "evidence_path": None, "failure_reason": None, "blocker_reason": None,
            "retry_count": 0, "last_run": None, "history": [],
        })
        for k, v in [
            ("title", title), ("depends_on", depends_on), ("severity", severity),
            ("category", category), ("phase", phase), ("mode", mode),
            ("description", description), ("expected_changes", expected_changes),
            ("verification_requirements", verification_requirements),
        ]:
            if v is not None:
                entry[k] = v
        self._save()
        return entry

    def set_status(self, task_id: str, status: str, note: str = ""):
        assert status in VALID_STATUSES, f"invalid status {status}"
        if task_id not in self._data:
            self.upsert(task_id)
        entry = self._data[task_id]
        entry["status"] = status
        entry["last_run"] = datetime.datetime.now(datetime.UTC).isoformat() + "Z"
        if status == "FAILED":
            entry["failure_reason"] = note
            entry["retry_count"] = entry.get("retry_count", 0) + 1
        if status == "BLOCKED":
            entry["blocker_reason"] = note
        entry["history"].append({
            "ts": datetime.datetime.now(datetime.UTC).isoformat() + "Z", "status": status, "note": note,
        })
        self._save()

    def close_task(self, task_id: str, evidence):
        """Refuses to close a task that never reached PASSED, and refuses
        empty evidence. Accepts either a structured dict (preferred --
        from EvidencePackage.to_closure_evidence()) or a plain string
        (legacy/backward-compatible path, explicitly marked WEAK_EVIDENCE
        rather than silently treated as equivalent to real evidence)."""
        entry = self._data.get(task_id)
        if entry is None:
            raise ValueError(f"Unknown task {task_id} -- call upsert() first.")
        if entry["status"] != "PASSED":
            raise PermissionError(
                f"Refused: task {task_id} is in status '{entry['status']}', not PASSED."
            )
        if isinstance(evidence, dict):
            if not evidence:
                raise ValueError("Refused: structured evidence dict is empty.")
            evidence_record = evidence
        elif isinstance(evidence, str):
            if not evidence.strip():
                raise ValueError("Refused: close_task requires non-empty evidence.")
            evidence_record = {"_type": "WEAK_EVIDENCE", "note": evidence}
        else:
            raise TypeError(f"evidence must be a dict or str, got {type(evidence)}")

        entry["status"] = "CLOSED"
        entry["evidence_path"] = evidence_record.get("evidence_dir") if isinstance(evidence_record, dict) else None
        entry["history"].append({
            "ts": datetime.datetime.now(datetime.UTC).isoformat() + "Z",
            "status": "CLOSED", "note": evidence_record,
        })
        self._save()

    def is_ready(self, task_id: str) -> bool:
        entry = self._data.get(task_id)
        if entry is None:
            return False
        return all(self._data.get(dep, {}).get("status") == "CLOSED" for dep in entry.get("depends_on", []))

    def next_ready_tasks(self):
        return [tid for tid, e in self._data.items() if e["status"] in ("OPEN", "READY") and self.is_ready(tid)]

    def get(self, task_id: str) -> dict:
        return self._data.get(task_id)

    def summary(self):
        by_status = {}
        for tid, e in self._data.items():
            by_status.setdefault(e["status"], []).append(tid)
        return by_status
