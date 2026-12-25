"""
tests/test_permissions.py

Pure unit tests -- no MATLAB mocking needed, permissions.py has zero
dependency on matlab.engine.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from exceptions import PermissionDeniedError  # noqa: E402
from permissions import PermissionContext, RiskLevel, check_permission, classify_target_risk  # noqa: E402


class TestRiskClassification(unittest.TestCase):
    def test_arming_path_escalates_to_critical(self):
        self.assertEqual(classify_target_risk("model/Arming/Safety Subsystem/AND", RiskLevel.MEDIUM), RiskLevel.CRITICAL)

    def test_failsafe_path_escalates(self):
        self.assertEqual(classify_target_risk("model/Fail safe and Safety/Gain", RiskLevel.MEDIUM), RiskLevel.CRITICAL)

    def test_pwm_path_escalates(self):
        self.assertEqual(classify_target_risk("model/PWM Output1", RiskLevel.MEDIUM), RiskLevel.CRITICAL)

    def test_ordinary_path_keeps_base_risk(self):
        self.assertEqual(classify_target_risk("model/SomeGain", RiskLevel.MEDIUM), RiskLevel.MEDIUM)

    def test_case_insensitive(self):
        self.assertEqual(classify_target_risk("model/ARMING/Block", RiskLevel.LOW), RiskLevel.CRITICAL)


class TestPermissionCheck(unittest.TestCase):
    def test_discovery_never_gated(self):
        ctx = PermissionContext(mode="READ_ONLY", backed_up_this_session=False)
        risk = check_permission("find_system", "model/AnyBlock", ctx)
        self.assertEqual(risk, RiskLevel.LOW)

    def test_mutation_refused_read_only(self):
        ctx = PermissionContext(mode="READ_ONLY", backed_up_this_session=True)
        with self.assertRaises(PermissionDeniedError):
            check_permission("set_param", "model/Block", ctx)

    def test_mutation_refused_no_backup(self):
        ctx = PermissionContext(mode="IMPLEMENT", backed_up_this_session=False)
        with self.assertRaises(PermissionDeniedError):
            check_permission("set_param", "model/Block", ctx)

    def test_mutation_allowed_implement_plus_backup(self):
        ctx = PermissionContext(mode="IMPLEMENT", backed_up_this_session=True)
        risk = check_permission("set_param", "model/OrdinaryBlock", ctx)
        self.assertEqual(risk, RiskLevel.MEDIUM)

    def test_critical_target_refused_without_ack(self):
        ctx = PermissionContext(mode="IMPLEMENT", backed_up_this_session=True, critical_ack=False)
        with self.assertRaises(PermissionDeniedError) as e:
            check_permission("set_param", "model/Arming/Block", ctx)
        self.assertEqual(e.exception.reason, "critical_ack_required")

    def test_critical_target_allowed_with_ack(self):
        ctx = PermissionContext(mode="IMPLEMENT", backed_up_this_session=True, critical_ack=True)
        risk = check_permission("set_param", "model/Arming/Block", ctx)
        self.assertEqual(risk, RiskLevel.CRITICAL)

    def test_unknown_tool_refused(self):
        ctx = PermissionContext(mode="READ_ONLY", backed_up_this_session=False)
        with self.assertRaises(PermissionDeniedError):
            check_permission("eval_arbitrary_matlab", "model", ctx)


if __name__ == "__main__":
    unittest.main()
