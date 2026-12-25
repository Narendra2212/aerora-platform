"""
tests/test_task_registry.py

Pure unit tests -- no MATLAB dependency.
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from task_registry import TaskRegistry  # noqa: E402


class TestTaskRegistry(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.registry_path = str(Path(self.tmpdir.name) / "registry.json")
        self.reg = TaskRegistry(self.registry_path)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_upsert_creates_task_with_defaults(self):
        entry = self.reg.upsert("TASK-1", title="Test task")
        self.assertEqual(entry["status"], "OPEN")
        self.assertEqual(entry["mode"], "IMPLEMENT")
        self.assertEqual(entry["retry_count"], 0)

    def test_invalid_mode_rejected(self):
        with self.assertRaises(ValueError):
            self.reg.upsert("TASK-1", mode="NOT_A_REAL_MODE")

    def test_dependency_not_ready_until_dependency_closed(self):
        self.reg.upsert("TASK-1")
        self.reg.upsert("TASK-2", depends_on=["TASK-1"])
        self.assertFalse(self.reg.is_ready("TASK-2"))
        self.reg.set_status("TASK-1", "PASSED")
        self.reg.close_task("TASK-1", {"note": "evidence"})
        self.assertTrue(self.reg.is_ready("TASK-2"))

    def test_close_task_refused_without_passed_status(self):
        self.reg.upsert("TASK-1")
        with self.assertRaises(PermissionError):
            self.reg.close_task("TASK-1", {"note": "evidence"})

    def test_close_task_refused_with_empty_dict_evidence(self):
        self.reg.upsert("TASK-1")
        self.reg.set_status("TASK-1", "PASSED")
        with self.assertRaises(ValueError):
            self.reg.close_task("TASK-1", {})

    def test_close_task_refused_with_empty_string_evidence(self):
        self.reg.upsert("TASK-1")
        self.reg.set_status("TASK-1", "PASSED")
        with self.assertRaises(ValueError):
            self.reg.close_task("TASK-1", "   ")

    def test_close_task_accepts_structured_dict_evidence(self):
        self.reg.upsert("TASK-1")
        self.reg.set_status("TASK-1", "PASSED")
        self.reg.close_task("TASK-1", {"task_id": "TASK-1", "operations_performed": ["set_param"]})
        self.assertEqual(self.reg.get("TASK-1")["status"], "CLOSED")

    def test_close_task_accepts_legacy_string_as_weak_evidence(self):
        self.reg.upsert("TASK-1")
        self.reg.set_status("TASK-1", "PASSED")
        self.reg.close_task("TASK-1", "ran and passed")
        entry = self.reg.get("TASK-1")
        self.assertEqual(entry["status"], "CLOSED")
        last_history = entry["history"][-1]
        self.assertEqual(last_history["note"]["_type"], "WEAK_EVIDENCE")

    def test_failed_status_records_reason_and_increments_retry(self):
        self.reg.upsert("TASK-1")
        self.reg.set_status("TASK-1", "FAILED", note="compile error")
        entry = self.reg.get("TASK-1")
        self.assertEqual(entry["failure_reason"], "compile error")
        self.assertEqual(entry["retry_count"], 1)
        self.reg.set_status("TASK-1", "FAILED", note="still failing")
        self.assertEqual(self.reg.get("TASK-1")["retry_count"], 2)

    def test_persistence_across_instances(self):
        self.reg.upsert("TASK-1", title="Persisted task")
        reg2 = TaskRegistry(self.registry_path)
        self.assertEqual(reg2.get("TASK-1")["title"], "Persisted task")

    def test_next_ready_tasks_respects_dependency_chain(self):
        self.reg.upsert("A")
        self.reg.upsert("B", depends_on=["A"])
        self.reg.upsert("C", depends_on=["B"])
        self.assertEqual(self.reg.next_ready_tasks(), ["A"])
        self.reg.set_status("A", "PASSED")
        self.reg.close_task("A", {"note": "e"})
        self.assertIn("B", self.reg.next_ready_tasks())
        self.assertNotIn("C", self.reg.next_ready_tasks())


if __name__ == "__main__":
    unittest.main()
