"""
tests/test_evidence.py

Pure unit tests -- no MATLAB dependency.
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from evidence import EvidencePackage, load_evidence_summary  # noqa: E402


class TestEvidencePackage(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_write_creates_all_section_files(self):
        pkg = EvidencePackage(task_id="TEST-1", evidence_dir=self.tmpdir.name)
        pkg.baseline = {"solver": "FixedStepAuto"}
        pkg.final_status = "PASSED"
        pkg.changes = {"set_param": "done"}
        d = pkg.write()
        for name in ["task", "baseline", "plan", "changes", "final", "diagnostics", "test_results", "hashes", "timestamps", "summary"]:
            self.assertTrue((Path(d) / f"{name}.json").exists(), f"missing {name}.json")

    def test_closure_evidence_refused_if_not_passed(self):
        pkg = EvidencePackage(task_id="TEST-1", evidence_dir=self.tmpdir.name)
        pkg.final_status = "FAILED"
        with self.assertRaises(ValueError):
            pkg.to_closure_evidence()

    def test_closure_evidence_refused_if_nothing_measured(self):
        pkg = EvidencePackage(task_id="TEST-1", evidence_dir=self.tmpdir.name)
        pkg.final_status = "PASSED"
        # no changes, no diagnostics recorded -- should refuse
        with self.assertRaises(ValueError):
            pkg.to_closure_evidence()

    def test_closure_evidence_succeeds_with_real_content(self):
        pkg = EvidencePackage(task_id="TEST-1", evidence_dir=self.tmpdir.name)
        pkg.final_status = "PASSED"
        pkg.changes = {"set_param": {"before": "1", "after": "2"}}
        evidence = pkg.to_closure_evidence()
        self.assertEqual(evidence["task_id"], "TEST-1")
        self.assertIn("set_param", evidence["operations_performed"])

    def test_load_evidence_summary_round_trip(self):
        pkg = EvidencePackage(task_id="TEST-1", evidence_dir=self.tmpdir.name)
        pkg.final_status = "PASSED"
        pkg.changes = {"x": "y"}
        pkg.write()
        summary = load_evidence_summary(self.tmpdir.name, "TEST-1")
        self.assertEqual(summary["final_status"], "PASSED")

    def test_load_evidence_summary_missing_raises(self):
        with self.assertRaises(FileNotFoundError):
            load_evidence_summary(self.tmpdir.name, "NONEXISTENT-TASK")


if __name__ == "__main__":
    unittest.main()
