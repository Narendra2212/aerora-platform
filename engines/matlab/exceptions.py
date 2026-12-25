"""
exceptions.py

Structured exception hierarchy for the MATLAB automation layer. Replaces
the single generic MatlabToolError from the earlier scaffold with distinct
classes so callers (and Claude, reading tool_result error text) can tell
"MATLAB itself failed" from "you asked for something not permitted" from
"the change didn't verify."

Every exception preserves the original MATLAB error text via `__cause__`
(Python's standard exception chaining) rather than swallowing it -- per
the rule "do not mask the original MATLAB error message."
"""


class MatlabToolError(Exception):
    """Base class for all errors raised by this automation layer.
    Kept as the root so existing `except MatlabToolError` call sites
    (including the tests from the previous scaffold) keep working."""


class MatlabSessionError(MatlabToolError):
    """MATLAB Engine itself failed to start, connect, or load a model --
    a session-lifecycle problem, not a specific operation's problem."""


class MatlabCompileError(MatlabToolError):
    """The model failed to enter or exit the compiled state, or a
    compile-dependent operation (sample times, diagnostics) failed."""


class MatlabVerificationError(MatlabToolError):
    """An operation appeared to execute without MATLAB raising an error,
    but post-change verification found the actual state doesn't match
    what was requested. This is the 'never trust that a modification
    succeeded' rule made concrete: set_param succeeding is not evidence
    of success, only a read-back match is."""


class MatlabPathError(MatlabToolError):
    """A supplied block/system path does not exist, or a discovered
    path could not be normalized into a safe JSON-serializable form."""


class UnexpectedChangeError(MatlabVerificationError):
    """A snapshot comparison found changes beyond what the task declared
    as its expected change set -- the task must FAIL, not silently
    continue, per Phase 32."""


class PermissionDeniedError(MatlabToolError):
    """A tool call was refused by the permission matrix -- wrong mode,
    missing backup, or a risk level the current policy doesn't allow.
    Distinct from PermissionError (Python builtin) so it can carry
    structured `.risk_level` / `.reason` attributes without shadowing
    the builtin name everywhere."""

    def __init__(self, message: str, risk_level: str = None, reason: str = None):
        super().__init__(message)
        self.risk_level = risk_level
        self.reason = reason
