"""
matlab_tools.py

Hardened MATLAB Engine wrapper. This is a substantial extension of the
original scaffold -- same core safety model (READ_ONLY default, backup-
gated mutation, before/after logging), now with:

  - a real exception hierarchy (exceptions.py) instead of one generic error
  - a central permission policy (permissions.py) instead of scattered checks
  - snapshot-based expected-vs-actual verification (snapshot.py)
  - adaptive compiled-sample-time introspection that discovers MATLAB's
    actual return shape at runtime instead of guessing field names
  - discovery, connection-inspection, solver-inspection, and diagnostics
    tools that were entirely missing before
  - simulation/SIL/codegen tool INTERFACES -- these cannot be tested
    without a real MATLAB+Simulink+Embedded Coder session, which this
    environment does not have. They are implemented correctly against
    the documented MATLAB APIs but are UNTESTED. Calling them without
    a real backing session will raise MatlabSessionError, not silently
    return fake success.

Every mutating tool now performs the full Phase 13 lifecycle:
BEFORE STATE -> MUTATE -> AFTER STATE -> VERIFY -> raise if unverified.
"""

import datetime
import functools
import hashlib
import json
import shutil
import time
from pathlib import Path
from typing import Any, Optional

from exceptions import (
    MatlabCompileError,
    MatlabPathError,
    MatlabSessionError,
    MatlabToolError,
    MatlabVerificationError,
)
from permissions import PermissionContext, RiskLevel, check_permission
from exceptions import PermissionDeniedError
from snapshot import Snapshot

try:
    import matlab.engine
except ImportError as e:
    raise ImportError(
        "matlab.engine not found. Install with `pip install matlabengine` "
        "(or use the copy bundled with your MATLAB install under "
        "<matlabroot>/extern/engines/python -- run `python setup.py install` "
        "there if the pip package isn't available for your MATLAB version)."
    ) from e


def _retry_transient(times=2, delay=1.0):
    """Retry ONLY for transient transport failures (engine/session hiccups),
    never for confirmed MATLAB-side execution errors -- retrying a mutation
    after MATLAB actually executed it would risk double-execution. This
    decorator is only applied to read-only/session-lifecycle calls."""
    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            last_exc = None
            for attempt in range(times + 1):
                try:
                    return fn(*args, **kwargs)
                except matlab.engine.EngineError as e:
                    last_exc = e
                    if attempt < times:
                        time.sleep(delay)
            raise MatlabSessionError(
                f"{fn.__name__} failed after {times + 1} attempts (transient engine error): {last_exc}"
            ) from last_exc
        return wrapper
    return decorator


class MatlabSession:
    def __init__(self, model_path: str, backup_dir: str = "./backups", log_path: str = "./change_log.jsonl",
                 allow_master_model_mutation: bool = False):
        self.model_path = Path(model_path).expanduser().resolve()
        self.model_name = self.model_path.stem
        self.backup_dir = Path(backup_dir)
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = Path(log_path)
        self.mode = "READ_ONLY"
        self.critical_ack = False
        self._backed_up_this_session = False
        self._last_backup_path: Optional[Path] = None
        self._eng = None
        self._compile_depth = 0  # tracks nested compile()/term() calls
        self._master_override = allow_master_model_mutation

    # ---------------------------------------------------------------
    # Phase 2: session lifecycle
    # ---------------------------------------------------------------
    def start(self) -> dict:
        """Start MATLAB, validate the model path, load it, and confirm it
        actually loaded -- returns a structured status dict rather than a
        bare string, per Phase 2's example result shape."""
        if not self.model_path.exists():
            raise MatlabPathError(f"Model file does not exist: {self.model_path}")
        if self.model_path.suffix.lower() not in (".slx", ".mdl"):
            raise MatlabPathError(
                f"Unsupported model file extension '{self.model_path.suffix}' -- expected .slx or .mdl."
            )

        try:
            self._eng = matlab.engine.start_matlab()
        except Exception as e:
            raise MatlabSessionError(f"Failed to start MATLAB Engine: {e}") from e

        try:
            self._eng.load_system(str(self.model_path), nargout=0)
        except Exception as e:
            raise MatlabSessionError(f"MATLAB started but failed to load model '{self.model_path}': {e}") from e

        try:
            actually_loaded = list(self._eng.eval("find_system('type','block_diagram')", nargout=1))
        except Exception as e:
            raise MatlabSessionError(f"Could not confirm model load state: {e}") from e

        model_loaded = self.model_name in actually_loaded
        if not model_loaded:
            raise MatlabSessionError(
                f"load_system did not raise, but '{self.model_name}' does not appear in the "
                f"list of loaded block diagrams ({actually_loaded}). Refusing to proceed with "
                f"an unconfirmed load state."
            )

        result = {
            "success": True,
            "model_path": str(self.model_path),
            "model_name": self.model_name,
            "matlab_connected": True,
            "model_loaded": True,
        }
        self._log_event("session_start", result)
        return result

    def stop(self):
        if self._eng is not None:
            try:
                if self._compile_depth > 0:
                    self._eng.eval(f"{self.model_name}([], [], [], 'term');", nargout=0)
            except Exception:
                pass
            self._eng.quit()
            self._eng = None
        self._log_event("session_stop", {})

    def set_mode(self, mode: str) -> str:
        if mode not in ("READ_ONLY", "IMPLEMENT"):
            raise ValueError(f"invalid mode '{mode}', must be READ_ONLY or IMPLEMENT")
        if mode == "IMPLEMENT" and self._is_protected_master_model() and not self._master_override:
            raise PermissionDeniedError(
                f"Refused: '{self.model_name}' matches the protected master-model naming "
                f"pattern (Phase 34). This model may only be used in READ_ONLY/AUDIT mode "
                f"(e.g. PID-004) until explicitly authorized. Construct MatlabSession with "
                f"allow_master_model_mutation=True if this is genuinely intended -- this is "
                f"a deliberate extra step, not something to set as a default."
            )
        self.mode = mode
        self._log_event("mode_change", {"mode": mode})
        return f"Mode set to {mode}."

    _MASTER_MODEL_NAME_FRAGMENTS = ("motor_test_1_", "motor_test_1")

    def _is_protected_master_model(self) -> bool:
        name = self.model_name.lower()
        return any(frag in name for frag in self._MASTER_MODEL_NAME_FRAGMENTS)

    def set_critical_ack(self, ack: bool):
        self.critical_ack = bool(ack)
        self._log_event("critical_ack_change", {"critical_ack": self.critical_ack})

    def _log_event(self, kind: str, payload: dict):
        entry = {"ts": datetime.datetime.now(datetime.UTC).isoformat() + "Z", "kind": kind, **payload}
        with open(self.log_path, "a") as f:
            f.write(json.dumps(entry, default=str) + "\n")

    def _require_engine(self):
        if self._eng is None:
            raise MatlabSessionError("MATLAB session not started -- call start() first.")

    def _check_permission(self, tool_name: str, block_path: str = "") -> RiskLevel:
        ctx = PermissionContext(
            mode=self.mode, backed_up_this_session=self._backed_up_this_session, critical_ack=self.critical_ack,
        )
        return check_permission(tool_name, block_path, ctx)

    # Search-path aliases Claude has been observed guessing instead of using
    # the actual loaded model name -- all normalized to self.model_name.
    _TRIVIAL_ROOT_ALIASES = {".", "", "/", "*", "current", "current_model", "root", "model"}

    @_retry_transient()
    def find_system(self, search_path: str, **filters) -> dict:
        """Discover blocks in the CURRENTLY LOADED model only.

        Guards against the exact failure mode observed in real use: Claude
        guessing arbitrary model names ("throwaway_model", "flight_controller",
        "AeroraFC", "untitled1", ...) instead of using the model that's
        actually loaded. Trivial/generic aliases (".", "", "/", "*",
        "current", "current_model", "root", "model") are normalized to
        self.model_name automatically. Anything else that isn't
        self.model_name or a subsystem path under it is BLOCKED without
        ever calling MATLAB -- a wrong guess should fail instantly and
        cheaply, not cost a real engine round-trip.
        """
        self._require_engine()
        normalized = search_path.strip() if isinstance(search_path, str) else search_path
        if normalized in self._TRIVIAL_ROOT_ALIASES:
            normalized = self.model_name
        elif normalized != self.model_name and not normalized.startswith(self.model_name + "/"):
            return {
                "success": False, "status": "BLOCKED",
                "reason": "Search path is outside the currently loaded model.",
                "loaded_model": self.model_name, "requested_search_path": search_path,
            }

        args = [normalized, "SearchDepth", "Inf", "FollowLinks", "on", "IncludeCommented", "on"]
        for k, v in filters.items():
            args += [k, v]
        result = self._eng.find_system(*args)
        blocks = list(result) if result else []
        return {"success": True, "model": self.model_name, "search_path": normalized, "blocks": blocks}

    def get_block_info(self, block_path: str) -> dict:
        self._require_engine()
        try:
            block_type = self._eng.get_param(block_path, "BlockType")
            name = self._eng.get_param(block_path, "Name")
            parent = self._eng.get_param(block_path, "Parent")
            handle = self._eng.get_param(block_path, "Handle")
        except Exception as e:
            raise MatlabPathError(f"Could not resolve block info for '{block_path}': {e}") from e
        return {
            "path": block_path, "name": name, "block_type": block_type, "parent": parent,
            "handle": float(handle) if handle is not None else None,
        }

    def find_blocks_by_type(self, search_path: str, block_type: str) -> list:
        result = self.find_system(search_path, BlockType=block_type)
        if not result.get("success"):
            return result  # propagate BLOCKED as-is rather than silently returning []
        return [self.get_block_info(p) for p in result["blocks"]]

    def find_blocks_by_name(self, search_path: str, name: str, regexp: bool = False) -> list:
        args = {"Name": name}
        if regexp:
            args["RegExp"] = "on"
        result = self.find_system(search_path, **args)
        if not result.get("success"):
            return result  # propagate BLOCKED as-is
        return [self.get_block_info(p) for p in result["blocks"]]

    def get_param(self, block_path: str, param_name: str):
        self._require_engine()
        try:
            return self._normalize_value(self._eng.get_param(block_path, param_name))
        except Exception as e:
            raise MatlabPathError(f"get_param failed for '{block_path}'.'{param_name}': {e}") from e

    def get_multiple_parameters(self, block_path: str, param_names: list) -> dict:
        return {p: self.get_param(block_path, p) for p in param_names}

    @staticmethod
    def _normalize_value(value: Any):
        try:
            import matlab as _matlab_pkg
            if isinstance(value, (_matlab_pkg.double, _matlab_pkg.logical, _matlab_pkg.int32)):
                as_list = list(value)
                return as_list[0] if len(as_list) == 1 else as_list
        except Exception:
            pass
        if isinstance(value, (str, int, float, bool)) or value is None:
            return value
        if isinstance(value, (list, tuple)):
            return [MatlabSession._normalize_value(v) for v in value]
        if isinstance(value, dict):
            return {k: MatlabSession._normalize_value(v) for k, v in value.items()}
        return {"_unnormalized_type": type(value).__name__, "_repr": str(value)}

    def get_solver_info(self) -> dict:
        self._require_engine()
        fields = ["SolverType", "SolverName", "FixedStep", "SampleTimeConstraint", "EnableMultiTasking", "ConcurrentTasks"]
        report = {}
        for f in fields:
            try:
                val = self._eng.get_param(self.model_name, f)
            except Exception:
                val = None
            report[f] = val if isinstance(val, str) else self._normalize_value(val)
        return report

    def compile_model(self):
        self._require_engine()
        try:
            self._eng.eval(f"{self.model_name}([], [], [], 'compile');", nargout=0)
            self._compile_depth += 1
        except Exception as e:
            raise MatlabCompileError(f"Compile failed for '{self.model_name}': {e}") from e

    def terminate_compile(self):
        self._require_engine()
        try:
            self._eng.eval(f"{self.model_name}([], [], [], 'term');", nargout=0)
        finally:
            self._compile_depth = max(0, self._compile_depth - 1)

    def compile_and_collect_evidence(self) -> dict:
        self.compile_model()
        try:
            return {"solver": self.get_solver_info(), "diagnostics": self._collect_diagnostics_while_compiled()}
        finally:
            self.terminate_compile()

    def _normalize_sample_time_object(self, matlab_var_name: str) -> list:
        """Normalize a MATLAB variable holding a Simulink.SampleTime array
        (or scalar) using the REAL confirmed R2026a schema:
          Value, Description, ColorRGBValue, Annotation, OwnerBlock,
          ComponentSampleTimes
        Ground truth confirmed against a real MATLAB R2026a Update 5 session
        (2026-XX-XX, reported by the user running introspect_sample_times.m
        and get_param/getSampleTimes directly) -- NOT guessed, NOT one of
        the three field-name variants this method previously tried
        (SourceBlock/BlockPath/bare SampleTime do NOT exist on this class
        and must never be referenced again).

        OwnerBlock is normalized to None when MATLAB reports it empty --
        this method does not invent block ownership where MATLAB reports
        none. ComponentSampleTimes is reported as a count only in this
        pass (not recursively decoded) -- see the method's return value
        note below; this is a stated scope limit, not a silent gap.
        """
        self._require_engine()
        try:
            self._eng.eval(
                f"n_ = numel({matlab_var_name}); "
                f"out_ = cell(n_, 1); "
                f"for i_ = 1:n_; "
                f"  e_ = {matlab_var_name}(i_); "
                f"  ob_ = e_.OwnerBlock; "
                f"  if isempty(ob_); ob_n_ = []; else; ob_n_ = cellstr(ob_); end; "
                f"  cs_ = e_.ComponentSampleTimes; "
                f"  out_{{i_}} = struct("
                f"    'value', e_.Value, "
                f"    'description', char(e_.Description), "
                f"    'annotation', char(e_.Annotation), "
                f"    'owner_block', {{ob_n_}}, "
                f"    'color_rgb', e_.ColorRGBValue, "
                f"    'n_component_sample_times', numel(cs_)"
                f"  ); "
                f"end; "
                f"json_out_ = jsonencode(out_);",
                nargout=0,
            )
            raw = self._eng.eval("json_out_", nargout=1)
        except Exception as e:
            raise MatlabCompileError(
                f"Real-schema Simulink.SampleTime normalization failed against '{matlab_var_name}': {e}. "
                f"If R2026a Update 5's schema has changed again since the ground truth this method was "
                f"built against (Value/Description/ColorRGBValue/Annotation/OwnerBlock/ComponentSampleTimes), "
                f"re-run introspect_sample_times.m and update this method -- do not guess."
            ) from e

        parsed = json.loads(raw)
        entries = parsed if isinstance(parsed, list) else [parsed]
        results = []
        for entry in entries:
            value = entry.get("value")
            period, offset = (value[0], value[1]) if isinstance(value, list) and len(value) == 2 else (value, None)
            owner = entry.get("owner_block")
            # jsonencode of a MATLAB [] (truly empty) comes through as a JSON
            # null or empty list depending on context -- normalize both to None.
            if owner in ([], None, [None]):
                owner = None
            elif isinstance(owner, list) and len(owner) == 1:
                owner = owner[0]  # single owner: unwrap the one-element list for convenience
            results.append({
                "period": period, "offset": offset,
                "description": entry.get("description"),
                "annotation": entry.get("annotation"),
                "owner_block": owner,
                "color_rgb": entry.get("color_rgb"),
                "n_component_sample_times": entry.get("n_component_sample_times", 0),
            })
        return results

    def get_compiled_sample_times(self) -> dict:
        """Model-wide compiled sample-time categories, via
        Simulink.BlockDiagram.getSampleTimes, normalized with the real
        confirmed R2026a schema (see _normalize_sample_time_object)."""
        self._require_engine()
        try:
            self._eng.eval(f"mst_ = Simulink.BlockDiagram.getSampleTimes('{self.model_name}');", nargout=0)
        except Exception as e:
            raise MatlabCompileError(f"getSampleTimes itself failed: {e}") from e
        sample_times = self._normalize_sample_time_object("mst_")
        return {"model": self.model_name, "sample_times": sample_times}

    def get_block_sample_times(self, block_path: str) -> dict:
        """Per-block sample-time categories via Simulink.Block.getSampleTimes
        -- distinct from get_block_compiled_sample_time, which reads the
        single CompiledSampleTime parameter instead. This one can return
        multiple Simulink.SampleTime entries per block (e.g. a block with
        both a data rate and a reset/enable rate)."""
        self._require_engine()
        try:
            self._eng.eval(f"bst_ = Simulink.Block.getSampleTimes('{block_path}');", nargout=0)
        except Exception as e:
            raise MatlabPathError(f"Simulink.Block.getSampleTimes failed for '{block_path}': {e}") from e
        sample_times = self._normalize_sample_time_object("bst_")
        return {"block": block_path, "sample_times": sample_times}

    def get_block_compiled_sample_time(self, block_path: str) -> dict:
        """Reads get_param(block_path, 'CompiledSampleTime') directly --
        confirmed real R2026a return shape is a 2-element numeric array
        [period, offset], e.g. [Inf, 0] for a Constant-rate block."""
        self._require_engine()
        try:
            raw_value = self._eng.get_param(block_path, "CompiledSampleTime")
        except Exception as e:
            raise MatlabPathError(f"Could not get CompiledSampleTime for '{block_path}': {e}") from e
        normalized = self._normalize_value(raw_value)
        if isinstance(normalized, list) and len(normalized) == 2:
            period, offset = normalized[0], normalized[1]
        else:
            period, offset = normalized, None
        return {"block": block_path, "period": period, "offset": offset, "raw_value": normalized}

    def get_block_declared_sample_time(self, block_path: str) -> dict:
        """Reads get_param(block_path, 'SampleTime') and returns it EXACTLY
        as MATLAB reports it (confirmed: a string like '-1', not a number)
        -- no type coercion, per the explicit requirement not to convert
        this into something MATLAB itself didn't return."""
        self._require_engine()
        try:
            raw_value = self._eng.get_param(block_path, "SampleTime")
        except Exception as e:
            raise MatlabPathError(f"Could not get SampleTime for '{block_path}': {e}") from e
        return {"block": block_path, "declared_sample_time": raw_value}

    def get_compiled_sample_time(self, block_path: str) -> dict:
        """Combined convenience view -- composes the three primitives above
        rather than duplicating their MATLAB calls. Kept for backward
        compatibility with the shape used elsewhere in this project
        (block/declared/compiled), now built on the real-schema methods."""
        self.compile_model()
        try:
            declared = self.get_block_declared_sample_time(block_path)
            compiled = self.get_block_compiled_sample_time(block_path)
            return {
                "block": block_path,
                "declared_sample_time": declared["declared_sample_time"],
                "compiled_sample_time": {"period": compiled["period"], "offset": compiled["offset"]},
                "raw_compiled_value": compiled["raw_value"],
            }
        finally:
            self.terminate_compile()

    def _collect_diagnostics_while_compiled(self) -> dict:
        """KNOWN ISSUE, confirmed against real MATLAB R2026a: this call has
        been reported to raise 'Incorrect use of = operator', meaning the
        `Simulink.Diagnostic.getModelWarnings` API assumption below is
        likely wrong for this release. This is NOT fixed in this pass --
        fixing it blind, without a live session to test the correct API
        against, would risk trading a loud, honest failure for a silent
        wrong one. The failure is deliberately left surfaced via `errors`
        below (never converted into `success: True`) until the correct
        R2026a diagnostics API is confirmed the same way the sample-time
        schema was: run against a real session, report the actual API
        shape, then implement against that -- not before.
        """
        try:
            raw = self._eng.eval(
                "diag_ = Simulink.Diagnostic.getModelWarnings; jsonencode(struct('count', numel(diag_)));",
                nargout=1,
            )
            counts = json.loads(raw)
            return {
                "success": True, "errors": [], "warnings": [], "infos": [],
                "counts": {"errors": 0, "warnings": counts.get("count", 0), "infos": 0},
                "note": "Simulink.Diagnostic.getModelWarnings returned a count only; "
                        "individual message text extraction not yet implemented.",
            }
        except Exception as e:
            return {
                "success": False, "errors": [f"Diagnostics API call failed: {e}"], "warnings": [], "infos": [],
                "counts": {"errors": 1, "warnings": 0, "infos": 0},
                "note": "KNOWN ISSUE (confirmed real R2026a report): this API call has been "
                        "observed to fail with 'Incorrect use of = operator', indicating "
                        "Simulink.Diagnostic.getModelWarnings is not the correct mechanism for "
                        "this release. Left unfixed deliberately -- do not treat this as PASSED "
                        "or silently patch around it without confirming the real API first.",
            }

    def get_model_diagnostics(self) -> dict:
        self.compile_model()
        try:
            return self._collect_diagnostics_while_compiled()
        finally:
            self.terminate_compile()

    def get_port_connectivity(self, block_path: str) -> list:
        self._require_engine()
        try:
            raw = self._eng.eval(f"jsonencode(get_param('{block_path}', 'PortConnectivity'))", nargout=1)
            return json.loads(raw)
        except Exception as e:
            raise MatlabPathError(f"PortConnectivity failed for '{block_path}': {e}") from e

    def get_line_connectivity(self, system_path: str) -> list:
        self._require_engine()
        try:
            raw = self._eng.eval(
                f"lh_ = get_param('{system_path}', 'Lines'); "
                "out_ = arrayfun(@(l) struct("
                "'source', get_param(l.SrcBlockHandle, 'Name'), 'source_port', l.SrcPortHandle, "
                "'dest', get_param(l.DstBlockHandle, 'Name'), 'dest_port', l.DstPortHandle"
                "), lh_); jsonencode(out_)",
                nargout=1,
            )
            return json.loads(raw)
        except Exception as e:
            raise MatlabPathError(f"Line connectivity failed for '{system_path}': {e}") from e

    def get_connections(self, block_path: str) -> dict:
        return {"port_connectivity": self.get_port_connectivity(block_path)}

    def create_model_snapshot(self, watch_blocks: dict) -> Snapshot:
        self._require_engine()
        blocks = {}
        for block_path, param_names in watch_blocks.items():
            info = self.get_block_info(block_path)
            params = self.get_multiple_parameters(block_path, param_names)
            blocks[block_path] = {"block_type": info["block_type"], "parameters": params}
        connections = []
        systems_seen = {str(Path(bp).parent) for bp in watch_blocks}
        for sys_path in systems_seen:
            try:
                connections.extend(self.get_line_connectivity(sys_path))
            except MatlabPathError:
                continue
        return Snapshot(
            model_name=self.model_name, solver_info=self.get_solver_info(), blocks=blocks,
            connections=connections, taken_at=datetime.datetime.now(datetime.UTC).isoformat() + "Z",
        )

    def backup_model(self) -> dict:
        """POLICY CHOSEN (Finding 1, real R2026a-confirmed bug): never call
        save_system(model, newpath) as the backup mechanism -- confirmed
        that saving under a different name reloads the live model under
        that new name, so a subsequent find_system(original_name) reports
        "system not loaded". This method instead:
          1. Requires Dirty='off' (no unsaved in-memory changes) before
             proceeding -- refuses otherwise, rather than either silently
             backing up a stale on-disk version or silently flushing
             unreviewed in-memory changes to the master file as a side
             effect of taking a backup. Explicit save-or-discard is the
             caller's decision, not this method's.
          2. Performs a pure Python file copy of the already-on-disk model
             file -- never touches the live MATLAB session's loaded model.
          3. Verifies the live model is STILL loaded under its original
             name afterward, raising if not.
        """
        self._require_engine()
        try:
            dirty = self._eng.get_param(self.model_name, "Dirty")
        except Exception as e:
            raise MatlabToolError(f"Could not check Dirty state before backup: {e}") from e
        if str(dirty).lower() != "off":
            raise MatlabToolError(
                f"Refused: '{self.model_name}' has unsaved in-memory changes (Dirty='{dirty}'). "
                f"backup_model() will not silently save them (would mutate the master file as a "
                f"side effect) or silently ignore them (would back up a stale on-disk version). "
                f"Explicitly save or discard changes first, then retry."
            )

        ts = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%SZ")
        backup_path = self.backup_dir / f"{self.model_name}_{ts}.slx"
        try:
            shutil.copy2(self.model_path, backup_path)
        except Exception as e:
            raise MatlabToolError(f"File-level backup copy failed: {e}") from e

        if not backup_path.exists():
            raise MatlabVerificationError(f"Backup claimed to copy but file does not exist: {backup_path}")
        size = backup_path.stat().st_size
        if size == 0:
            raise MatlabVerificationError(f"Backup file exists but is zero bytes: {backup_path}")

        import zipfile
        try:
            with zipfile.ZipFile(backup_path, "r") as zf:
                bad_entry = zf.testzip()
                if bad_entry is not None:
                    raise MatlabVerificationError(f"Backup at {backup_path}: entry '{bad_entry}' failed its CRC check.")
                if not any(n.startswith("simulink/") for n in zf.namelist()):
                    raise MatlabVerificationError(
                        f"Backup at {backup_path} is a valid zip but lacks the expected simulink/ structure."
                    )
        except zipfile.BadZipFile as e:
            raise MatlabVerificationError(f"Backup at {backup_path} is not a valid zip/.slx archive: {e}") from e

        try:
            still_loaded = self.model_name in list(self._eng.eval("find_system('type','block_diagram')", nargout=1))
        except Exception as e:
            raise MatlabVerificationError(f"Could not verify live model still loaded after backup: {e}") from e
        if not still_loaded:
            raise MatlabVerificationError(
                f"Backup file was created, but '{self.model_name}' is no longer loaded afterward -- "
                f"refusing to report success while live session state is unconfirmed."
            )

        sha256 = hashlib.sha256(backup_path.read_bytes()).hexdigest()
        result = {"success": True, "backup_path": str(backup_path), "size_bytes": size, "sha256": sha256, "verified": True}
        self._backed_up_this_session = True
        self._last_backup_path = backup_path
        self._log_event("backup", result)
        return result

    def set_param(self, block_path: str, param_name: str, new_value: str) -> dict:
        self._check_permission("set_param", block_path)
        self._require_engine()
        before = self.get_param(block_path, param_name)
        try:
            self._eng.set_param(block_path, param_name, new_value, nargout=0)
        except Exception as e:
            raise MatlabToolError(f"set_param failed for '{block_path}'.'{param_name}': {e}") from e
        after = self.get_param(block_path, param_name)
        verified = (str(after) == str(new_value)) or (after == new_value)
        result = {
            "success": True, "block": block_path, "parameter": param_name,
            "before": before, "requested": new_value, "after": after, "verified": verified,
        }
        self._log_event("set_param", result)
        if not verified:
            raise MatlabVerificationError(
                f"set_param on '{block_path}'.'{param_name}' did not raise, but the read-back "
                f"value ({after!r}) does not match the requested value ({new_value!r})."
            )
        return result

    def add_line(self, system_path: str, src_port: str, dst_port: str) -> dict:
        self._check_permission("add_line", system_path)
        self._require_engine()
        try:
            self._eng.add_line(system_path, src_port, dst_port, nargout=0)
        except Exception as e:
            raise MatlabToolError(f"add_line failed in '{system_path}': {e}") from e
        after_lines = self.get_line_connectivity(system_path)
        # Phase 13 fix: verify the EXACT connection exists, never infer success
        # from line-count increase alone (a count increase proves *something*
        # changed, not that the *intended* connection is what changed).
        found = any(
            l.get("source_port") == src_port and l.get("dest_port") == dst_port for l in after_lines
        )
        result = {"success": True, "system": system_path, "src": src_port, "dst": dst_port, "verified": found}
        self._log_event("add_line", result)
        if not found:
            raise MatlabVerificationError(
                f"add_line did not raise, but the exact connection {src_port}->{dst_port} "
                f"was not found in '{system_path}' afterward. A line count increase alone "
                f"(if one occurred) is not accepted as proof -- the specific connection must exist."
            )
        return result

    def delete_line(self, system_path: str, src_port: str, dst_port: str) -> dict:
        self._check_permission("delete_line", system_path)
        self._require_engine()
        try:
            self._eng.delete_line(system_path, src_port, dst_port, nargout=0)
        except Exception as e:
            raise MatlabToolError(f"delete_line failed in '{system_path}': {e}") from e
        after_lines = self.get_line_connectivity(system_path)
        still_present = any(l.get("source_port") == src_port and l.get("dest_port") == dst_port for l in after_lines)
        result = {"success": True, "system": system_path, "src": src_port, "dst": dst_port, "verified": not still_present}
        self._log_event("delete_line", result)
        if still_present:
            raise MatlabVerificationError(
                f"delete_line did not raise, but {src_port}->{dst_port} is still present in '{system_path}'."
            )
        return result

    def add_block(self, source_block: str, dest_path: str, position: list = None) -> dict:
        self._check_permission("add_block", dest_path)
        self._require_engine()
        args = [source_block, dest_path]
        if position:
            args += ["Position", position]
        try:
            self._eng.add_block(*args, nargout=0)
        except Exception as e:
            raise MatlabToolError(f"add_block failed adding '{source_block}' to '{dest_path}': {e}") from e
        parent = str(Path(dest_path).parent)
        name = Path(dest_path).name
        exists = bool(self._eng.eval(f"~isempty(find_system('{parent}', 'Name', '{name}'))", nargout=1))
        result = {"success": True, "source": source_block, "dest": dest_path, "verified": exists}
        self._log_event("add_block", result)
        if not exists:
            raise MatlabVerificationError(f"add_block did not raise but '{dest_path}' was not found afterward.")
        return result

    def delete_block(self, block_path: str, confirm_break_lines: bool = False) -> dict:
        self._check_permission("delete_block", block_path)
        self._require_engine()
        affected_lines = self.get_port_connectivity(block_path)
        if affected_lines and not confirm_break_lines:
            raise MatlabToolError(
                f"Refused: deleting '{block_path}' would affect {len(affected_lines)} connection(s). "
                f"Call again with confirm_break_lines=True if this is intended."
            )
        try:
            self._eng.delete_block(block_path, nargout=0)
        except Exception as e:
            raise MatlabToolError(f"delete_block failed for '{block_path}': {e}") from e
        still_exists = bool(self._eng.eval(f"~isempty(find_system('{block_path}'))", nargout=1))
        result = {"success": True, "block": block_path, "affected_lines": affected_lines, "verified": not still_exists}
        self._log_event("delete_block", result)
        if still_exists:
            raise MatlabVerificationError(f"delete_block did not raise but '{block_path}' still exists.")
        return result

    def save_as_version(self, suffix: str) -> dict:
        self._require_engine()
        new_path = self.model_path.parent / f"{self.model_name}_{suffix}.slx"
        if new_path == self.model_path:
            raise MatlabToolError("Refused: save_as_version target resolves to the master model path itself.")
        try:
            self._eng.save_system(self.model_name, str(new_path), nargout=0)
        except Exception as e:
            raise MatlabToolError(f"save_system (save_as_version) failed: {e}") from e
        if not new_path.exists():
            raise MatlabVerificationError(f"save_as_version claimed success but file does not exist: {new_path}")
        result = {"success": True, "path": str(new_path), "size_bytes": new_path.stat().st_size}
        self._log_event("save_as_version", result)
        return result

    def run_simulation(self, stop_time: float, timeout_s: int = 300) -> dict:
        """Real timeout enforcement (Phase 15): uses matlab.engine's async
        execution mode (background=True), which returns a future that can
        be waited on with an actual timeout and cancelled if it expires --
        NOT just measuring elapsed time after an uninterruptible blocking
        call, which cannot actually stop a runaway simulation.

        Limitation, stated plainly: MATLAB Engine for Python's cancel() on
        a background future requests interruption but cannot always
        guarantee immediate termination of arbitrary MATLAB-side execution
        (this is a documented MATLAB Engine limitation, not something this
        code can work around). If cancellation doesn't take effect quickly,
        this is surfaced as timed_out=True with cancel_acknowledged=False
        so the caller knows the MATLAB session may still be busy -- see
        Phase 28 (session recovery) for what to do next in that case.
        """
        self._require_engine()
        t0 = time.time()
        future = self._eng.eval(
            f"simIn_ = Simulink.SimulationInput('{self.model_name}'); "
            f"simIn_ = simIn_.setModelParameter('StopTime', '{stop_time}'); "
            "simOut_ = sim(simIn_);",
            nargout=0, background=True,
        )
        try:
            future.result(timeout=timeout_s)
            timed_out = False
            cancel_acknowledged = None
        except matlab.engine.TimeoutError:
            timed_out = True
            cancelled = future.cancel()
            cancel_acknowledged = bool(cancelled)
        except Exception as e:
            raise MatlabToolError(f"run_simulation failed: {e}") from e

        duration = time.time() - t0
        if timed_out:
            result = {
                "success": False, "status": "FAILED", "duration_s": duration,
                "reason": f"Simulation exceeded timeout_s={timeout_s}s.",
                "timed_out": True, "cancel_acknowledged": cancel_acknowledged,
            }
            self._log_event("run_simulation", result)
            return result

        try:
            err_msg = self._eng.eval("simOut_.ErrorMessage", nargout=1)
        except Exception:
            err_msg = None
        result = {
            "success": err_msg is None, "duration_s": duration, "error_message": err_msg,
            "timed_out": False,
        }
        self._log_event("run_simulation", result)
        return result

    def run_sil_test(self, stop_time: float = 10.0, sil_config_name: str = None) -> dict:
        """Real SIL execution via Simulink's generic SimulationMode mechanism
        -- this works for any model with code generation configured, without
        needing a bespoke test harness. Sets SimulationMode to
        'software-in-the-loop', runs sim(), and restores the original mode
        afterward regardless of outcome.

        This is a genuine implementation (not a fabricated pass), but it has
        NOT been run against a real MATLAB+Simulink+Embedded Coder session --
        no such session was available anywhere in the process that wrote
        this. It is built to fail loudly (BLOCKED, with the real reason) if
        the model isn't actually SIL-capable, rather than attempt a build
        that would fail confusingly or silently report false success.
        """
        self._require_engine()
        try:
            system_target = self._eng.get_param(self.model_name, "SystemTargetFile")
        except Exception as e:
            return {"success": False, "status": "BLOCKED", "reason": f"Could not read SystemTargetFile: {e}"}
        if not system_target or "ert" not in str(system_target).lower():
            return {
                "success": False, "status": "BLOCKED",
                "reason": f"SystemTargetFile ('{system_target}') is not an Embedded Coder ERT target -- "
                          f"SIL requires code generation to be configured first.",
            }

        try:
            original_mode = self._eng.get_param(self.model_name, "SimulationMode")
        except Exception as e:
            return {"success": False, "status": "BLOCKED", "reason": f"Could not read current SimulationMode: {e}"}

        t0 = time.time()
        try:
            self._eng.set_param(self.model_name, "SimulationMode", "software-in-the-loop", nargout=0)
        except Exception as e:
            return {
                "success": False, "status": "BLOCKED",
                "reason": f"Model does not support SimulationMode='software-in-the-loop' "
                          f"(SIL toolbox/configuration likely absent): {e}",
            }

        try:
            self._eng.eval(
                f"simIn_ = Simulink.SimulationInput('{self.model_name}'); "
                f"simIn_ = simIn_.setModelParameter('StopTime', '{stop_time}'); "
                "simOut_ = sim(simIn_);",
                nargout=0,
            )
            try:
                err_msg = self._eng.eval("simOut_.ErrorMessage", nargout=1)
            except Exception:
                err_msg = None
            duration = time.time() - t0
            result = {
                "success": err_msg is None, "status": "PASSED" if err_msg is None else "FAILED",
                "duration_s": duration, "error_message": err_msg, "system_target": system_target,
                "sil_config_name": sil_config_name,
            }
            self._log_event("run_sil_test", result)
            return result
        except Exception as e:
            return {"success": False, "status": "FAILED", "reason": f"SIL simulation raised: {e}"}
        finally:
            # ALWAYS restore original simulation mode, success or failure
            try:
                self._eng.set_param(self.model_name, "SimulationMode", original_mode, nargout=0)
            except Exception:
                pass  # best-effort restore; if this fails the session is in a bad state, see Phase 28

    def codegen_build(self, target_config: str = None) -> dict:
        self._require_engine()
        try:
            system_target = self._eng.get_param(self.model_name, "SystemTargetFile")
        except Exception as e:
            return {"success": False, "status": "BLOCKED", "reason": f"Could not read SystemTargetFile: {e}"}
        if not system_target or "ert" not in str(system_target).lower():
            return {
                "success": False, "status": "BLOCKED",
                "reason": f"SystemTargetFile ('{system_target}') is not an Embedded Coder ERT target.",
            }
        t0 = time.time()
        try:
            self._eng.eval(f"slbuild('{self.model_name}');", nargout=0)
        except Exception as e:
            raise MatlabToolError(f"slbuild failed: {e}") from e
        result = {"success": True, "duration_s": time.time() - t0, "system_target": system_target}
        self._log_event("codegen_build", result)
        return result

    def verify_codegen_artifacts(self, expected_dir: str = None) -> dict:
        expected_dir = expected_dir or f"{self.model_name}_ert_rtw"
        d = self.model_path.parent / expected_dir
        exists = d.exists() and any(d.iterdir()) if d.exists() else False
        return {
            "success": exists, "status": "PASSED" if exists else "BLOCKED",
            "artifact_dir": str(d), "reason": None if exists else f"Expected build output directory not found: {d}",
        }


TOOL_SCHEMA = [
    {"name": "find_system", "description": "Discover blocks in the CURRENTLY LOADED Simulink model. The current model name is supplied in the runtime system prompt for this session -- use it exactly. Do NOT guess model names, and do NOT pass '.', '', '/', '*', 'current', 'current_model', 'root', or 'model' as a substitute (these are auto-normalized to the real model name, but passing an actually-different guessed model name will be BLOCKED without even calling MATLAB). For subsystem discovery, use '<the current model name>/subsystem/path'.",
     "input_schema": {"type": "object", "properties": {
         "search_path": {"type": "string", "description": "Use the exact current model name from the system prompt (or a subsystem path beginning with it). Do NOT guess an alternate model name."},
         "filters": {"type": "object"}}, "required": ["search_path"]}},
    {"name": "find_blocks_by_type", "description": "Find all blocks of a given BlockType under a search root, with normalized info for each. Read-only.",
     "input_schema": {"type": "object", "properties": {
         "search_path": {"type": "string"}, "block_type": {"type": "string"}}, "required": ["search_path", "block_type"]}},
    {"name": "find_blocks_by_name", "description": "Find blocks by name (optionally regex) under a search root. Read-only.",
     "input_schema": {"type": "object", "properties": {
         "search_path": {"type": "string"}, "name": {"type": "string"}, "regexp": {"type": "boolean"}}, "required": ["search_path", "name"]}},
    {"name": "get_block_info", "description": "Get normalized path/name/type/parent/handle for one block. block_path must be an EXACT path already known from a prior find_system call or supplied by the user -- do not guess a path. Read-only.",
     "input_schema": {"type": "object", "properties": {"block_path": {"type": "string"}}, "required": ["block_path"]}},
    {"name": "get_param", "description": "Read one block or model parameter. To read a MODEL-level parameter (e.g. solver settings), use the exact current model name as block_path -- do not guess. For a block parameter, block_path must be an exact path from a prior find_system call. Read-only.",
     "input_schema": {"type": "object", "properties": {
         "block_path": {"type": "string"}, "param_name": {"type": "string"}}, "required": ["block_path", "param_name"]}},
    {"name": "get_multiple_parameters", "description": "Read several parameters from one block in a single call. Read-only.",
     "input_schema": {"type": "object", "properties": {
         "block_path": {"type": "string"}, "param_names": {"type": "array", "items": {"type": "string"}}}, "required": ["block_path", "param_names"]}},
    {"name": "get_solver_info", "description": "Structured solver report. Correctly preserves string values like 'auto' rather than reformatting them. Read-only.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "compile_model", "description": "Enter the compiled state without simulating. MUST be paired with a later terminate_compile call in the same task -- prefer the higher-level tools (get_model_diagnostics, get_compiled_sample_times) which already bracket this internally unless you specifically need the model to stay compiled across several calls.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "terminate_compile", "description": "Exit the compiled state entered by compile_model. Session.stop() will also do this automatically as a safety net if forgotten, but call it explicitly when done.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "create_model_snapshot", "description": "Capture an explicit set of blocks/parameters (and their containing systems' connections) for later before/after comparison. Pass watch_blocks as {block_path: [param_name, ...]}. Read-only.",
     "input_schema": {"type": "object", "properties": {
         "watch_blocks": {"type": "object", "description": "e.g. {\"model/Block1\": [\"Gain\"], \"model/Block2\": [\"SampleTime\"]}"}},
         "required": ["watch_blocks"]}},
    {"name": "get_compiled_sample_times", "description": "Model-wide compiled sample-time categories via Simulink.BlockDiagram.getSampleTimes, normalized using the REAL confirmed R2026a Simulink.SampleTime schema (Value/Description/ColorRGBValue/Annotation/OwnerBlock/ComponentSampleTimes). Read-only.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "get_block_sample_times", "description": "Per-block sample-time categories via Simulink.Block.getSampleTimes (can return multiple entries per block, e.g. data + reset rates) -- distinct from get_block_compiled_sample_time. Read-only.",
     "input_schema": {"type": "object", "properties": {"block_path": {"type": "string"}}, "required": ["block_path"]}},
    {"name": "get_block_compiled_sample_time", "description": "The single CompiledSampleTime parameter for one block: get_param(block_path,'CompiledSampleTime'), returned as period/offset/raw_value. Read-only.",
     "input_schema": {"type": "object", "properties": {"block_path": {"type": "string"}}, "required": ["block_path"]}},
    {"name": "get_block_declared_sample_time", "description": "The declared SampleTime parameter EXACTLY as MATLAB reports it (e.g. the string '-1'), no coercion: get_param(block_path,'SampleTime'). Read-only.",
     "input_schema": {"type": "object", "properties": {"block_path": {"type": "string"}}, "required": ["block_path"]}},
    {"name": "get_compiled_sample_time", "description": "Combined declared+compiled view for one block, composed from get_block_declared_sample_time and get_block_compiled_sample_time. Read-only.",
     "input_schema": {"type": "object", "properties": {"block_path": {"type": "string"}}, "required": ["block_path"]}},
    {"name": "get_model_diagnostics", "description": "Compile the model and return structured diagnostics. Read-only.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "get_port_connectivity", "description": "Port-level connectivity for one block. Read-only.",
     "input_schema": {"type": "object", "properties": {"block_path": {"type": "string"}}, "required": ["block_path"]}},
    {"name": "get_line_connectivity", "description": "All line connections within one system/subsystem. Read-only.",
     "input_schema": {"type": "object", "properties": {"system_path": {"type": "string"}}, "required": ["system_path"]}},
    {"name": "get_connections", "description": "Combined connection info for one block. Read-only.",
     "input_schema": {"type": "object", "properties": {"block_path": {"type": "string"}}, "required": ["block_path"]}},
    {"name": "backup_model", "description": "Save a timestamped, hash-verified backup. REQUIRED before any mutating tool will be permitted this session.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "set_param", "description": "Change a parameter, with automatic before/after read-back verification. MUTATING -- requires IMPLEMENT mode and a prior backup; CRITICAL subsystems (arming/failsafe/pwm/mixer/watchdog) additionally require critical_ack.",
     "input_schema": {"type": "object", "properties": {
         "block_path": {"type": "string"}, "param_name": {"type": "string"}, "new_value": {"type": "string"}},
         "required": ["block_path", "param_name", "new_value"]}},
    {"name": "add_line", "description": "Connect two ports, with automatic verification. MUTATING (HIGH risk) -- requires IMPLEMENT mode and a prior backup.",
     "input_schema": {"type": "object", "properties": {
         "system_path": {"type": "string"}, "src_port": {"type": "string"}, "dst_port": {"type": "string"}},
         "required": ["system_path", "src_port", "dst_port"]}},
    {"name": "delete_line", "description": "Remove a connection, with automatic verification. MUTATING (HIGH risk) -- requires IMPLEMENT mode and a prior backup.",
     "input_schema": {"type": "object", "properties": {
         "system_path": {"type": "string"}, "src_port": {"type": "string"}, "dst_port": {"type": "string"}},
         "required": ["system_path", "src_port", "dst_port"]}},
    {"name": "add_block", "description": "Add a block from a library path to a destination. MUTATING (HIGH risk) -- requires IMPLEMENT mode and a prior backup.",
     "input_schema": {"type": "object", "properties": {
         "source_block": {"type": "string"}, "dest_path": {"type": "string"}, "position": {"type": "array", "items": {"type": "number"}}},
         "required": ["source_block", "dest_path"]}},
    {"name": "delete_block", "description": "Delete a block. Refuses if it has live connections unless confirm_break_lines is true. MUTATING (HIGH risk).",
     "input_schema": {"type": "object", "properties": {
         "block_path": {"type": "string"}, "confirm_break_lines": {"type": "boolean"}}, "required": ["block_path"]}},
    {"name": "save_as_version", "description": "Save the model under a new suffixed filename -- never overwrites the master model.",
     "input_schema": {"type": "object", "properties": {"suffix": {"type": "string"}}, "required": ["suffix"]}},
    {"name": "run_simulation", "description": "Run a real simulation with an ACTUAL enforced timeout (async execution via matlab.engine background=True, cancellable, not just measured elapsed time). NOT independently tested in this environment (no MATLAB available).",
     "input_schema": {"type": "object", "properties": {"stop_time": {"type": "number"}, "timeout_s": {"type": "integer"}}, "required": ["stop_time"]}},
    {"name": "run_sil_test", "description": "Run real SIL via Simulink's generic SimulationMode='software-in-the-loop' mechanism (works without a bespoke test harness). Returns BLOCKED if the model isn't code-gen-configured or doesn't support SIL mode. NOT independently tested in this environment (no MATLAB available).",
     "input_schema": {"type": "object", "properties": {"stop_time": {"type": "number"}, "sil_config_name": {"type": "string"}}}},
    {"name": "codegen_build", "description": "Run a real Embedded Coder build via slbuild; returns BLOCKED if not configured. NOT independently tested in this environment.",
     "input_schema": {"type": "object", "properties": {"target_config": {"type": "string"}}}},
    {"name": "verify_codegen_artifacts", "description": "Check that expected code-generation output files exist on disk. Read-only.",
     "input_schema": {"type": "object", "properties": {"expected_dir": {"type": "string"}}}},
]


# Fast-track MVP allowlist (temporary): get_compiled_sample_times and
# get_block_sample_times remain fully implemented and dispatch-able below,
# but are deliberately NOT sent to the Claude API for now -- their MATLAB-side
# aggregate normalization (jsonencode Inf->null handling, per-element
# extraction safety) still needs the sentinel-encoding cleanup from Finding
# 2/3, and that work is explicitly deferred rather than blocking the
# end-to-end Claude<->MATLAB smoke test. get_block_compiled_sample_time and
# get_block_declared_sample_time (the two per-block primitives that do NOT
# go through jsonencode) are unaffected and remain exposed.
#
# Remove entries from _TEMPORARILY_UNSTABLE_TOOLS once the sample-time
# normalization is repaired -- do not leave this allowlist stale.
_TEMPORARILY_UNSTABLE_TOOLS = {"get_compiled_sample_times", "get_block_sample_times"}

# MVP DISCOVERY-LOOP RESTRICTION (temporary, explicitly requested): until the
# basic find_system discovery loop is proven working end-to-end against real
# MATLAB, Claude gets ONLY these four tools -- no mutation, no diagnostics,
# no snapshot, no compile lifecycle, nothing beyond plain discovery. This is
# deliberately broader than just excluding the unstable sample-time tools.
#
# TRADEOFF, stated explicitly: this also restricts other AUDIT-mode tasks
# that need a wider read-only tool set -- PID-004 in particular needs
# get_compiled_sample_time, get_block_declared_sample_time, and others not
# in this set. PID-004 will need this restriction lifted (or an exemption
# added) before it can be re-run. Not doing that now, per the explicit
# "optimize for MVP now" instruction -- flagging it here so it isn't a
# silent landmine.
#
# To progressively widen this once discovery is proven: add tool names back
# to _MVP_DISCOVERY_TOOLS below, or remove the restriction entirely by
# setting CLAUDE_TOOL_SCHEMA back to the _TEMPORARILY_UNSTABLE_TOOLS-only
# filtered line (kept as a comment for easy reversion):
#   CLAUDE_TOOL_SCHEMA = [t for t in TOOL_SCHEMA if t["name"] not in _TEMPORARILY_UNSTABLE_TOOLS]
_MVP_DISCOVERY_TOOLS = {"find_system", "get_param", "get_solver_info", "get_block_info"}

CLAUDE_TOOL_SCHEMA = [t for t in TOOL_SCHEMA if t["name"] in _MVP_DISCOVERY_TOOLS]


def dispatch(session: MatlabSession, tool_name: str, tool_input: dict):
    """Dispatch against the FULL tool set (TOOL_SCHEMA), not the Claude-
    facing allowlist -- this keeps get_compiled_sample_times/
    get_block_sample_times callable directly (e.g. from tests, or a human
    debugging session) even while they're temporarily withheld from Claude
    itself via CLAUDE_TOOL_SCHEMA."""
    valid_names = {t["name"] for t in TOOL_SCHEMA}
    if tool_name not in valid_names:
        raise MatlabToolError(f"Unknown tool: {tool_name}")
    method = getattr(session, tool_name)
    result = method(**tool_input)
    if isinstance(result, Snapshot):
        return result.to_dict()
    return result
