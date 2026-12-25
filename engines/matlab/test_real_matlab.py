"""
tests/integration/test_real_matlab.py

REAL MATLAB integration tests (Phase 35). These are the only tests in this
project that touch an actual MATLAB session -- everything in tests/test_*.py
at the top level is mocked.

SKIPPED BY DEFAULT. Only run when the environment variable MATLAB_AVAILABLE
is set to "true":

    MATLAB_AVAILABLE=true python -m pytest tests/integration/ -v

These tests were written but NOT executed in the environment that produced
this project -- there is no MATLAB installation available there. Running
this file for the first time against your real MATLAB R2026a installation
IS the actual validation this project has been missing; do that before
trusting anything in matlab_tools.py beyond what the mocked tests already
confirm about the Python-side logic.

NEVER use the master flight-controller model for these tests. Point
THROWAWAY_MODEL_PATH at a disposable model created solely for this purpose.
"""

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

MATLAB_AVAILABLE = os.environ.get("MATLAB_AVAILABLE", "").lower() == "true"
THROWAWAY_MODEL_PATH = os.environ.get("THROWAWAY_MODEL_PATH", "")

# Phase 34: master model protection. Refuse to run destructive-adjacent
# tests against anything that looks like the known Aerora master model,
# even if THROWAWAY_MODEL_PATH was set to it by mistake -- an environment
# variable typo should not be the only thing standing between this suite
# and the real flight-controller file.
_MASTER_MODEL_NAME_FRAGMENTS = ("motor_test_1_", "motor_test_1")


def _looks_like_master_model(path: str) -> bool:
    name = Path(path).stem.lower() if path else ""
    return any(frag in name for frag in _MASTER_MODEL_NAME_FRAGMENTS)


if THROWAWAY_MODEL_PATH and _looks_like_master_model(THROWAWAY_MODEL_PATH):
    raise RuntimeError(
        f"REFUSING TO RUN: THROWAWAY_MODEL_PATH ('{THROWAWAY_MODEL_PATH}') matches the "
        f"known Aerora master model's naming pattern. This test suite performs controlled "
        f"mutation (test_06). Point THROWAWAY_MODEL_PATH at a genuinely disposable model, "
        f"never at anything resembling 'motor_test_1_'. This check exists specifically so "
        f"a copy-paste or environment-variable mistake cannot put the master model at risk."
    )


@unittest.skipUnless(MATLAB_AVAILABLE, "MATLAB_AVAILABLE not set to 'true' -- skipping real MATLAB tests")
class TestRealMatlabSession(unittest.TestCase):
    """Requires a real MATLAB install and a throwaway .slx model whose
    destruction/corruption would not matter. Set THROWAWAY_MODEL_PATH."""

    @classmethod
    def setUpClass(cls):
        if not THROWAWAY_MODEL_PATH:
            raise unittest.SkipTest(
                "MATLAB_AVAILABLE=true but THROWAWAY_MODEL_PATH is not set -- "
                "refusing to guess a model path for destructive-adjacent tests."
            )
        cls.tmpdir = tempfile.mkdtemp()
        cls.test_model_path = str(Path(cls.tmpdir) / "throwaway_test_model.slx")
        shutil.copy(THROWAWAY_MODEL_PATH, cls.test_model_path)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    def setUp(self):
        from matlab_tools import MatlabSession
        self.session = MatlabSession(model_path=self.test_model_path, backup_dir=str(Path(self.tmpdir) / "backups"))
        result = self.session.start()
        self.assertTrue(result["success"])
        self.assertTrue(result["model_loaded"])

    def tearDown(self):
        self.session.stop()

    def test_01_read_only_discovery(self):
        """Step 4 of Phase 35: perform read-only discovery."""
        blocks = self.session.find_system(self.session.model_name)
        self.assertIsInstance(blocks, list)
        self.assertGreater(len(blocks), 0, "Expected at least one block in the throwaway model")

    def test_02_compile_and_solver_info(self):
        """Step 4-7: compile, inspect solver."""
        solver = self.session.get_solver_info()
        self.assertIn("SolverName", solver)
        print(f"REAL SOLVER INFO: {solver}")

    def test_03_compiled_sample_times(self):
        """Step 5: inspect sample times -- the actual validation this
        project has been missing. If this fails, the failure message
        contains real MATLAB introspection data -- use it to fix
        get_compiled_sample_times()'s field_variants list."""
        result = self.session.get_compiled_sample_times()
        self.assertIn("sample_times", result)
        print(f"REAL SAMPLE TIMES: {result}")

    def test_04_diagnostics(self):
        """Step 7: inspect diagnostics."""
        diag = self.session.get_model_diagnostics()
        self.assertIn("counts", diag)
        print(f"REAL DIAGNOSTICS: {diag}")

    def test_05_safe_parameter_read(self):
        """Step 8: one safe parameter read."""
        blocks = self.session.find_system(self.session.model_name)
        if blocks:
            info = self.session.get_block_info(blocks[0])
            self.assertIn("block_type", info)

    def test_06_controlled_test_mutation_and_restore(self):
        """Step 9-11: ONE controlled mutation on the THROWAWAY model, verify,
        then restore from backup. Never runs against anything but the
        throwaway copy set up in setUpClass."""
        self.session.set_mode("IMPLEMENT")
        backup = self.session.backup_model()
        self.assertTrue(backup["verified"])

        blocks = self.session.find_system(self.session.model_name, BlockType="Gain")
        if not blocks:
            self.skipTest("Throwaway model has no Gain block to test mutation against -- add one for full coverage.")
        target = blocks[0]
        original_gain = self.session.get_param(target, "Gain")
        try:
            result = self.session.set_param(target, "Gain", "1.2345")
            self.assertTrue(result["verified"])
        finally:
            # restore regardless of outcome
            self.session.set_param(target, "Gain", str(original_gain))


if __name__ == "__main__":
    unittest.main()
