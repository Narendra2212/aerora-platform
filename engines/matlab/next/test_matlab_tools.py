"""
tests/test_matlab_tools.py

ALL TESTS IN THIS FILE ARE MOCKED. They mock matlab.engine entirely and
verify the Python-side permission/logging/verification logic -- they do
NOT verify real MATLAB behavior. See tests/integration/test_real_matlab.py
for the (optional, MATLAB-required) real-session tests.

Run with: python -m pytest tests/ -v
"""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

sys.modules["matlab"] = MagicMock()
sys.modules["matlab.engine"] = MagicMock()
sys.modules["matlab"].engine = sys.modules["matlab.engine"]

from exceptions import (  # noqa: E402
    MatlabCompileError, MatlabPathError, MatlabSessionError,
    MatlabToolError, MatlabVerificationError, PermissionDeniedError,
)
import matlab_tools  # noqa: E402
from matlab_tools import MatlabSession  # noqa: E402

# Robustness fix: set these on matlab_tools' OWN held reference to the
# `matlab` name, not just on sys.modules, since other test files in the
# same pytest run also mutate sys.modules["matlab"] -- if a later import
# elsewhere replaced the sys.modules entry with a *different* MagicMock
# object, matlab_tools.py's already-bound `matlab` name would NOT follow
# that replacement (Python binds the name to the object at import time;
# only in-place attribute mutation on that same object is visible everywhere).
# Patching matlab_tools.matlab directly guarantees the exception classes
# used in `except matlab.engine.TimeoutError` inside matlab_tools.py are
# EXACTLY the ones this test file's assertions construct.
matlab_tools.matlab.engine.EngineError = type("EngineError", (Exception,), {})
matlab_tools.matlab.engine.TimeoutError = type("TimeoutError", (Exception,), {})


def make_session(tmp_path):
    model_path = tmp_path / "fake_model.slx"
    model_path.write_bytes(b"not a real slx, just needs to exist")
    session = MatlabSession(
        model_path=str(model_path), backup_dir=str(tmp_path / "backups"),
        log_path=str(tmp_path / "log.jsonl"),
    )
    session._eng = MagicMock()
    return session


class TestPermissionGating(unittest.TestCase):
    """MOCKED."""

    def setUp(self):
        import tempfile
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmpdir.name)
        self.session = make_session(self.tmp_path)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_default_mode_is_read_only(self):
        self.assertEqual(self.session.mode, "READ_ONLY")

    def test_set_param_refused_in_read_only_mode(self):
        with self.assertRaises(PermissionDeniedError):
            self.session.set_param("model/Block", "Gain", "5")

    def test_set_param_refused_without_backup(self):
        self.session.set_mode("IMPLEMENT")
        with self.assertRaises(PermissionDeniedError) as ctx:
            self.session.set_param("model/Block", "Gain", "5")
        self.assertEqual(ctx.exception.reason, "no_backup")

    def test_critical_subsystem_requires_critical_ack(self):
        self.session.set_mode("IMPLEMENT")
        self.session._backed_up_this_session = True
        with self.assertRaises(PermissionDeniedError) as ctx:
            self.session.set_param("model/Arming/Safety Subsystem/Gain1", "Value", "5")
        self.assertEqual(ctx.exception.reason, "critical_ack_required")
        self.assertEqual(ctx.exception.risk_level, "CRITICAL")

    def test_critical_subsystem_succeeds_with_ack(self):
        self.session.set_mode("IMPLEMENT")
        self.session._backed_up_this_session = True
        self.session.set_critical_ack(True)
        self.session._eng.get_param.side_effect = ["1000", "2000"]
        result = self.session.set_param("model/Arming Subsystem/Gain1", "Value", "2000")
        self.assertTrue(result["verified"])

    def test_non_critical_mutation_does_not_require_ack(self):
        self.session.set_mode("IMPLEMENT")
        self.session._backed_up_this_session = True
        self.session._eng.get_param.side_effect = ["1000", "2000"]
        result = self.session.set_param("model/OrdinaryBlock", "Gain", "2000")
        self.assertTrue(result["verified"])

    def test_read_only_tools_work_without_implement_mode(self):
        self.session._eng.find_system.return_value = ["fake_model/Block1"]
        result = self.session.find_system(self.session.model_name, BlockType="Gain")
        self.assertTrue(result["success"])
        self.assertEqual(result["blocks"], ["fake_model/Block1"])
        self.assertEqual(self.session.mode, "READ_ONLY")


class TestVerifiedMutation(unittest.TestCase):
    """MOCKED. Exercises the Phase 13/15/16 expected-vs-actual verification
    logic: a mutation that "succeeds" (no exception from MATLAB) but whose
    read-back doesn't match must raise MatlabVerificationError, not report
    success."""

    def setUp(self):
        import tempfile
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmpdir.name)
        self.session = make_session(self.tmp_path)
        self.session.set_mode("IMPLEMENT")
        self.session._backed_up_this_session = True

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_set_param_raises_when_readback_does_not_match(self):
        # MATLAB "succeeds" (no exception) but the value didn't actually change
        self.session._eng.get_param.side_effect = ["1000", "1000"]  # before, after (unchanged!)
        with self.assertRaises(MatlabVerificationError):
            self.session.set_param("model/Block", "Gain", "2000")

    def test_set_param_succeeds_when_readback_matches(self):
        self.session._eng.get_param.side_effect = ["1000", "2000"]
        result = self.session.set_param("model/Block", "Gain", "2000")
        self.assertTrue(result["verified"])
        self.assertEqual(result["before"], "1000")
        self.assertEqual(result["after"], "2000")

    def test_add_line_raises_when_connection_not_observed(self):
        self.session._eng.eval.side_effect = ["[]"]  # after_lines: empty -> exact connection not found -> unverified
        with self.assertRaises(MatlabVerificationError):
            self.session.add_line("model", "A/1", "B/1")

    def test_add_line_does_not_verify_on_line_count_increase_alone(self):
        """Phase 13 regression test: a line count increase with a DIFFERENT
        connection than requested must NOT be accepted as verification."""
        # after_lines has one connection, but it's not the one we asked for
        self.session._eng.eval.return_value = json.dumps([
            {"source": "X", "source_port": "X/9", "dest": "Y", "dest_port": "Y/9"}
        ])
        with self.assertRaises(MatlabVerificationError):
            self.session.add_line("model", "A/1", "B/1")

    def test_add_line_verifies_on_exact_match(self):
        self.session._eng.eval.return_value = json.dumps([
            {"source": "A", "source_port": "A/1", "dest": "B", "dest_port": "B/1"}
        ])
        result = self.session.add_line("model", "A/1", "B/1")
        self.assertTrue(result["verified"])

    def test_delete_block_refuses_without_confirm_when_lines_exist(self):
        self.session._eng.eval.return_value = json.dumps([{"Type": "outport"}])
        with self.assertRaises(MatlabToolError) as ctx:
            self.session.delete_block("model/SomeBlock")
        self.assertIn("confirm_break_lines", str(ctx.exception))


class TestSessionLifecycle(unittest.TestCase):
    """MOCKED. Verifies Phase 2's path validation and load confirmation."""

    def test_start_refuses_nonexistent_path(self):
        session = MatlabSession(model_path="/nonexistent/path/model.slx")
        with self.assertRaises(MatlabPathError):
            session.start()

    def test_start_refuses_wrong_extension(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            bad_path = Path(td) / "model.txt"
            bad_path.write_text("not a model")
            session = MatlabSession(model_path=str(bad_path))
            with self.assertRaises(MatlabPathError):
                session.start()

    def test_tools_refuse_before_start(self):
        session = MatlabSession(model_path="/nonexistent/model.slx")
        # bypass start()'s path validation to isolate the "engine not running" check
        with self.assertRaises(MatlabSessionError):
            session.get_param("model/Block", "Gain")


class TestRealSchemaSampleTimes(unittest.TestCase):
    """MOCKED. Tests against the REAL confirmed R2026a Update 5 schema for
    Simulink.SampleTime (Value/Description/ColorRGBValue/Annotation/
    OwnerBlock/ComponentSampleTimes) -- ground truth reported directly from
    a real session, replacing the earlier guessed-field-variant approach.
    The mocked eval() return values below mirror the exact example data
    given (Fixed-in-Minor-Step [0,1] and Constant [Inf,0] entries)."""

    def setUp(self):
        import tempfile
        self.tmpdir = tempfile.TemporaryDirectory()
        self.session = make_session(Path(self.tmpdir.name))

    def tearDown(self):
        self.tmpdir.cleanup()

    def _mock_two_entry_response(self):
        json_response = json.dumps([
            {"value": [0, 1], "description": "Fixed in Minor Step", "annotation": "FiM",
             "owner_block": None, "color_rgb": None, "n_component_sample_times": 0},
            {"value": [float("inf"), 0], "description": "Constant", "annotation": "Inf",
             "owner_block": None, "color_rgb": None, "n_component_sample_times": 0},
        ])

        def eval_side_effect(cmd, nargout=0):
            if "getSampleTimes" in cmd:
                return None
            if cmd == "json_out_":
                return json_response
            return None  # the multi-line normalization script itself (nargout=0)

        return eval_side_effect

    def test_model_level_two_categories_normalized_correctly(self):
        self.session._eng.eval.side_effect = self._mock_two_entry_response()
        result = self.session.get_compiled_sample_times()
        self.assertEqual(len(result["sample_times"]), 2)
        fim = result["sample_times"][0]
        self.assertEqual(fim["period"], 0)
        self.assertEqual(fim["offset"], 1)
        self.assertEqual(fim["description"], "Fixed in Minor Step")
        self.assertEqual(fim["annotation"], "FiM")
        const = result["sample_times"][1]
        self.assertEqual(const["period"], float("inf"))
        self.assertEqual(const["offset"], 0)
        self.assertEqual(const["description"], "Constant")

    def test_empty_owner_block_becomes_none_not_invented(self):
        self.session._eng.eval.side_effect = self._mock_two_entry_response()
        result = self.session.get_compiled_sample_times()
        for entry in result["sample_times"]:
            self.assertIsNone(entry["owner_block"], "Empty OwnerBlock must normalize to None, never an invented value.")

    def test_never_references_nonexistent_source_block_or_block_path_fields(self):
        """Regression guard: the old guessed schema referenced SourceBlock/
        BlockPath, which the real R2026a object does not have. Confirm the
        MATLAB script this method builds never references those names."""
        captured_cmds = []
        self.session._eng.eval.side_effect = lambda cmd, nargout=0: (captured_cmds.append(cmd), None)[1]
        try:
            self.session.get_compiled_sample_times()
        except Exception:
            pass  # the mock doesn't return real json; only care about what was SENT to eval
        joined = " ".join(captured_cmds)
        self.assertNotIn("SourceBlock", joined)
        self.assertNotIn("BlockPath", joined)
        self.assertNotIn(".SampleTime;", joined)  # bare .SampleTime property access (doesn't exist)

    def test_get_block_sample_times_uses_block_getSampleTimes(self):
        captured_cmds = []

        def eval_side_effect(cmd, nargout=0):
            captured_cmds.append(cmd)
            if "Simulink.Block.getSampleTimes" in cmd:
                return None
            if cmd == "json_out_":
                return json.dumps([{"value": [float("inf"), 0], "description": "Constant", "annotation": "Inf",
                                     "owner_block": None, "color_rgb": None, "n_component_sample_times": 0}])
            return None

        self.session._eng.eval.side_effect = eval_side_effect
        result = self.session.get_block_sample_times("model/Gain")
        self.assertEqual(result["block"], "model/Gain")
        self.assertEqual(result["sample_times"][0]["period"], float("inf"))
        self.assertTrue(any("Simulink.Block.getSampleTimes" in c for c in captured_cmds))

    def test_get_block_compiled_sample_time_matches_ground_truth_example(self):
        """Ground truth: get_param(block,'CompiledSampleTime') == [Inf, 0]."""
        import matlab as matlab_pkg
        self.session._eng.get_param.return_value = [float("inf"), 0]
        result = self.session.get_block_compiled_sample_time("model/Gain")
        self.assertEqual(result["period"], float("inf"))
        self.assertEqual(result["offset"], 0)

    def test_get_block_declared_sample_time_returns_exact_matlab_string(self):
        """Ground truth: get_param(block,'SampleTime') == '-1' (a STRING, not -1 the number)."""
        self.session._eng.get_param.return_value = "-1"
        result = self.session.get_block_declared_sample_time("model/Gain")
        self.assertEqual(result["declared_sample_time"], "-1")
        self.assertIsInstance(result["declared_sample_time"], str, "Must not coerce the declared value's type.")

    def test_combined_get_compiled_sample_time_composes_both_primitives(self):
        def get_param_side_effect(block, field):
            if field == "SampleTime":
                return "-1"
            if field == "CompiledSampleTime":
                return [float("inf"), 0]
            return None
        self.session._eng.get_param.side_effect = get_param_side_effect
        result = self.session.get_compiled_sample_time("model/Gain")
        self.assertEqual(result["declared_sample_time"], "-1")
        self.assertEqual(result["compiled_sample_time"]["period"], float("inf"))
        self.assertEqual(result["compiled_sample_time"]["offset"], 0)

    def test_raises_clearly_when_getSampleTimes_itself_fails(self):
        self.session._eng.eval.side_effect = Exception("model has an unresolved link")
        with self.assertRaises(MatlabCompileError) as ctx:
            self.session.get_compiled_sample_times()
        self.assertIn("getSampleTimes itself failed", str(ctx.exception))


class TestSolverInfoStringSafety(unittest.TestCase):
    """MOCKED. Regression test for the exact bug Phase 8 warns about:
    a string value like 'auto' must be preserved as a literal string, never
    reformatted/coerced into something that turns it into ASCII codes."""

    def setUp(self):
        import tempfile
        self.tmpdir = tempfile.TemporaryDirectory()
        self.session = make_session(Path(self.tmpdir.name))

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_fixed_step_auto_stays_literal_string(self):
        def get_param_side_effect(model, field):
            if field == "FixedStep":
                return "auto"
            return None
        self.session._eng.get_param.side_effect = get_param_side_effect
        result = self.session.get_solver_info()
        self.assertEqual(result["FixedStep"], "auto")
        self.assertNotEqual(result["FixedStep"], [97, 117, 116, 111])  # the exact regression this guards against


class TestRunSimulationRealTimeout(unittest.TestCase):
    """MOCKED. Verifies run_simulation actually uses async execution
    (background=True) with a real, cancellable timeout, per Phase 15 --
    not just measuring elapsed wall-clock time after a blocking call that
    cannot be interrupted."""

    def setUp(self):
        import tempfile
        self.tmpdir = tempfile.TemporaryDirectory()
        self.session = make_session(Path(self.tmpdir.name))

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_normal_completion_returns_success(self):
        future = MagicMock()
        future.result.return_value = None
        self.session._eng.eval.side_effect = [future, None]  # sim call (returns future), ErrorMessage read
        result = self.session.run_simulation(stop_time=1.0, timeout_s=10)
        self.assertTrue(result["success"])
        self.assertFalse(result["timed_out"])
        # confirm background=True was actually requested on the sim call
        first_call_kwargs = self.session._eng.eval.call_args_list[0].kwargs
        self.assertTrue(first_call_kwargs.get("background"))

    def test_timeout_calls_cancel_and_reports_timed_out(self):
        import matlab_tools
        me = matlab_tools.matlab.engine
        future = MagicMock()
        future.result.side_effect = me.TimeoutError("timed out")
        future.cancel.return_value = True
        self.session._eng.eval.return_value = future
        result = self.session.run_simulation(stop_time=999999, timeout_s=1)
        self.assertTrue(result["timed_out"])
        self.assertTrue(result["cancel_acknowledged"])
        future.cancel.assert_called_once()

    def test_timeout_with_failed_cancel_is_reported_honestly(self):
        import matlab_tools
        me = matlab_tools.matlab.engine
        future = MagicMock()
        future.result.side_effect = me.TimeoutError("timed out")
        future.cancel.return_value = False  # MATLAB could not actually cancel it
        self.session._eng.eval.return_value = future
        result = self.session.run_simulation(stop_time=999999, timeout_s=1)
        self.assertTrue(result["timed_out"])
        self.assertFalse(result["cancel_acknowledged"], "Must not claim cancellation succeeded when future.cancel() returned False.")


class TestRunSilTest(unittest.TestCase):
    """MOCKED. Verifies the real SIL implementation (SimulationMode
    mechanism) blocks correctly when prerequisites are absent, and always
    restores the original SimulationMode, success or failure."""

    def setUp(self):
        import tempfile
        self.tmpdir = tempfile.TemporaryDirectory()
        self.session = make_session(Path(self.tmpdir.name))

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_blocked_when_not_ert_target(self):
        self.session._eng.get_param.return_value = "grt.tlc"  # not an ERT target
        result = self.session.run_sil_test()
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("Embedded Coder", result["reason"])

    def test_blocked_when_sil_mode_unsupported(self):
        def get_param_side_effect(model, field):
            if field == "SystemTargetFile":
                return "ert.tlc"
            if field == "SimulationMode":
                return "normal"
            return None
        self.session._eng.get_param.side_effect = get_param_side_effect
        self.session._eng.set_param.side_effect = Exception("SIL toolbox not licensed")
        result = self.session.run_sil_test()
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("SIL toolbox", result["reason"])

    def test_simulation_mode_always_restored_after_success(self):
        def get_param_side_effect(model, field):
            if field == "SystemTargetFile":
                return "ert.tlc"
            if field == "SimulationMode":
                return "normal"
            return None
        self.session._eng.get_param.side_effect = get_param_side_effect
        self.session._eng.eval.side_effect = [None, None]  # sim call, ErrorMessage read (None = no error)
        self.session.run_sil_test()
        set_param_calls = self.session._eng.set_param.call_args_list
        # last set_param call must restore 'normal', not leave SIL mode active
        self.assertEqual(set_param_calls[-1].args[1:3], ("SimulationMode", "normal"))

    def test_simulation_mode_restored_even_if_sim_raises(self):
        def get_param_side_effect(model, field):
            if field == "SystemTargetFile":
                return "ert.tlc"
            if field == "SimulationMode":
                return "normal"
            return None
        self.session._eng.get_param.side_effect = get_param_side_effect
        self.session._eng.eval.side_effect = Exception("simulation crashed")
        result = self.session.run_sil_test()
        self.assertEqual(result["status"], "FAILED")
        set_param_calls = self.session._eng.set_param.call_args_list
        self.assertEqual(set_param_calls[-1].args[1:3], ("SimulationMode", "normal"))


class TestBackupIntegrityVerification(unittest.TestCase):
    """MOCKED (matlab.engine get_param for Dirty check), but exercises REAL
    file-system zip-integrity logic. Updated for the Finding-1 fix: backup_model
    no longer calls save_system at all -- it checks Dirty='off' then does a
    plain shutil.copy2 of the already-on-disk model file."""

    def setUp(self):
        import tempfile
        self.tmpdir = tempfile.TemporaryDirectory()
        self.session = make_session(Path(self.tmpdir.name))
        self.session._eng.get_param.return_value = "off"  # Dirty='off' by default for these tests
        # Default: the post-backup "is the live model still loaded" check
        # should pass by default in tests that aren't specifically testing
        # that check's failure path.
        self.session._eng.eval.return_value = [self.session.model_name]

    def tearDown(self):
        self.tmpdir.cleanup()

    def _write_model_file(self, write_valid_slx=True, write_empty=False, write_garbage=False):
        """backup_model now copies self.model_path directly (no more mocked
        save_system side effect) -- so the fixture must write real content
        to that path instead."""
        import zipfile
        if write_empty:
            self.session.model_path.write_bytes(b"")
        elif write_garbage:
            self.session.model_path.write_bytes(b"not a zip file at all")
        elif write_valid_slx:
            with zipfile.ZipFile(self.session.model_path, "w") as zf:
                zf.writestr("simulink/systems/system_root.xml", "<xml/>")

    def test_valid_backup_passes_integrity_check(self):
        self._write_model_file(write_valid_slx=True)
        result = self.session.backup_model()
        self.assertTrue(result["verified"])
        self.assertTrue(result["sha256"])

    def test_empty_backup_file_rejected(self):
        self._write_model_file(write_empty=True)
        with self.assertRaises(MatlabVerificationError):
            self.session.backup_model()

    def test_garbage_non_zip_backup_rejected(self):
        self._write_model_file(write_garbage=True)
        with self.assertRaises(MatlabVerificationError) as ctx:
            self.session.backup_model()
        self.assertIn("not a valid zip", str(ctx.exception))

    def test_valid_zip_without_simulink_structure_rejected(self):
        import zipfile
        with zipfile.ZipFile(self.session.model_path, "w") as zf:
            zf.writestr("not_simulink_at_all.txt", "hello")
        with self.assertRaises(MatlabVerificationError) as ctx:
            self.session.backup_model()
        self.assertIn("simulink/", str(ctx.exception))

    def test_dirty_model_refuses_backup(self):
        """Finding 1's core new behavior: never silently save or ignore
        unsaved in-memory changes."""
        self.session._eng.get_param.return_value = "on"
        self._write_model_file(write_valid_slx=True)
        with self.assertRaises(MatlabToolError) as ctx:
            self.session.backup_model()
        self.assertIn("unsaved in-memory changes", str(ctx.exception))

    def test_save_system_never_called_by_backup(self):
        """Regression guard for Finding 1: save_system(model, newpath) must
        never be the backup mechanism, since it was confirmed to rename/
        reload the live model under the new path in real R2026a."""
        self._write_model_file(write_valid_slx=True)
        self.session.backup_model()
        self.session._eng.save_system.assert_not_called()

    def test_live_model_still_loaded_check_enforced(self):
        """If the post-backup find_system check can't confirm the original
        model is still loaded, backup_model must raise, not continue."""
        self._write_model_file(write_valid_slx=True)

        def eval_side_effect(cmd, nargout=0):
            if "find_system" in cmd:
                return ["some_other_model"]  # NOT self.session.model_name
            return None
        self.session._eng.eval.side_effect = eval_side_effect
        with self.assertRaises(MatlabVerificationError) as ctx:
            self.session.backup_model()
        self.assertIn("no longer loaded", str(ctx.exception))


class TestMasterModelProtection(unittest.TestCase):
    """MOCKED. Verifies Phase 34: a model whose name matches the known
    Aerora master-model pattern cannot enter IMPLEMENT mode without an
    explicit constructor-level override."""

    def test_master_model_name_refuses_implement_mode(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            model_path = Path(td) / "motor_test_1_.slx"
            model_path.write_bytes(b"fake")
            session = MatlabSession(model_path=str(model_path), backup_dir=str(Path(td) / "b"), log_path=str(Path(td) / "l.jsonl"))
            with self.assertRaises(PermissionDeniedError):
                session.set_mode("IMPLEMENT")

    def test_master_model_read_only_still_allowed(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            model_path = Path(td) / "motor_test_1_.slx"
            model_path.write_bytes(b"fake")
            session = MatlabSession(model_path=str(model_path), backup_dir=str(Path(td) / "b"), log_path=str(Path(td) / "l.jsonl"))
            session.set_mode("READ_ONLY")  # must not raise
            self.assertEqual(session.mode, "READ_ONLY")

    def test_master_model_implement_allowed_with_explicit_override(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            model_path = Path(td) / "motor_test_1_.slx"
            model_path.write_bytes(b"fake")
            session = MatlabSession(
                model_path=str(model_path), backup_dir=str(Path(td) / "b"), log_path=str(Path(td) / "l.jsonl"),
                allow_master_model_mutation=True,
            )
            session.set_mode("IMPLEMENT")  # must not raise
            self.assertEqual(session.mode, "IMPLEMENT")

    def test_non_master_model_unaffected(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            model_path = Path(td) / "some_other_model.slx"
            model_path.write_bytes(b"fake")
            session = MatlabSession(model_path=str(model_path), backup_dir=str(Path(td) / "b"), log_path=str(Path(td) / "l.jsonl"))
            session.set_mode("IMPLEMENT")  # must not raise -- not the protected name
            self.assertEqual(session.mode, "IMPLEMENT")


class TestFindSystemModelGuessGuard(unittest.TestCase):
    """MOCKED. Direct tests for the actual observed bug: Claude guessing
    arbitrary model names instead of using the loaded one. Confirms trivial
    aliases normalize correctly AND that a genuinely wrong guess is BLOCKED
    WITHOUT ever calling the real MATLAB find_system (cheap, instant failure
    instead of a real engine round-trip for an obviously-wrong path)."""

    def setUp(self):
        import tempfile
        self.tmpdir = tempfile.TemporaryDirectory()
        self.session = make_session(Path(self.tmpdir.name))  # model_name == "fake_model"

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_correct_model_name_passes_through(self):
        self.session._eng.find_system.return_value = ["fake_model/Block1"]
        result = self.session.find_system("fake_model")
        self.assertTrue(result["success"])
        self.assertEqual(result["model"], "fake_model")
        self.assertEqual(result["blocks"], ["fake_model/Block1"])

    def test_subsystem_path_under_correct_model_passes_through(self):
        self.session._eng.find_system.return_value = ["fake_model/Sub/Block1"]
        result = self.session.find_system("fake_model/Sub")
        self.assertTrue(result["success"])

    def test_trivial_aliases_all_normalize_to_model_name(self):
        for alias in [".", "", "/", "*", "current", "current_model", "root", "model"]:
            with self.subTest(alias=alias):
                self.session._eng.find_system.reset_mock()
                self.session._eng.find_system.return_value = []
                result = self.session.find_system(alias)
                self.assertTrue(result["success"], f"alias '{alias}' should normalize, not be blocked")
                self.assertEqual(result["search_path"], "fake_model")

    def test_guessed_wrong_model_name_blocked_without_calling_matlab(self):
        wrong_guesses = ["throwaway_model", "flight_controller", "AeroraFC", "untitled1", "motor_test_1_"]
        for guess in wrong_guesses:
            with self.subTest(guess=guess):
                self.session._eng.find_system.reset_mock()
                result = self.session.find_system(guess)
                self.assertFalse(result.get("success", True))
                self.assertEqual(result["status"], "BLOCKED")
                self.assertEqual(result["loaded_model"], "fake_model")
                self.session._eng.find_system.assert_not_called()  # never even reached MATLAB

    def test_find_blocks_by_type_propagates_blocked_instead_of_empty_list(self):
        result = self.session.find_blocks_by_type("some_wrong_model", "Gain")
        self.assertIsInstance(result, dict)
        self.assertEqual(result["status"], "BLOCKED")

    def test_find_blocks_by_name_propagates_blocked_instead_of_empty_list(self):
        result = self.session.find_blocks_by_name("some_wrong_model", "Gain1")
        self.assertIsInstance(result, dict)
        self.assertEqual(result["status"], "BLOCKED")


if __name__ == "__main__":
    unittest.main()
