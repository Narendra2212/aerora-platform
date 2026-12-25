"""
evidence.py

Structured evidence packages (Phase 24, 27). Replaces the earlier
scaffold's weak closure evidence ("Automated run PASSED at <timestamp>",
just a string) with a real record containing what was actually measured.

An EvidencePackage is built incrementally as a task runs -- each phase
(baseline, plan, changes, diagnostics, final state) is recorded as it
happens, not reconstructed after the fact. It's written to
evidence/<TASK_ID>/ as separate JSON files per Phase 24's directory
layout, so a human (or Claude, later) can open just the piece they need
rather than parsing one giant blob.
"""

import datetime
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class EvidencePackage:
    task_id: str
    evidence_dir: str
    task_description: dict = field(default_factory=dict)
    baseline: dict = field(default_factory=dict)
    plan: dict = field(default_factory=dict)
    changes: dict = field(default_factory=dict)
    final_state: dict = field(default_factory=dict)
    diagnostics: dict = field(default_factory=dict)
    test_results: dict = field(default_factory=dict)
    hashes: dict = field(default_factory=dict)
    timestamps: dict = field(default_factory=dict)
    final_status: str = "IN_PROGRESS"
    failure_reason: str = ""
    blocker_reason: str = ""

    def _dir(self) -> Path:
        d = Path(self.evidence_dir) / self.task_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def record_timestamp(self, label: str):
        self.timestamps[label] = datetime.datetime.now(datetime.UTC).isoformat() + "Z"

    def write(self):
        """Persist every section to its own file, per Phase 24's layout."""
        d = self._dir()
        sections = {
            "task": self.task_description,
            "baseline": self.baseline,
            "plan": self.plan,
            "changes": self.changes,
            "final": self.final_state,
            "diagnostics": self.diagnostics,
            "test_results": self.test_results,
            "hashes": self.hashes,
            "timestamps": self.timestamps,
        }
        for name, content in sections.items():
            (d / f"{name}.json").write_text(json.dumps(content, indent=2, sort_keys=True, default=str))
        summary = {
            "task_id": self.task_id,
            "final_status": self.final_status,
            "failure_reason": self.failure_reason,
            "blocker_reason": self.blocker_reason,
        }
        (d / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True))
        return str(d)

    def to_closure_evidence(self) -> dict:
        """The structured record required by task_registry.close_task() --
        this is what replaces the old bare 'PASSED at <timestamp>' string.
        close_task() checks this has real content, not just that it exists."""
        if self.final_status != "PASSED":
            raise ValueError(
                f"Cannot produce closure evidence for a task whose final_status is "
                f"'{self.final_status}', not 'PASSED'."
            )
        if not self.changes and not self.diagnostics:
            raise ValueError(
                "Refusing to produce closure evidence with no recorded changes or "
                "diagnostics -- an evidence package with nothing measured in it is "
                "exactly the 'weak closure evidence' this module exists to prevent."
            )
        return {
            "task_id": self.task_id,
            "final_status": self.final_status,
            "operations_performed": list(self.changes.keys()) if isinstance(self.changes, dict) else self.changes,
            "verification_results": self.diagnostics,
            "evidence_dir": str(self._dir()),
            "timestamps": self.timestamps,
        }


def load_evidence_summary(evidence_dir: str, task_id: str) -> dict:
    p = Path(evidence_dir) / task_id / "summary.json"
    if not p.exists():
        raise FileNotFoundError(f"No evidence summary for task {task_id} at {p}")
    return json.loads(p.read_text())
