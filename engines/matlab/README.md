# Aerora Dynamics — MATLAB/Simulink ↔ Claude API Engineering Agent

A safety-gated automation framework connecting a live MATLAB Engine session to Claude via
tool use, for the Aerora flight-controller engineering workflow.

```
CLAUDE API → PYTHON ORCHESTRATOR → MATLAB ENGINE FOR PYTHON → MATLAB R2026a → SIMULINK
```

## Honest status, upfront

| Category | Status |
|---|---|
| Python-side permission/logging/verification logic | **IMPLEMENTED, TESTED** (58/58 mocked unit tests pass) |
| Discovery, parameter, connection, solver, diagnostics tools | **IMPLEMENTED**, TESTED WITH MOCKS, **NOT TESTED WITH REAL MATLAB** |
| Compiled sample-time engine (adaptive introspection) | **IMPLEMENTED**, TESTED WITH MOCKS, **NOT TESTED WITH REAL MATLAB** — this is the one piece most worth running against a real session first, see below |
| Snapshot/expected-vs-actual comparison engine | **IMPLEMENTED, TESTED** (pure Python logic, no MATLAB dependency) |
| Backup with hash verification | **IMPLEMENTED**, TESTED WITH MOCKS, **NOT TESTED WITH REAL MATLAB** |
| set_param/add_line/delete_line/add_block/delete_block with verification | **IMPLEMENTED**, TESTED WITH MOCKS, **NOT TESTED WITH REAL MATLAB** |
| replace_block / copy_block | **NOT IMPLEMENTED** — would need per-library parameter mapping that can't be designed correctly without a real session |
| run_simulation | **IMPLEMENTED** against documented `sim()`/`SimulationInput` APIs, **NOT TESTED**, no MATLAB available to test against |
| run_sil_test | **INTERFACE ONLY** — checks for SIL configuration and returns BLOCKED if absent; the actual SIL-harness invocation raises `NotImplementedError` deliberately, since no test harness exists yet to invoke |
| codegen_build | **IMPLEMENTED** against `slbuild`, checks for an ERT target first, **NOT TESTED** |
| Task registry with structured evidence | **IMPLEMENTED, TESTED** |
| Autonomous queue with dependency ordering + halt-on-failure | **IMPLEMENTED, TESTED** (logic only — running an actual queue against real MATLAB is untested) |
| Execution-mode enforcement (AUDIT tasks can't mutate) | **IMPLEMENTED, TESTED** — mutating tools are structurally absent from the API request for AUDIT/VERIFY-mode tasks, not just discouraged |
| Central risk-level permission policy | **IMPLEMENTED, TESTED** |
| Real MATLAB integration test suite | **WRITTEN, NOT RUN** — no MATLAB available in the environment that produced this; will SKIP unless `MATLAB_AVAILABLE=true` |

**No MATLAB session was available anywhere in the process that built this.** Every claim above about MATLAB-facing code is "correctly implemented against documented APIs," not "confirmed working." Run the real integration suite (see below) before trusting any of it on a model that matters.

## Setup

1. MATLAB with Simulink, valid license, R2026a per the project's stated target (though nothing here is hard-coded to a specific release beyond the adaptive sample-time introspection, which is written to *discover* your release's actual behavior rather than assume it).
2. ```
   pip install -r requirements.txt
   ```
   If `matlabengine` doesn't match your MATLAB version: `cd "<matlabroot>/extern/engines/python" && python setup.py install`
3. ```
   export ANTHROPIC_API_KEY="sk-ant-..."
   export AERORA_MODEL_PATH="/path/to/motor_test_1_.slx"
   ```
   (Or pass `--model-path` on the command line instead — see `config.py` for every environment variable and its default.)
4. ```
   python -m pytest tests/ -v
   ```
   All 58 tests should pass. This validates the Python-side logic only.

## Verifying against real MATLAB — do this before anything else

**Step 1 — confirm the sample-time introspection by hand:**
```matlab
load_system('motor_test_1_')
matlab_helpers/introspect_sample_times('motor_test_1_')
```
Compare the printed `properties`/`fieldnames` against the `field_variants` list in `matlab_tools.py`'s `get_compiled_sample_times`. If your R2026a release doesn't match any of the three variants already tried, the Python method will raise `MatlabCompileError` with the *same* introspection data attached — add the matching variant to the list and re-run.

**Step 2 — run the real integration suite** against a throwaway model (never your master flight-controller file):
```
MATLAB_AVAILABLE=true THROWAWAY_MODEL_PATH=/path/to/disposable_test_model.slx \
  python -m pytest tests/integration/ -v
```

**Step 3 — run PID-004**, the dedicated read-only timing audit:
```
python orchestrator.py pid004 --model-path /path/to/motor_test_1_.slx
```
This never offers mutating tools to Claude at all (mode="AUDIT") — not just instructed not to use them, structurally unable to request them.

## Usage

**Single task:**
```
python orchestrator.py run "..." --model-path ./model.slx --mode AUDIT
python orchestrator.py run "..." --model-path ./model.slx --implement
python orchestrator.py run "..." --model-path ./model.slx --implement --critical-ack
```
`--critical-ack` is required in addition to `--implement` for any mutation targeting a subsystem whose path contains `arming`, `failsafe`, `pwm`, `mixer`, or `watchdog` (case-insensitive) — see `permissions.py`'s `CRITICAL_SUBSYSTEM_MARKERS`.

**Autonomous queue:**
```
python orchestrator.py queue example_tasks.json --model-path ./model.slx --implement
```
Halts immediately on the first non-PASSED task. Evidence is written to `./evidence/<TASK_ID>/` for every task, PASSED or not.

## Safety model

Nothing here weakened from the original scaffold; everything below is enforced in Python, not just instructed to Claude:

- **Default is READ_ONLY.** Every mutating tool checks `mode == "IMPLEMENT"` via the central `permissions.py` policy, not a scattered per-method check.
- **Backup is mandatory and verified** — `backup_model()` checks the file exists, is non-zero size, and records a SHA-256 hash. A mutation cannot proceed without `_backed_up_this_session` being true.
- **CRITICAL subsystems need an extra, separate flag** (`--critical-ack` / `session.set_critical_ack(True)`) beyond ordinary IMPLEMENT+backup — arming, failsafe, PWM, mixer, and watchdog paths are escalated automatically regardless of which tool touches them.
- **Every mutation self-verifies** — `set_param` reads the parameter back and raises `MatlabVerificationError` if it doesn't match, rather than trusting that "no exception" means "succeeded." Same pattern for `add_line`/`delete_line`/`add_block`/`delete_block`.
- **AUDIT/VERIFY-mode tasks never see mutating tool definitions** — enforced by `_tool_schema_for_mode()` filtering `TOOL_SCHEMA` before the API call, not by a system-prompt instruction Claude could theoretically disregard.
- **Task closure requires structured evidence** — `close_task()` refuses a bare "PASSED at timestamp" string-shaped claim; it wants an `EvidencePackage`'s `to_closure_evidence()` output, which itself refuses to exist if no changes or diagnostics were actually recorded.
- **The queue halts on first failure or block** — never proceeds to a dependent task from a non-PASSED state.
- **Retries never re-execute a confirmed mutation** — the retry decorator is applied only to read-only/session-lifecycle calls and only catches `matlab.engine.EngineError` (transport-level), not general exceptions that might indicate MATLAB already did something.
- **`get_solver_info` never reformats string values** — `FixedStep='auto'` stays the literal string `'auto'`; there's a regression test (`test_fixed_step_auto_stays_literal_string`) guarding specifically against the ASCII-code-formatting bug this phase's spec called out.

## Known limitations, stated plainly

- **`replace_block`/`copy_block` are not implemented.** Structural mutation coverage is `add_block`/`delete_block` only.
- **`run_sil_test`'s actual harness invocation is not implemented** — it correctly detects and reports the absence of SIL configuration, then raises `NotImplementedError` rather than guessing at a harness call. Define your actual SIL test-harness structure before this can do more.
- **Diagnostics only return a warning *count*, not individual message text** — `Simulink.Diagnostic.getModelWarnings` is called and counted; per-message extraction is noted as a TODO in `_collect_diagnostics_while_compiled`'s docstring.
- **No cost/token accounting** on the Claude side beyond turn-count and wall-clock timeouts (`AERORA_MAX_TOOL_TURNS`, `AERORA_TASK_TIMEOUT_S`, `AERORA_SESSION_TIMEOUT_S` in `config.py`).
- **Single MATLAB session per process** — no concurrency handling.
- **The adaptive sample-time introspection tries three known-plausible field-name variants** and surfaces real MATLAB introspection data if none match — this is a genuine improvement over guessing, but "three educated guesses plus a clear failure mode" is not the same as "confirmed against R2026a." See "Verifying against real MATLAB" above.

## Release policy (Phase 41)

Three distinct states, never conflated:
- **WORKING** — passes the mocked test suite; no real MATLAB validation yet.
- **VERIFIED** — passes the real integration suite (`tests/integration/`) against a throwaway model.
- **RELEASE_CANDIDATE** — VERIFIED, plus a full run of a real task queue against an actual project model, with evidence reviewed by a human.

None of these three states, individually or together, mean "flight ready," "certified," or "hardware ready" — those are evidence categories entirely outside what software automation can establish, regardless of how many automated checks pass.

## Architecture map

```
config.py          -- environment-sourced configuration, no hardcoded paths, no API keys in source
exceptions.py       -- structured exception hierarchy (Session/Compile/Verification/Path/PermissionDenied)
permissions.py      -- central risk-level policy (LOW/MEDIUM/HIGH/CRITICAL), one place, not scattered
snapshot.py         -- before/after model-state capture and expected-vs-actual diffing
evidence.py         -- structured, non-fabricatable task evidence packages
matlab_tools.py     -- MatlabSession (all MATLAB-facing tools) + TOOL_SCHEMA + dispatch
task_registry.py    -- persisted task lifecycle (OPEN...CLOSED), dependency checking, evidence-gated closure
orchestrator.py     -- Claude tool-use loop, execution-mode enforcement, queue runner, PID-004 automation
matlab_helpers/     -- standalone .m scripts for manual verification independent of the Python bridge
example_tasks.json  -- AHRS-001 / ARM-002 / MODE-001, the three current P0 tasks with no open design dependency
tests/              -- MOCKED unit tests (58, all passing)
tests/integration/  -- REAL MATLAB tests (written, not run -- requires MATLAB_AVAILABLE=true)
```
