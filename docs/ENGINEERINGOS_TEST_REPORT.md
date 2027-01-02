# EngineeringOS test report

Date: 2027-01-02. Linux container, Python 3.13. The work is based on revision `cb11724` and was not committed at the time of the tests.

| Check | Result |
|---|---|
| Main tests before the work (`pytest`) | 126 passed |
| Main tests after the work | **163 passed**, 0 failed, run as three parallel parts (126 + 18 + 19) |
| KiCad engine tests | 1 passed |
| MATLAB engine tests (without MATLAB) | 114 passed, 6 skipped |
| Isaac scene tests (`test_step1_v2.py`, with usd-core 26.11, without Isaac Sim) | 7 passed |
| `scripts/validate_agent_pack.py` | Passed: 51 agents, 21 skills, 14 workflows, 9 gates |
| `node --check` on each web file; `compileall` | Passed |
| Wheel | Built; contains the new modules and the dashboard |
| Packaged app (PyInstaller on Linux) and `tools/smoke_test.py` | Built; "Packaged app works", through its MCP server |
| Browser run with Chromium | More than 20 dashboard actions, with the result read back from the API; no script errors; 1360 and 420 pixels wide |

The other tests in `engines/simulation/tests` need packages that CI does not install, and were not run. Windows builds and the installer were not tried. The repository has no linter or type checker configured.

## Recovery tests (`tests/test_engineering_recovery.py`)

| # | Case | Result |
|---|---|---|
| 1 | Restart during an active task | Passed |
| 2 | Worker crash | Passed |
| 3 | Duplicate event | Passed |
| 4 | Event out of order | Passed |
| 5 | Expired lease | Passed |
| 6 | The connector refuses before a change | Passed |
| 7 | The connector is lost when a change may have happened | Passed |
| 8 | Partial workflow failure | Passed |
| 9 | Agent crash | Passed |
| 10 | Database interruption | Passed |
| 11 | Stale artifact | Passed |
| 12 | Failed verification | Passed |
| 13 | Unauthorized tool call | Passed |
| 14 | Unauthorized approval | Passed |
| 15 | Release without evidence | Passed |

Case 6 uses an error answer from the tool. When a connection is lost, Aerora cannot know whether the change happened, so it always records `unknown`, also if nothing happened.

## What is simulated

**SIMULATED / MOCK INTEGRATION TEST:** `tests/test_engineering_execution.py` uses a local stand-in for the Claude model. Connector tests use `tests/fake_mcp.py` or stubs. No test called a real model, Fusion, KiCad, MATLAB, Ansys, OpenFOAM, ROS 2, Isaac Sim or hardware.

## Changed existing tests

Two tests in `tests/test_engineeringos.py` asked for a review of work that had never started. That is now refused, so they start the task first. One of them also checks the refusal. No test was removed or skipped.

## Defects found by these tests and fixed

- A job that was cancelled before its first step stayed "running".
- The CTO could change a task's baseline.
- A reviewer who later reported the work could still verify it.
- Work done by hand expired after five minutes, because a person sends no heartbeat.
