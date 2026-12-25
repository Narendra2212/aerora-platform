"""
permissions.py

Central, explicit permission policy (Phase 30/31). Every tool declares its
risk level and category here, in one place, instead of scattering
`if self.mode != "IMPLEMENT": raise ...` checks through matlab_tools.py.

Risk levels (Phase 31):
    LOW      -- read parameter, discovery, snapshots, solver/diagnostics reads
    MEDIUM   -- set a non-safety-critical parameter
    HIGH     -- wiring changes (add_line/delete_line), structural changes
    CRITICAL -- arming logic, failsafe logic, PWM, flight-control gains,
                sensor-fusion configuration, anything the task registry
                marks as touching one of those subsystems

The policy answers exactly one question per call: is this tool call
allowed right now, given the session's mode, backup state, and the
declared risk level of the specific target? Claude cannot override this --
it lives in Python and runs regardless of what Claude's tool_use asks for.
"""

import re
from dataclasses import dataclass
from enum import Enum

from exceptions import PermissionDeniedError


class RiskLevel(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class ToolCategory(str, Enum):
    DISCOVERY = "DISCOVERY"
    TIMING = "TIMING"
    SNAPSHOT = "SNAPSHOT"
    MUTATION = "MUTATION"
    EXECUTION = "EXECUTION"
    RELEASE = "RELEASE"
    TASKS = "TASKS"


# Static declaration: every tool name maps to (category, base risk level).
# Mutation tools additionally require IMPLEMENT mode + backup regardless of
# risk level -- risk level governs an ADDITIONAL gate on top of that for
# CRITICAL operations (see requires_explicit_critical_ack below).
TOOL_POLICY = {
    # DISCOVERY -- always LOW, never gated beyond "engine must be running"
    "find_system":            (ToolCategory.DISCOVERY, RiskLevel.LOW),
    "find_blocks_by_name":    (ToolCategory.DISCOVERY, RiskLevel.LOW),
    "find_blocks_by_type":    (ToolCategory.DISCOVERY, RiskLevel.LOW),
    "get_block_info":         (ToolCategory.DISCOVERY, RiskLevel.LOW),
    "get_param":               (ToolCategory.DISCOVERY, RiskLevel.LOW),
    "get_multiple_parameters": (ToolCategory.DISCOVERY, RiskLevel.LOW),
    "get_port_connectivity":   (ToolCategory.DISCOVERY, RiskLevel.LOW),
    "get_line_connectivity":   (ToolCategory.DISCOVERY, RiskLevel.LOW),
    "get_connections":         (ToolCategory.DISCOVERY, RiskLevel.LOW),

    # TIMING -- LOW (read-only), but compiles the model, so still requires
    # the engine to be in a valid state; no mutation gate needed
    "get_solver_info":              (ToolCategory.TIMING, RiskLevel.LOW),
    "compile_model":                (ToolCategory.TIMING, RiskLevel.LOW),
    "terminate_compile":            (ToolCategory.TIMING, RiskLevel.LOW),
    "get_compiled_sample_time":     (ToolCategory.TIMING, RiskLevel.LOW),
    "get_compiled_sample_times":    (ToolCategory.TIMING, RiskLevel.LOW),
    "get_block_sample_times":       (ToolCategory.TIMING, RiskLevel.LOW),
    "get_block_compiled_sample_time": (ToolCategory.TIMING, RiskLevel.LOW),
    "get_block_declared_sample_time": (ToolCategory.TIMING, RiskLevel.LOW),
    "get_model_diagnostics":        (ToolCategory.TIMING, RiskLevel.LOW),

    # SNAPSHOT -- LOW
    "create_model_snapshot": (ToolCategory.SNAPSHOT, RiskLevel.LOW),

    # backup_model is technically a MUTATION category in the sense that it
    # writes a file, but it never requires IMPLEMENT mode/backup itself --
    # it's what ENABLES the gate for everything else. Classified LOW so it
    # is always callable, matching "backup_model has no gate" in matlab_tools.py.
    "backup_model": (ToolCategory.SNAPSHOT, RiskLevel.LOW),

    # MUTATION -- risk level varies; category always requires IMPLEMENT+backup
    "set_param":       (ToolCategory.MUTATION, RiskLevel.MEDIUM),
    "add_line":        (ToolCategory.MUTATION, RiskLevel.HIGH),
    "delete_line":     (ToolCategory.MUTATION, RiskLevel.HIGH),
    "add_block":       (ToolCategory.MUTATION, RiskLevel.HIGH),
    "delete_block":    (ToolCategory.MUTATION, RiskLevel.HIGH),
    # replace_block/copy_block: NOT in policy because NOT implemented in
    # matlab_tools.py -- see module docstring there and the final report.
    "save_as_version": (ToolCategory.MUTATION, RiskLevel.MEDIUM),

    # EXECUTION -- does not mutate the model file, but runs real compute
    # and can be expensive/slow; treated as MEDIUM, gated on engine state
    # rather than IMPLEMENT mode (these don't change the model itself)
    "run_simulation": (ToolCategory.EXECUTION, RiskLevel.MEDIUM),
    "run_sil_test":   (ToolCategory.EXECUTION, RiskLevel.MEDIUM),
    "codegen_build":  (ToolCategory.EXECUTION, RiskLevel.MEDIUM),

    # RELEASE
    "verify_codegen_artifacts": (ToolCategory.RELEASE, RiskLevel.LOW),
    # save_model: NOT in policy -- save_as_version is the implemented,
    # never-overwrites-master equivalent; a bare "save_model" that could
    # overwrite the master file was deliberately not built.

    # TASKS category (task_status/task_evidence) intentionally omitted:
    # task lifecycle is managed by task_registry.py directly from
    # orchestrator.py, not exposed as a Claude-callable MATLAB tool. See
    # final report.
}

# Whole words in a block path that escalate ANY mutation on them to CRITICAL,
# regardless of the tool's base risk level -- this is how "arming logic"
# or "failsafe logic" gets extra scrutiny even via an ordinary set_param.
CRITICAL_SUBSYSTEM_MARKERS = (
    "arm", "arming", "armed", "disarm", "disarming", "failsafe", "fail safe",
    "pwm", "mixer", "watchdog", "motor", "motors", "esc", "throttle",
    # flight-control gains and sensor fusion (see the CRITICAL definition above)
    "pid", "attitude", "ahrs", "ekf", "kalman", "sensor fusion",
    "geofence", "kill", "rth", "rtl",
)


def _words(path: str) -> str:
    """'MotorOutput_1/PIDController' -> ' motor output pid controller '. Matching
    whole words avoids false alarms such as "Alarm" or "Harmonic" for "arm"."""
    spaced = re.sub(r"([a-z])([A-Z])|([A-Z]+)([A-Z][a-z])", r"\1\3 \2\4", path or "")
    return " " + " ".join(re.findall(r"[a-z]+", spaced.lower())) + " "


def classify_target_risk(block_path: str, base_risk: RiskLevel) -> RiskLevel:
    """Escalate risk to CRITICAL if the target path suggests a
    safety-critical subsystem, regardless of the tool's base risk level."""
    words = _words(block_path)
    if any(f" {marker} " in words for marker in CRITICAL_SUBSYSTEM_MARKERS):
        return RiskLevel.CRITICAL
    return base_risk


@dataclass
class PermissionContext:
    mode: str                  # "READ_ONLY" or "IMPLEMENT"
    backed_up_this_session: bool
    critical_ack: bool = False  # explicit extra confirmation for CRITICAL ops


def check_permission(tool_name: str, block_path: str, ctx: PermissionContext) -> RiskLevel:
    """Raises PermissionDeniedError if the call is not allowed; returns the
    resolved risk level (possibly escalated) if it is."""
    if tool_name not in TOOL_POLICY:
        raise PermissionDeniedError(f"Unknown tool '{tool_name}' -- not in the permission policy.")

    category, base_risk = TOOL_POLICY[tool_name]
    risk = classify_target_risk(block_path, base_risk)

    if category == ToolCategory.MUTATION:
        if ctx.mode != "IMPLEMENT":
            raise PermissionDeniedError(
                f"Refused: '{tool_name}' is a mutation and the session is in READ_ONLY mode.",
                risk_level=risk.value, reason="mode_not_implement",
            )
        if not ctx.backed_up_this_session:
            raise PermissionDeniedError(
                f"Refused: '{tool_name}' requires a backup taken this session; none exists.",
                risk_level=risk.value, reason="no_backup",
            )
        if risk == RiskLevel.CRITICAL and not ctx.critical_ack:
            raise PermissionDeniedError(
                f"Refused: '{tool_name}' targets a CRITICAL subsystem ({block_path}). "
                "This requires explicit critical_ack=True on the session before proceeding -- "
                "arming/failsafe/motor-output/flight-control/sensor-fusion changes are not permitted through the "
                "ordinary IMPLEMENT+backup gate alone.",
                risk_level=risk.value, reason="critical_ack_required",
            )

    return risk
