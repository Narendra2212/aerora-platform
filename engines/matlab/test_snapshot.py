"""
tests/test_snapshot.py

Pure unit tests for snapshot.py's diff logic -- no MATLAB dependency,
operates entirely on plain dicts.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from snapshot import ChangeSet, Snapshot, compare_snapshots  # noqa: E402


def make_snapshot(blocks=None, connections=None, solver=None):
    return Snapshot(
        model_name="test_model", solver_info=solver or {"SolverName": "FixedStepAuto"},
        blocks=blocks or {}, connections=connections or [], taken_at="2026-01-01T00:00:00Z",
    )


class TestParameterDiff(unittest.TestCase):
    def test_no_changes_is_clean(self):
        blocks = {"model/Block1": {"block_type": "Gain", "parameters": {"Gain": "1"}}}
        before = make_snapshot(blocks=blocks)
        after = make_snapshot(blocks=blocks)
        result = compare_snapshots(before, after)
        self.assertTrue(result.is_clean)

    def test_unexpected_change_detected_with_no_changeset(self):
        before = make_snapshot(blocks={"model/B": {"block_type": "Gain", "parameters": {"Gain": "1"}}})
        after = make_snapshot(blocks={"model/B": {"block_type": "Gain", "parameters": {"Gain": "2"}}})
        result = compare_snapshots(before, after)
        self.assertFalse(result.is_clean)
        self.assertEqual(len(result.unexpected_parameter_changes), 1)

    def test_expected_change_matches_cleanly(self):
        before = make_snapshot(blocks={"model/B": {"block_type": "Gain", "parameters": {"Gain": "1"}}})
        after = make_snapshot(blocks={"model/B": {"block_type": "Gain", "parameters": {"Gain": "2"}}})
        expected = ChangeSet(parameter_changes={("model/B", "Gain"): "2"})
        result = compare_snapshots(before, after, expected)
        self.assertTrue(result.is_clean)
        self.assertEqual(len(result.expected_and_matched), 1)

    def test_missing_expected_change_is_flagged(self):
        # expected a change that never actually happened
        before = make_snapshot(blocks={"model/B": {"block_type": "Gain", "parameters": {"Gain": "1"}}})
        after = make_snapshot(blocks={"model/B": {"block_type": "Gain", "parameters": {"Gain": "1"}}})
        expected = ChangeSet(parameter_changes={("model/B", "Gain"): "2"})
        result = compare_snapshots(before, after, expected)
        self.assertFalse(result.is_clean)
        self.assertEqual(len(result.missing_expected_changes), 1)

    def test_unrelated_extra_change_still_flagged_even_with_expected_changes(self):
        before = make_snapshot(blocks={
            "model/A": {"block_type": "Gain", "parameters": {"Gain": "1"}},
            "model/B": {"block_type": "Gain", "parameters": {"Gain": "1"}},
        })
        after = make_snapshot(blocks={
            "model/A": {"block_type": "Gain", "parameters": {"Gain": "2"}},  # expected
            "model/B": {"block_type": "Gain", "parameters": {"Gain": "9"}},  # NOT expected
        })
        expected = ChangeSet(parameter_changes={("model/A", "Gain"): "2"})
        result = compare_snapshots(before, after, expected)
        self.assertFalse(result.is_clean)
        self.assertEqual(len(result.unexpected_parameter_changes), 1)
        self.assertEqual(result.unexpected_parameter_changes[0]["block"], "model/B")


class TestConnectionDiff(unittest.TestCase):
    def test_unexpected_line_addition_detected(self):
        before = make_snapshot(connections=[])
        after = make_snapshot(connections=[{"source": "A", "source_port": 1, "dest": "B", "dest_port": 1}])
        result = compare_snapshots(before, after)
        self.assertFalse(result.is_clean)
        self.assertEqual(len(result.unexpected_line_additions), 1)

    def test_expected_line_addition_is_clean(self):
        before = make_snapshot(connections=[])
        conn = {"source": "A", "source_port": 1, "dest": "B", "dest_port": 1}
        after = make_snapshot(connections=[conn])
        expected = ChangeSet(lines_added=[conn])
        result = compare_snapshots(before, after, expected)
        self.assertTrue(result.is_clean)

    def test_unexpected_line_removal_detected(self):
        conn = {"source": "A", "source_port": 1, "dest": "B", "dest_port": 1}
        before = make_snapshot(connections=[conn])
        after = make_snapshot(connections=[])
        result = compare_snapshots(before, after)
        self.assertFalse(result.is_clean)
        self.assertEqual(len(result.unexpected_line_removals), 1)


class TestSolverChangeDetection(unittest.TestCase):
    def test_unauthorized_solver_change_flagged(self):
        before = make_snapshot(solver={"SolverName": "FixedStepAuto"})
        after = make_snapshot(solver={"SolverName": "VariableStepAuto"})
        result = compare_snapshots(before, after)
        self.assertFalse(result.is_clean)
        self.assertTrue(result.solver_changed_without_authorization)


class TestSnapshotSerialization(unittest.TestCase):
    def test_round_trip_to_dict_and_back(self):
        s = make_snapshot(blocks={"model/B": {"block_type": "Gain", "parameters": {"Gain": "1"}}})
        d = s.to_dict()
        s2 = Snapshot.from_dict(d)
        self.assertEqual(s.model_name, s2.model_name)
        self.assertEqual(s.blocks, s2.blocks)

    def test_save_and_load(self):
        import tempfile
        s = make_snapshot(blocks={"model/B": {"block_type": "Gain", "parameters": {"Gain": "1"}}})
        with tempfile.TemporaryDirectory() as td:
            path = str(Path(td) / "snap.json")
            s.save(path)
            loaded = Snapshot.load(path)
            self.assertEqual(loaded.blocks, s.blocks)


if __name__ == "__main__":
    unittest.main()
