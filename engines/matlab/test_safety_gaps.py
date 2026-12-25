"""Regression tests: critical-block detection, read-only audits, queue acknowledgement."""
import argparse
import json
from unittest import mock

import pytest

import orchestrator
from permissions import RiskLevel, classify_target_risk


@pytest.mark.parametrize("path", [
    "fc/Arming/AND", "fc/PID Controller1", "fc/PIDController2", "fc/AHRS", "fc/Motor Output/Saturation",
    "fc/MotorOutput_1", "fc/Geofence", "fc/Kill Switch", "fc/Fail safe and Safety/Gain", "fc/fail_safe",
    "fc/Sensor Fusion", "fc/PWM Output1",
])
def test_critical_blocks(path):
    assert classify_target_risk(path, RiskLevel.MEDIUM) is RiskLevel.CRITICAL


@pytest.mark.parametrize("path", ["fc/Alarm LED", "fc/Harmonic Notch Filter", "fc/Description", "fc/SomeGain", "", None])
def test_ordinary_blocks(path):
    assert classify_target_risk(path, RiskLevel.MEDIUM) is RiskLevel.MEDIUM


def test_audit_offers_no_side_effects():
    names = {t["name"] for t in orchestrator._tool_schema_for_mode("AUDIT")}
    assert not names & (orchestrator.MUTATING_TOOLS | orchestrator.EXECUTION_TOOLS | {"backup_model"})
    assert "find_system" in names


def _queue(tmp_path, ack):
    tasks = [{"id": "ARM-002", "prompt": "p", "critical_ack": True}, {"id": "MODE-001", "prompt": "p"}]
    qf = tmp_path / "q.json"
    qf.write_text(json.dumps(tasks))
    cfg = mock.Mock(task_registry_path=str(tmp_path / "r.json"), evidence_dir=str(tmp_path / "e"), backup_dir="b", model_path="m")
    seen, session = [], mock.Mock()
    session.set_critical_ack.side_effect = lambda v: seen.append(v)
    args = argparse.Namespace(model_path="m", queue_file=str(qf), implement=True, critical_ack_tasks=ack)
    done = ("PASSED", {"tool_calls": [], "final_text": "RESULT: PASSED"})
    with mock.patch.multiple(orchestrator, load_config=lambda *_: cfg, Anthropic=mock.Mock(),
                             MatlabSession=lambda **_: session, run_task=lambda *a, **k: done):
        orchestrator.cmd_queue(args)
    return seen


def test_queue_ack_covers_only_named_tasks(tmp_path):
    assert _queue(tmp_path, "ARM-002")[:2] == [True, False]


def test_queue_file_cannot_authorize_itself(tmp_path):
    assert True not in _queue(tmp_path, "")


def test_queue_rejects_unknown_ack(tmp_path):
    with pytest.raises(SystemExit):
        _queue(tmp_path, "TYPO-1")
