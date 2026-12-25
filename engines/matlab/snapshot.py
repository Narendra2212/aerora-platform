"""
snapshot.py

Model snapshot + comparison engine (Phases 12, 13, 32).

A snapshot is a JSON-serializable dict capturing enough of the model's
state to detect unintended changes: block inventory, declared parameters
of interest, and connections. It is deliberately NOT a full serialization
of every parameter on every block -- that would be enormous and mostly
noise. Instead, `create_model_snapshot` takes an explicit list of block
paths and parameter names to watch, matching the "expected change list
must be explicit" rule from Phase 32.

This module has no dependency on matlab.engine directly -- it operates on
plain dicts that matlab_tools.py's MatlabSession populates by calling
MATLAB. That separation means snapshot diffing logic is fully unit-testable
without mocking MATLAB at all (see tests/test_snapshot.py).
"""

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class Snapshot:
    model_name: str
    solver_info: dict
    blocks: dict  # {block_path: {"block_type": ..., "parameters": {name: value}}}
    connections: list  # [{"source": ..., "source_port": ..., "dest": ..., "dest_port": ...}]
    taken_at: str

    def to_dict(self) -> dict:
        return {
            "model_name": self.model_name,
            "solver_info": self.solver_info,
            "blocks": self.blocks,
            "connections": self.connections,
            "taken_at": self.taken_at,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Snapshot":
        return cls(
            model_name=d["model_name"], solver_info=d["solver_info"],
            blocks=d["blocks"], connections=d["connections"], taken_at=d["taken_at"],
        )

    def save(self, path: str):
        Path(path).write_text(json.dumps(self.to_dict(), indent=2, sort_keys=True, default=str))

    @classmethod
    def load(cls, path: str) -> "Snapshot":
        return cls.from_dict(json.loads(Path(path).read_text()))


@dataclass
class ChangeSet:
    """A declared set of changes a task expects to make -- the 'expected'
    side of expected-vs-actual comparison. Populated by the task/step
    definition, not inferred."""
    parameter_changes: dict = field(default_factory=dict)  # {(block, param): new_value}
    lines_added: list = field(default_factory=list)        # [{"source":..., "dest":...}]
    lines_removed: list = field(default_factory=list)
    blocks_added: list = field(default_factory=list)
    blocks_removed: list = field(default_factory=list)


@dataclass
class ComparisonResult:
    expected_and_matched: list
    unexpected_parameter_changes: list
    unexpected_line_additions: list
    unexpected_line_removals: list
    unexpected_block_additions: list
    unexpected_block_removals: list
    solver_changed_without_authorization: bool
    missing_expected_changes: list  # things the ChangeSet said would happen but didn't

    @property
    def is_clean(self) -> bool:
        """True only if every actual change was expected AND every expected
        change actually happened. A task should FAIL if this is False."""
        return not (
            self.unexpected_parameter_changes
            or self.unexpected_line_additions
            or self.unexpected_line_removals
            or self.unexpected_block_additions
            or self.unexpected_block_removals
            or self.solver_changed_without_authorization
            or self.missing_expected_changes
        )


def _connection_key(conn: dict) -> tuple:
    return (conn.get("source"), conn.get("source_port"), conn.get("dest"), conn.get("dest_port"))


def compare_snapshots(before: Snapshot, after: Snapshot, expected: ChangeSet = None) -> ComparisonResult:
    """Diff two snapshots. If `expected` is given, actual changes are
    cross-checked against it -- anything not declared is 'unexpected' and
    anything declared-but-not-observed is 'missing'. If `expected` is None,
    everything found is reported as unexpected (useful for a pure discovery
    pass with no mutation intended at all)."""
    expected = expected or ChangeSet()

    expected_matched = []
    unexpected_params = []

    all_block_paths = set(before.blocks) | set(after.blocks)
    for block_path in all_block_paths:
        before_params = before.blocks.get(block_path, {}).get("parameters", {})
        after_params = after.blocks.get(block_path, {}).get("parameters", {})
        all_param_names = set(before_params) | set(after_params)
        for pname in all_param_names:
            bval, aval = before_params.get(pname), after_params.get(pname)
            if bval != aval:
                key = (block_path, pname)
                change = {"block": block_path, "parameter": pname, "before": bval, "after": aval}
                if key in expected.parameter_changes and expected.parameter_changes[key] == aval:
                    expected_matched.append(change)
                else:
                    unexpected_params.append(change)

    missing = [
        {"block": b, "parameter": p, "expected_value": v}
        for (b, p), v in expected.parameter_changes.items()
        if after.blocks.get(b, {}).get("parameters", {}).get(p) != v
    ]

    before_conns = {_connection_key(c) for c in before.connections}
    after_conns = {_connection_key(c) for c in after.connections}
    added_conns = after_conns - before_conns
    removed_conns = before_conns - after_conns

    expected_added_keys = {
        (c.get("source"), c.get("source_port"), c.get("dest"), c.get("dest_port"))
        for c in expected.lines_added
    }
    expected_removed_keys = {
        (c.get("source"), c.get("source_port"), c.get("dest"), c.get("dest_port"))
        for c in expected.lines_removed
    }

    unexpected_added = [c for c in added_conns if c not in expected_added_keys]
    unexpected_removed = [c for c in removed_conns if c not in expected_removed_keys]
    missing_added = [c for c in expected_added_keys if c not in after_conns]
    missing_removed = [c for c in expected_removed_keys if c in after_conns]

    before_block_names = set(before.blocks)
    after_block_names = set(after.blocks)
    added_blocks = after_block_names - before_block_names
    removed_blocks = before_block_names - after_block_names
    expected_added_blocks = set(expected.blocks_added)
    expected_removed_blocks = set(expected.blocks_removed)
    unexpected_block_add = list(added_blocks - expected_added_blocks)
    unexpected_block_rm = list(removed_blocks - expected_removed_blocks)

    solver_changed = before.solver_info != after.solver_info

    return ComparisonResult(
        expected_and_matched=expected_matched,
        unexpected_parameter_changes=unexpected_params,
        unexpected_line_additions=unexpected_added,
        unexpected_line_removals=unexpected_removed,
        unexpected_block_additions=unexpected_block_add,
        unexpected_block_removals=unexpected_block_rm,
        solver_changed_without_authorization=solver_changed,
        missing_expected_changes=missing + missing_added + missing_removed,
    )
