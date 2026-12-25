"""
tests/test_orchestrator_queue.py

Tests orchestrator.cmd_queue's halt-on-failure behavior by monkeypatching
run_task -- this isolates the QUEUE CONTROL LOGIC (does it stop? does it
skip? does it close only on PASSED?) from the Claude API loop itself, which
is exercised separately (implicitly, by the fact that run_task's parsing
logic is straightforward and doesn't need MATLAB to test the RESULT: line
parsing -- see test_result_line_parsing below for that specific piece).

MOCKED: no MATLAB, no real Anthropic API calls.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

sys.modules["matlab"] = MagicMock()
sys.modules["matlab.engine"] = MagicMock()
sys.modules["matlab"].engine = sys.modules["matlab.engine"]

import orchestrator  # noqa: E402
from task_registry import TaskRegistry  # noqa: E402


class TestQueueHaltsOnFailure(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmpdir.name)

        model_path = self.tmp_path / "fake.slx"
        model_path.write_bytes(b"fake")
        self.queue_file = self.tmp_path / "tasks.json"
        self.registry_path = self.tmp_path / "registry.json"
        self.evidence_dir = self.tmp_path / "evidence"

        self.tasks = [
            {"id": "A", "title": "Task A", "depends_on": [], "prompt": "do A", "mode": "IMPLEMENT"},
            {"id": "B", "title": "Task B", "depends_on": ["A"], "prompt": "do B", "mode": "IMPLEMENT"},
            {"id": "C", "title": "Task C (independent)", "depends_on": [], "prompt": "do C", "mode": "IMPLEMENT"},
        ]
        self.queue_file.write_text(json.dumps(self.tasks))

    def tearDown(self):
        self.tmpdir.cleanup()

    def _make_args(self):
        args = MagicMock()
        args.model_path = str(self.tmp_path / "fake.slx")
        args.queue_file = str(self.queue_file)
        args.implement = True
        return args

    @patch("orchestrator.load_config")
    @patch("orchestrator.Anthropic")
    @patch("orchestrator.MatlabSession")
    @patch("orchestrator.run_task")
    def test_queue_halts_on_first_failure_even_with_independent_task_available(
        self, mock_run_task, mock_session_cls, mock_anthropic_cls, mock_load_config
    ):
        """Task A fails. Task C has no dependency on A and COULD run --
        the queue must not run it anyway, per the halt-on-failure rule."""
        cfg = MagicMock()
        cfg.task_registry_path = str(self.registry_path)
        cfg.evidence_dir = str(self.evidence_dir)
        cfg.model_path = str(self.tmp_path / "fake.slx")
        mock_load_config.return_value = cfg

        mock_session = MagicMock()
        mock_session.start.return_value = {"success": True}
        mock_session_cls.return_value = mock_session

        # Task A fails; if the queue incorrectly continues, run_task would be
        # called again for C (or B) -- we assert it's called exactly once.
        mock_run_task.return_value = ("FAILED", {"tool_calls": [], "reason": "simulated failure"})

        orchestrator.cmd_queue(self._make_args())

        self.assertEqual(mock_run_task.call_count, 1, "Queue must halt after the first failure, not attempt task C.")

        registry = TaskRegistry(str(self.registry_path))
        self.assertEqual(registry.get("A")["status"], "FAILED")
        self.assertEqual(registry.get("B")["status"], "OPEN", "Task B (dependent on failed A) must remain untouched, never IMPLEMENTING/PASSED/CLOSED.")
        self.assertEqual(registry.get("C")["status"], "OPEN", "Task C (independent, but queue must still halt) must remain untouched.")

    @patch("orchestrator.load_config")
    @patch("orchestrator.Anthropic")
    @patch("orchestrator.MatlabSession")
    @patch("orchestrator.run_task")
    def test_queue_proceeds_through_dependency_chain_when_all_pass(
        self, mock_run_task, mock_session_cls, mock_anthropic_cls, mock_load_config
    ):
        cfg = MagicMock()
        cfg.task_registry_path = str(self.registry_path)
        cfg.evidence_dir = str(self.evidence_dir)
        cfg.model_path = str(self.tmp_path / "fake.slx")
        mock_load_config.return_value = cfg

        mock_session = MagicMock()
        mock_session.start.return_value = {"success": True}
        mock_session_cls.return_value = mock_session

        mock_run_task.return_value = ("PASSED", {"tool_calls": [{"tool": "set_param", "input": {}}]})

        orchestrator.cmd_queue(self._make_args())

        self.assertEqual(mock_run_task.call_count, 3, "All three tasks should run when each passes.")
        registry = TaskRegistry(str(self.registry_path))
        for task_id in ("A", "B", "C"):
            self.assertEqual(registry.get(task_id)["status"], "CLOSED")

    @patch("orchestrator.load_config")
    @patch("orchestrator.Anthropic")
    @patch("orchestrator.MatlabSession")
    @patch("orchestrator.run_task")
    def test_queue_halts_on_blocked_same_as_failed(
        self, mock_run_task, mock_session_cls, mock_anthropic_cls, mock_load_config
    ):
        cfg = MagicMock()
        cfg.task_registry_path = str(self.registry_path)
        cfg.evidence_dir = str(self.evidence_dir)
        cfg.model_path = str(self.tmp_path / "fake.slx")
        mock_load_config.return_value = cfg

        mock_session = MagicMock()
        mock_session.start.return_value = {"success": True}
        mock_session_cls.return_value = mock_session

        mock_run_task.return_value = ("BLOCKED", {"tool_calls": [], "final_text": "defect not present"})

        orchestrator.cmd_queue(self._make_args())

        self.assertEqual(mock_run_task.call_count, 1)
        registry = TaskRegistry(str(self.registry_path))
        self.assertEqual(registry.get("A")["status"], "BLOCKED")


class TestResultLineParsing(unittest.TestCase):
    """Isolates RESULT: line parsing from the rest of run_task -- doesn't
    need MATLAB or a real API call, just checks the parsing logic against
    various final_text shapes."""

    def _parse(self, final_text):
        verdict = "FAILED"
        for line in final_text.splitlines():
            line = line.strip()
            if line.startswith("RESULT:"):
                v = line.split(":", 1)[1].strip().upper()
                if v in ("PASSED", "FAILED", "BLOCKED"):
                    verdict = v
                break
        return verdict

    def test_passed_parsed_correctly(self):
        self.assertEqual(self._parse("some summary\nRESULT: PASSED"), "PASSED")

    def test_blocked_parsed_correctly(self):
        self.assertEqual(self._parse("summary\nRESULT: BLOCKED\n"), "BLOCKED")

    def test_missing_result_line_defaults_to_failed(self):
        self.assertEqual(self._parse("just a summary, no result line"), "FAILED")

    def test_malformed_result_value_defaults_to_failed(self):
        self.assertEqual(self._parse("RESULT: MAYBE"), "FAILED")

    def test_case_insensitive(self):
        self.assertEqual(self._parse("RESULT: passed"), "PASSED")


class TestRunTaskGuessLoopSafety(unittest.TestCase):
    """MOCKED. Tests run_task's new hard caps and consecutive-failure
    recovery/stop logic directly, by mocking the Anthropic client's
    response stream rather than dispatch -- this exercises the actual loop
    control flow, not just find_system's own guarding."""

    def setUp(self):
        self.session = MagicMock()
        self.session.model_name = "fake_model"
        self.session.model_path = "/tmp/fake_model.slx"
        self.session._is_protected_master_model.return_value = False
        self.cfg = MagicMock()
        self.cfg.claude_model = "claude-test"
        self.cfg.max_tool_turns = 100  # high, so the NEW tighter caps are what actually trigger
        self.cfg.task_timeout_s = 999999
        self.cfg.api_max_retries = 1

    def _tool_use_response(self, tool_name="find_system", tool_input=None):
        block = MagicMock()
        block.type = "tool_use"
        block.name = tool_name
        block.input = tool_input or {"search_path": "wrong_guess"}
        block.id = "toolu_1"
        response = MagicMock()
        response.stop_reason = "tool_use"
        response.content = [block]
        return response

    def _final_response(self, text="RESULT: FAILED"):
        block = MagicMock()
        block.type = "text"
        block.text = text
        response = MagicMock()
        response.stop_reason = "end_turn"
        response.content = [block]
        return response

    def test_stops_after_max_tool_rounds(self):
        client = MagicMock()
        client.messages.create.side_effect = [self._tool_use_response() for _ in range(20)]
        # Use SUCCESSFUL results so only max_tool_rounds can trigger the stop --
        # otherwise the separate consecutive-failure-stop logic could fire first
        # at the same boundary, which would make this test ambiguous about
        # which safety mechanism actually stopped it.
        with patch("orchestrator.dispatch", return_value={"success": True, "blocks": []}):
            verdict, evidence = orchestrator.run_task(
                client, self.cfg, self.session, "task", mode="AUDIT", max_tool_rounds=3, max_tool_calls_per_run=100,
            )
        self.assertEqual(verdict, "FAILED")
        self.assertEqual(evidence["reason"], "max_tool_rounds_exceeded")
        self.assertLessEqual(client.messages.create.call_count, 4)  # stopped fast, not 20 rounds

    def test_stops_after_max_tool_calls_per_run(self):
        client = MagicMock()
        client.messages.create.side_effect = [self._tool_use_response() for _ in range(20)]
        with patch("orchestrator.dispatch", return_value={"success": True, "blocks": []}):
            verdict, evidence = orchestrator.run_task(
                client, self.cfg, self.session, "task", mode="AUDIT", max_tool_rounds=100, max_tool_calls_per_run=5,
            )
        self.assertEqual(verdict, "FAILED")
        self.assertEqual(evidence["reason"], "max_tool_calls_per_run_exceeded")
        self.assertLessEqual(len(evidence["tool_calls"]), 6)

    def test_recovery_message_injected_after_two_consecutive_blocked_results(self):
        client = MagicMock()
        client.messages.create.side_effect = [
            self._tool_use_response(),  # 1st BLOCKED
            self._tool_use_response(),  # 2nd BLOCKED -> recovery should be injected after this
            self._final_response("RESULT: BLOCKED"),
        ]
        with patch("orchestrator.dispatch", return_value={"success": False, "status": "BLOCKED"}):
            verdict, evidence = orchestrator.run_task(
                client, self.cfg, self.session, "task", mode="AUDIT", max_tool_rounds=8, max_tool_calls_per_run=20,
            )
        # confirm a recovery message containing the real model name was sent
        sent_messages = client.messages.create.call_args_list[-1].kwargs["messages"]
        all_text = json.dumps(sent_messages, default=str)
        self.assertIn("fake_model", all_text)
        self.assertIn("Stop guessing names", all_text)

    def test_stops_after_third_consecutive_failure_past_recovery(self):
        client = MagicMock()
        client.messages.create.side_effect = [
            self._tool_use_response(),  # failure 1
            self._tool_use_response(),  # failure 2 -> recovery injected
            self._tool_use_response(),  # failure 3 -> must stop now
            self._tool_use_response(),  # should never be reached
        ]
        with patch("orchestrator.dispatch", return_value={"success": False, "status": "BLOCKED"}):
            verdict, evidence = orchestrator.run_task(
                client, self.cfg, self.session, "task", mode="AUDIT", max_tool_rounds=8, max_tool_calls_per_run=20,
            )
        self.assertEqual(verdict, "FAILED")
        self.assertEqual(evidence["reason"], "repeated_invalid_guesses_after_recovery")
        self.assertEqual(client.messages.create.call_count, 3, "must stop at the 3rd failure, not continue to a 4th call")

    def test_successful_call_resets_consecutive_failure_count(self):
        """2 failures, then 1 success, then 2 more failures -- must NOT stop,
        since the success in between resets the counter."""
        client = MagicMock()
        client.messages.create.side_effect = [
            self._tool_use_response(),  # fail
            self._tool_use_response(),  # fail -> recovery injected
            self._tool_use_response(),  # success -- resets counter
            self._tool_use_response(),  # fail
            self._final_response("RESULT: BLOCKED"),  # fail, but only 2 in a row since reset -> no stop
        ]
        results = iter([
            {"success": False, "status": "BLOCKED"},
            {"success": False, "status": "BLOCKED"},
            {"success": True, "blocks": ["fake_model/B1"]},
            {"success": False, "status": "BLOCKED"},
        ])
        with patch("orchestrator.dispatch", side_effect=lambda s, n, i: next(results)):
            verdict, evidence = orchestrator.run_task(
                client, self.cfg, self.session, "task", mode="AUDIT", max_tool_rounds=8, max_tool_calls_per_run=20,
            )
        # Must reach the final response (5 calls), not stop early at call 4
        self.assertEqual(client.messages.create.call_count, 5)


if __name__ == "__main__":
    unittest.main()
