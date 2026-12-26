# AD-P24 Current Artifact Inventory

| Field | Value |
|---|---|
| Generated | 2026-10-07 (UTC) by the Aerora AD-P24 engineering agent |
| Platform build | 2026-10-08 (UTC): **v0.2 platform** added (Phase 2 Steps 2-5, training, evaluation, export, registry, Gazebo/ROS 2 planning, control plane, MCP v0.2) - see Section 3b. Built and tested OFFLINE / on mock AWS only; **nothing in v0.2 has run on the real worker yet** |
| Last re-verified | 2026-10-08 (UTC). Re-uploaded `AD-P24-AI.rar` is **byte-identical** to the 2026-10-07 snapshot (77/77 inventoried files match sha256). `tools/phase2/` overlay was **not yet applied** in that snapshot. Test suite re-run: **25/25 pass** (pxr 0.25.11, PowerShell 7.4.6), incl. one new fail-closed S3 test |
| Method | Read-only inspection of the repository snapshot `AD-P24-AI.rar` (branch `master`, HEAD `ca40dde`), the v2 handoff reports, the bootstrap reports, and the SSM command history in the repo |
| Snapshot cutoff | Newest file in the snapshot: 2026-09-29 16:26 (local). **Predates** the Phase 1 checkpoint (2026-09-30) and all Phase 2 Step 1 work |
| AWS access this session | **None** (2026-10-07 and 2026-10-08 cloud sessions: egress to `*.amazonaws.com` refused by session network policy). AWS/S3/worker rows below are REPORTED, not verified. `Invoke-ADP24Phase2Step1.ps1 -Mode Preflight` / `-Mode Capture` verify them and write evidence under `reports/phase2_step1/` |

Evidence legend: **VERIFIED-LOCAL** = file inspected and hashed in the snapshot. **REPORTED** = stated in handoff/bootstrap reports, not checked against AWS this session. **UNKNOWN** = no evidence either way.

## 1. Current phase status

| Item | Status | Evidence |
|---|---|---|
| Phase 1 baseline scene | COMPLETE (REPORTED) | Handoff; S3 checkpoint `adp24_phase1_20260930_095714`, 6849 bytes. Preflight verifies size vs manifest |
| Phase 2 Step 1 | **IN PROGRESS — blocked** | `Boost.Python.ArgumentError: Prim.CreateAttribute(Prim, str, str)` (setup report v2 §15). Reproduced offline on pxr 0.25.11. Fix tooling ready in `tools/phase2/`, not yet run on worker |
| Phase 2 Steps 2–5 | **BUILT, VERIFIED OFFLINE, NOT RUN ON WORKER** | Code + tests in v0.2 (Section 3b). Worker-side gate: validated publication only after Step 1 `_VALIDATED.json`; `--smoke` runs allowed meanwhile |
| Training / evaluation / TFLite export / registry | BUILT, VERIFIED OFFLINE (CPU TF 2.20) | Smoke models only; no real-data metrics exist |
| Gazebo + ROS 2 LiDAR planning | BUILT; planning logic VERIFIED IN KINEMATIC SIM (12 missions, 0 collisions); Gazebo/ROS run UNVERIFIED | `adp24.planning.sim_mission`, `simulation/gazebo/run_planning_mission.sh` |
| TensorFlow on worker | NOT READY (REPORTED) | Bootstrap 20260929_194453: `ModuleNotFoundError: No module named 'tensorflow'` |
| Production AI, sim-to-real, flight validation, regulatory | PENDING | No evidence exists; none claimed |

## 2. Findings that change how to proceed

| ID | Severity | Finding | Evidence | Action |
|---|---|---|---|---|
| F1 | Blocking | `phase2_step1_sensorized.py` is **not in the repo**. It exists only on the worker | `simulation/isaac/scripts/` contains only `adp24_scene.py` | `-Mode Capture` pulls the worker copy into the repo unmodified |
| F2 | High | Local `adp24_scene.py` is the **pre-fix** version: authors `/World/AD-P24` (invalid USD path) and calls `cube.CreateSize(1.0)`; prim names also differ from the checkpoint (`ChannelA/B` vs `PaintChannel_1/2`, `RGB_Camera` vs `RGBCamera`). The script that produced the Phase 1 checkpoint is not in the repo | Script lines 41, 92; handoff §12–13 | Capture saves the worker copy and flags the mismatch. Reconcile (human decision) before any bootstrap |
| F3 | High | `tools/bootstrap_adp24_realworld.ps1` copies the local `adp24_scene.py` **over the worker copy** on every run, reverting worker-side fixes. Its last run (20260929_194453) reproduced the hyphen failure and **uploaded an 11-byte invalid USD** to `simulation/runs/20260929_194453/` plus a manifest to `manifests/simulation/20260929_194453/`, without a validation gate | Bootstrap report lines: `USD_SIZE=11`, `SCENE_STATUS=FAILED_EMPTY_OR_INVALID_USD`, then `upload: ... adp24_phase1.usda` | Do not rerun bootstrap until F2 is reconciled. Treat those S3 objects as FAILED artifacts (Section 4). Gate the bootstrap upload on validation (follow-up) |
| F4 | High | **Kit exits 0 after a Python traceback.** `SCENE_RC=0` was logged with a traceback in the same run | Bootstrap 20260929_194453 | `validate_phase2_step1.py` is the gate; exit codes are informational only |
| F5 | High | S3 immutability is **convention only**: worker role has `s3:PutObject` on `bucket/*` (can overwrite `simulation/phase1/`), local profile has `s3:DeleteObject`; versioning status UNKNOWN | `infra/iam/AeroraADP24SimulationWorkerPolicy.json`, `AeroraADP24S3Policy.json` | Tooling refuses non-empty prefixes and `simulation/phase1/`. Recommend versioning + Object Lock or a deny on `simulation/phase1/*` (IAM/bucket change → human approval) |
| F6 | Medium (fixed 2026-10-08 in MCP v0.2) | MCP defects: `remote/run_simulation.sh` launches raw `kit/python/bin/python3` (not `python.sh`) and writes `"status":"completed"` unconditionally, so with F4 `simulation_run` reports success on failure; `aerora_status` checks `isaac-sim.sh` rather than `python.sh`; `server.py` error handler references `req` that can be unbound; bootstrap does not stage `remote/*.sh` to the worker | `remote/run_simulation.sh`, `aerora_mcp/server.py` | Capture reports whether `remote/*.sh` exist on worker. Fix in Phase 2 Step 5 (MCP integration), reusing the validator |
| F7 | Medium | Two MCP trees: `aerora_mcp/` (current) and `Aerora_ADP24_MCP_Implementation_v0.1/` (older, differs) | diff | Archive the older copy (human decision) |
| F8 | Medium | `simulation/gazebo/Dockerfile` targets **ROS 2 Jazzy**; worker baseline is Humble + Gazebo 6.18 (`ign`). Both Dockerfiles conflict with the no-Docker rule | File headers | Leave inactive; do not use |
| F9 | Low (fixed 2026-10-08) | `CLAUDE.md` drift: lists simulation as Gazebo + MATLAB/Simulink (no Isaac Sim), default Python 3.11 (Isaac runtime is 3.12.13) | File vs bootstrap report | Update after Step 1 passes |
| F10 | Low | `docs/` is empty: the 36-document engineering package lives outside the repo | Directory listing | Decide whether docs are versioned in-repo |
| F11 | Low | `cost-report.json` (Cost Explorer, Sept 1–14) is untracked billing data | File content | Do not commit; consider `.gitignore` |
| F13 | Medium (fixed 2026-10-08) | `remote_fix.sh` / `remote_capture.sh` treated an `aws s3 ls` **error** (stderr discarded) as "prefix empty", so a transient AccessDenied/network failure would bypass the immutability gate | Code review; regression test `test_fix_fails_closed_when_s3_prefix_not_listable` fails on the old script, passes on the new | Fixed: stderr captured, any list output or error aborts (`not listable`) |
| F14 | Expected next blocker | The validator requires **decoded sensor data on disk** (≥1 RGB, depth, LiDAR frame). Whether the worker's Step 1 script writes frames at all is UNKNOWN. If it only authors the USD, the run will FAIL_VALIDATION (V10–V12) after the CreateAttribute fix — correct behaviour per §37, and the next minimal patch is a frame-capture block, not a sensor redesign | Handoff §15 ("verify sensor objects and actual data frames") | Read `repro_traceback.txt` + script from Capture before Fix |
| F15 | High (MEASURED 2026-10-09, mitigation shipped) | `/opt/dlami/nvme` is **instance store** (nvme1n1) - erased on stop. Holds Isaac Sim (VERSION reports **6.1.0-rc.26**, a release candidate, not 6.1.0 final), caches, workspace incl. the Step 1 script (~40 GB). Root EBS 146 GB (55 GB used) holds ROS 2 Humble + Gazebo 6.18. TF venv absent | worker_inventory run adp24_worker_inventory_20261009_080047 (PASS) | v0.2.2: `backup_worker` (workspace tar) + `ISAAC_INSTALL=1` (tar stream, keeps exec bits/symlinks; v0.2.1 used `s3 sync`, which would NOT restore) + new `restore_isaac`; venv default moved to `/opt/adp24/venvs` (EBS). Never stop before both backups PASS |
| F16 | Info | Samples from the geometric backend use `simulator: adp24_geometric` (schema 1.1) and are rejected by schema-1.0 consumers by design; Isaac samples remain 1.0-valid | `docs/PHASE2_ARCHITECTURE.md` schema change log; test_generated_samples_match_schema | Train production models on `rgb_source: isaac_rtx` data |
| F17 | Medium | Model checks found during the build: BatchNorm momentum 0.99 left running stats unconverged in short runs (inference mIoU 0.04 vs 0.19 in training mode on the train split) -> momentum 0.9; QA near-duplicate check (8x8 aHash) flagged distinct plain walls as duplicates -> 16x16 quantised thumbnail signature | measured offline 2026-10-08 | Fixed; regression tests in tests/ |
| F18 | High (fixed v0.2.3) | First real Capture (20261009_193217) crashed locally after the worker finished: orchestrator read `RequestedDateTime`, which `ssm get-command-invocation` does not return; StrictMode made it fatal. Tests missed it because the fake AWS invented the field | Capture run log; Invoke-ADP24Phase2Step1.ps1 ~L321 | Null-safe field reads (`ExecutionStartDateTime`); both fake AWS mocks now mirror the real API; orchestrator test fails on the old script, passes on the new |
| F19 | High (fixed v0.2.3) | The Step 1 script reads its input from `isaac-cache/runs/adp24_phase1_20260930_095714/adp24_phase1.usda` on instance-store NVMe; not in the workspace backup -> lost on stop | Capture 20261009_193217 | `restore_isaac` now restores Isaac, workspace (if absent) and the Phase 1 input (size-checked vs manifest, read-only), each only if missing |
| F20 | Info | Capture 20261009_193217 reproduced CREATEATTRIBUTE_STR_TYPE at line 220 (`state_prim.CreateAttribute(name, usd_type)`, usd_type = "string", 6 calls); sensors were created before the failure; Kit exit code 0 despite the traceback (F4 confirmed again). Worker script sha256 64c0913c...4078 | reports/phase2_step1/capture_20261009_193217/ | Review createattr_proposed.diff, then Fix |
| F21 | **Critical** (FIXED v0.2.5: validator exits with real code via os._exit; remote_fix publishes only if exit 0 AND stdout PASS AND report PASS; Step 1 gate requires report PASS. S3 marker found already deleted 2026-10-13 - delete markers present, versioning on) | Fix run adp24_phase2_step1_20261009_200039 FAILED validation (V05 baseline prims, V07 no LiDAR prim under /World/AD_P24, V08 no semantic labels, V10-V12 no RGB/depth/LiDAR files) but published `simulation/phase2/step1/adp24_phase2_step1_20261009_200039/_VALIDATED.json`: the validator's SimulationApp fallback + `app.close()` forced exit code 0 and remote_fix.sh gated on the exit code | User's Claude Code session 2026-10-10 | (1) tools/phase2 fix (validator real exit code + remote_fix requires VALIDATION_STATUS=PASS) - in progress in the user's session; (2) v0.2.4: Step 1 gate (adp24ctl + adp24_task.sh) requires validation_report.json status PASS beside the marker and ignores quarantine prefixes; (3) move the false marker prefix to a quarantine prefix - destructive S3 change, needs explicit human approval (bucket versioning is enabled) |
| F22 | High (mitigated v0.3) | Every stop erased Isaac Sim (F15), so each session began with a ~15-20 min `restore_isaac`. v0.3 adds `persist_isaac`: Isaac, workspace, isaac-cache, evidence copied to `/opt/adp24/persist` on root EBS, NVMe paths symlinked, boot unit `adp24-relink.service`, relink at every task start. Free-space check before copying. UNVERIFIED on the worker until the first run | remote/adp24_task.sh, remote/adp24_relink.sh, tests/test_control_plane.py::test_persist_isaac_survives_stop | Run once: `persist_isaac WORKSPACE_BACKUP=...` |
| F23 | Blocking -> addressed v0.3 (UNVERIFIED until first worker run) | The patched worker Step 1 script failed V05/V07/V08/V10-V12. v0.3 adds a clean implementation (`phase2_step1_sensorized_v2.py`, task `step1`): flattened read-only Phase 1, LiDAR prim, UsdSemantics labels, typed metadata, Isaac RTX RGB/depth, analytic LiDAR (exact for Cube prims, OBB approximation otherwise - recorded per run). Publishes only with validator exit 0 + stdout PASS + report PASS + RGB backend isaac_rtx | tests/test_step1_v2.py, test_step1_v2_validates_but_never_publishes_test_pattern | `Run step1` |
| F24 | Info | Local Windows TF 2.16.1 + Keras 3.15.1 mismatch: TFLite conversion fails (`'NoneType' object is not callable`). Worker pins TF 2.20.0 (passes). Local only | user test output 2026-10-13 | Optional: `pip install tensorflow==2.20.0` locally |
| F25 | High (addressed v0.3, UNVERIFIED on the real worker until first run) | Worker had no idle-stop safeguard: a forgotten session billed GPU time indefinitely. v0.3 adds `remote/adp24_idle_watchdog.sh` (systemd timer, every 5 min) that stops the worker (never terminates) after `IDLE_MIN` idle minutes or a hard `MAX_UPTIME_H` cap, unless a `keepalive` is active; "busy" = adp24 task / Step 1 tool / Isaac Sim / SSM session running or GPU util >= `GPU_BUSY_PCT`. Install is gated on verifying `instanceInitiatedShutdownBehavior == "stop"` (refuses on `terminate` or unreadable) so it can never accidentally destroy the instance. `adp24ctl.cost_report()` / MCP `adp24_cost report` gives uptime-based spend estimate, EBS/S3 size, recent auto-stops and Cost-Explorer month-to-date (if permitted) | tests/test_autostop_watchdog.py (5/5 pass), tests/test_control_plane.py::test_autostop_requires_verified_stop_behaviour, test_cost_report | One time: `install_autostop IDLE_MIN=30 MAX_UPTIME_H=24` (MCP `adp24_cost install_autostop`); for long unattended jobs run `keepalive HOURS=N` first |
| F26 | **Critical** (fixed v0.3.1) | Real-session incident 2026-10-26/27: `aerora_mcp/server.py`'s stdio loop handled one JSON-RPC request fully before reading the next line - so a non-detached `adp24_run_task` call (`persist_isaac`, `step1`: not detached by default in `TASKS`) blocked the process for however long SSM polling took. Every other call issued meanwhile (`aws_artifacts`, a second `persist_isaac`, the `step1` launch itself) silently queued behind it and was reported by Claude Code as timed out after ~30 min, even though the underlying task had already finished and passed in S3. Consequence: `install_autostop` was never confirmed installed, and the worker ran ~300 h (~$758 at $2.52/h) before being caught and stopped manually. Fix: `adp24_run_task` now always detaches when called over MCP (`aerora_mcp/server.py::_dispatch`, independent of the CLI's own per-task default), and the server dispatches each request on its own thread (`main()`/`_handle_and_reply`) so one slow or queued call can never block another | tests/test_control_plane.py::test_mcp_server_requests_run_concurrently, test_mcp_run_task_defaults_to_detached_even_when_cli_doesnt | None - automatic from v0.3.1. Still always confirm a task's real outcome from S3 (`adp24_task_status` or the task log), never from whether the MCP call itself returned |
| F27 | Medium (fixed v0.3.3) | Real-session incident 2026-10-27: a Claude Code session tried `adp24_run_task(task="install_autostop")` directly instead of the dedicated `adp24_cost install_autostop` action. `adp24_run_task` does not itself verify `instanceInitiatedShutdownBehavior` - only `adp24ctl.autostop()` does, right before it sets the worker-only `CONFIRMED_STOP_BEHAVIOR=stop` param. No actual risk materialized because the worker-side `install_autostop` handler independently refuses without that param (`ABORTED_SHUTDOWN_BEHAVIOR_NOT_VERIFIED`), but it cost a wasted round trip and confusion before the session found the correct path. Fix: `run_task()` now refuses the `install_autostop` task outright unless called internally by `autostop()`, with a message naming the correct path; `install_autostop` is also removed from the task enum `adp24_run_task` exposes over MCP, so an agent is steered to `adp24_cost` by the tool schema itself | tests/test_control_plane.py::test_autostop_requires_verified_stop_behaviour (extended) | None - automatic from v0.3.3 |
| F28 | Blocking (fixed v0.3.4) | **First real Isaac RTX worker run (2026-10-27, run adp24_step1_20261027_081653), confirming `IsaacCapture` (F23 marked UNVERIFIED) was broken on real hardware.** `IsaacCapture.open()` warmed up with raw `app.update()` ticks only, which never drives the Replicator annotator graph (only `orchestrator.step()` does), so the first real `frame()` call hit a GPU-readback race: the rgb annotator returned an empty `(0,)` array and `capture.py:69` raised, aborting before any RGB/depth/LiDAR frame was written (validator V10/V11/V12/V15 FAIL). Fix: warm up through real `orchestrator.step()` calls (not just `app.update()`) in `open()`, and retry up to 5 real orchestrator steps in `frame()` before raising - never fabricated data, only genuine renderer output | adp24/step1/capture.py (no offline test possible without a GPU/Isaac runtime - this is exactly why F23 was marked UNVERIFIED) | **Still UNVERIFIED until the next real worker run of `step1`** |
| F29 | Blocking (fixed v0.3.4) | Same real run: V05 (Phase 1 baseline prims preserved) FAILed. Read the actual baseline off S3 (`simulation/phase1/adp24_phase1_20260930_095714/adp24_phase1.usda`, plain text, no PaintSystem Xform) and confirmed the real nozzle is `/World/AD_P24/Nozzle`, not `/World/AD_P24/PaintSystem/Nozzle` as `DEFAULT_REQUIRED_PRIMS` and `adp24/step1/build.py::NOZZLE` both assumed - 15 of 16 required prims matched exactly, only the nozzle path was wrong. Also silently degraded the standoff-distance metadata: `build.py`'s `ref = NOZZLE if stage.GetPrimAtPath(NOZZLE) else VEHICLE` fallback was firing every time, so `adp24:surface:standoff_m` was computed from the vehicle origin instead of the actual nozzle tip. Two unrelated, unused draft generators (`bootstrap_adp24_sim_phase1.ps1`, `simulation/isaac/scripts/adp24_scene.py`) use yet another, hyphenated `/World/AD-P24/PaintSystem/...` naming that matches neither the real baseline nor the fixed code - left alone (not part of the live Step 1 path; flagged here for future cleanup, not touched since they're draft/unused and touching Phase 1 generation needs its own review). Fix: `NOZZLE`/`LABEL_RULES` in build.py, `DEFAULT_REQUIRED_PRIMS` in validate_phase2_step1.py, and both test fixtures (`tests/fixtures/phase1_like.py`, `tools/phase2/tests/fixtures/fake_phase2_step1_sensorized.py`) now use the bare `/World/AD_P24/Nozzle` path | tests/test_step1_v2.py, tools/phase2/tests/test_validate_phase2_step1.py (17/17 pass after the fix) | **Still UNVERIFIED until the next real worker run of `step1`** |
| F31 | Blocking (fixed in code; **UNVERIFIED until the next real worker run of `step1`**) | The Step 1 run after F28-F30 failed V10 (blank RGB) and V12 (no LiDAR points). Cause: the Phase 1 baseline scene itself. The ground was a 30 m cube reaching z = +14.95 m with the drone inside it, position and scale were in the wrong order (wall at 10-15 m, tank inside the body), the drone stood on the wall's own line, and the camera looked straight down with no focal length | Same ray caster offline: baseline 0 returns, `adp24_phase1_r2` over 5,000 | New scene `simulation/isaac/scenes/adp24_phase1_r2/`, generated from the untouched baseline by `tools/phase1/make_scene_r2.py`, shipped in the release and checked by sha256 before Isaac starts. Task `step1` uses it. Step 2 and the datasets are unchanged: they already replace the wall and ground and hide the vehicle. Open: at the assumed camera mount, motor 1 and its propeller cover about 26% of the picture |
| F30 | Blocking (fixed v0.3.5; **CONFIRMED PASS on the real worker, run `adp24_setup_training_env_20261103_082754` retry, `GPU_OK` on TF 2.20.0**) | Real `setup_training_env` run aborted: the worker's system Python 3.10 ships without `ensurepip` unless `python3.10-venv` is installed, so `python3 -m venv "$VENV"` failed partway, leaving a half-built venv (`bin/python` present, `bin/pip` absent). The task's existence check only tested for `bin/python`, so a rerun treated the broken venv as valid and failed again at `pip install`. Fix in `remote/adp24_task.sh`'s `setup_training_env` step: (1) if `python3 -c 'import ensurepip'` fails, install `python3.X-venv` via apt (lands on the root EBS, survives stops) or fail `FAIL_APT_VENV`; (2) only count the venv as existing if `bin/pip` is also present - otherwise delete and recreate it, failing `FAIL_VENV` if that recreation itself fails. Diagnosed and fixed live on the worker by the user's Claude Code session (not this dev sandbox); synced in here afterward so the next package build doesn't silently revert it | `bash -n` syntax check; `python -m pytest -m "not slow"` (70 passed, 3 deselected) - no dedicated unit test for the apt/venv-repair branch itself, since it needs a worker with a stripped-down system Python to exercise | None - automatic from v0.3.5. If `FAIL_APT_VENV` ever appears, the worker's apt sources may be unreachable; retry or check network before assuming a code issue |
| F12 | Info | `git status` shows many `M` entries caused by CRLF/stat noise; only `.gitignore` and `simulation/isaac/README.md` have real content changes. Bootstrap reports are staged but uncommitted | `git diff --ignore-cr-at-eol` | Added `.gitattributes` (LF for worker scripts) |

## 3. Local artifacts (VERIFIED-LOCAL, snapshot + this session's additions)

Classes: A SOURCE · B CONFIGURATION · C DOCUMENTATION · D SIMULATION · E VALIDATION · F DATASET · G AWS · H MCP · I LOGS · J IMMUTABLE BASELINE · K FAILED/DEBUG · L GENERATED TEMPORARY.
No class D, F or J artifact exists locally: all simulation outputs and the Phase 1 baseline live on the worker/S3.
Not listed: `.git/` (157 entries) and `.venv/aerora-mcp/` (4,244 entries, gitignored Windows venv). This file is not listed in its own table.

| Path | Class | Bytes | sha256 (12) | Git | Status | Authoritative source | Safe to modify | Immutable | Note |
|---|---|---|---|---|---|---|---|---|---|
| `.gitattributes` | B CONFIGURATION | 182 | `521362dd1f05` | untracked | NEW: LF endings for worker scripts | repo | yes | no |  |
| `.gitignore` | B CONFIGURATION | 652 | `70c50593809f` | tracked, modified | uncommitted: Isaac artifact ignores; `*.log` ignored | repo | yes | no |  |
| `.mcp.json` | H MCP | 720 | `2873be158e1f` | untracked | untracked | repo | yes | no |  |
| `Aerora_ADP24_MCP_Implementation_v0.1/README.md` | H MCP (superseded) | 1052 | `c582fa8addeb` | untracked | older copy; differs from aerora_mcp/ | aerora_mcp/ | archive | no | Two MCP trees |
| `Aerora_ADP24_MCP_Implementation_v0.1/aerora_mcp/__init__.py` | H MCP (superseded) | 61 | `6f35fcffae0d` | untracked | older copy; differs from aerora_mcp/ | aerora_mcp/ | archive | no | Two MCP trees |
| `Aerora_ADP24_MCP_Implementation_v0.1/aerora_mcp/aws.py` | H MCP (superseded) | 1835 | `49fb391ef052` | untracked | older copy; differs from aerora_mcp/ | aerora_mcp/ | archive | no | Two MCP trees |
| `Aerora_ADP24_MCP_Implementation_v0.1/aerora_mcp/config.py` | H MCP (superseded) | 619 | `573e2cc973cf` | untracked | older copy; differs from aerora_mcp/ | aerora_mcp/ | archive | no | Two MCP trees |
| `Aerora_ADP24_MCP_Implementation_v0.1/aerora_mcp/schemas/run.schema.json` | H MCP (superseded) | 277 | `1e1a59016cd2` | untracked | older copy; differs from aerora_mcp/ | aerora_mcp/ | archive | no | Two MCP trees |
| `Aerora_ADP24_MCP_Implementation_v0.1/aerora_mcp/server.py` | H MCP (superseded) | 5709 | `00c0d4e7c067` | untracked | older copy; differs from aerora_mcp/ | aerora_mcp/ | archive | no | Two MCP trees |
| `Aerora_ADP24_MCP_Implementation_v0.1/aerora_mcp/tools/__init__.py` | H MCP (superseded) | 0 | `e3b0c44298fc` | untracked | older copy; differs from aerora_mcp/ | aerora_mcp/ | archive | no | Two MCP trees |
| `Aerora_ADP24_MCP_Implementation_v0.1/remote/evaluate.sh` | H MCP (superseded) | 588 | `0531a63ad24b` | untracked | older copy; differs from aerora_mcp/ | aerora_mcp/ | archive | no | Two MCP trees |
| `Aerora_ADP24_MCP_Implementation_v0.1/remote/generate_synthetic.sh` | H MCP (superseded) | 1126 | `824cfeb9220d` | untracked | older copy; differs from aerora_mcp/ | aerora_mcp/ | archive | no | Two MCP trees |
| `Aerora_ADP24_MCP_Implementation_v0.1/remote/run_simulation.sh` | H MCP (superseded) | 1022 | `1a24ff7fb075` | untracked | older copy; differs from aerora_mcp/ | aerora_mcp/ | archive | no | Two MCP trees |
| `Aerora_ADP24_MCP_Implementation_v0.1/remote/train_smoke.sh` | H MCP (superseded) | 766 | `698c07009bcf` | untracked | older copy; differs from aerora_mcp/ | aerora_mcp/ | archive | no | Two MCP trees |
| `Aerora_ADP24_MCP_Implementation_v0.1/tools/install_aerora_stack.ps1` | H MCP (superseded) | 3241 | `56eaea6d8f33` | untracked | older copy; differs from aerora_mcp/ | aerora_mcp/ | archive | no | Two MCP trees |
| `CLAUDE.md` | C DOCUMENTATION | 4860 | `d2a2d9a1de58` | tracked | drift: Gazebo+MATLAB only; Python 3.11 vs Isaac 3.12.13 | repo | yes | no |  |
| `adp24-ssm-policy.json` | G AWS | 654 | `39e1f2bf8c82` | untracked | untracked; SendCommand scoped to worker | live IAM | human approval | no |  |
| `aerora_mcp/__init__.py` | H MCP | 61 | `6f35fcffae0d` | untracked | untracked; see F6 | repo | yes | no | Active MCP |
| `aerora_mcp/__pycache__/__init__.cpython-312.pyc` | L GENERATED TEMPORARY | 215 | `3c24cea9b63d` | untracked | gitignored | - | yes | no |  |
| `aerora_mcp/__pycache__/aws.cpython-312.pyc` | L GENERATED TEMPORARY | 4239 | `f6d06271c4f8` | untracked | gitignored | - | yes | no |  |
| `aerora_mcp/__pycache__/config.cpython-312.pyc` | L GENERATED TEMPORARY | 1320 | `6badb06c2cfe` | untracked | gitignored | - | yes | no |  |
| `aerora_mcp/__pycache__/server.cpython-312.pyc` | L GENERATED TEMPORARY | 7165 | `a596db94ec02` | untracked | gitignored | - | yes | no |  |
| `aerora_mcp/aws.py` | H MCP | 2966 | `7b083e26b49d` | untracked | untracked; see F6 | repo | yes | no | Active MCP |
| `aerora_mcp/config.py` | H MCP | 681 | `0e0986dc0f60` | untracked | untracked; see F6 | repo | yes | no | Active MCP |
| `aerora_mcp/run_aerora_mcp.cmd` | H MCP | 118 | `e29595285cc5` | untracked | untracked; see F6 | repo | yes | no | Active MCP |
| `aerora_mcp/schemas/run.schema.json` | H MCP | 277 | `1e1a59016cd2` | untracked | untracked; see F6 | repo | yes | no | Active MCP |
| `aerora_mcp/server.py` | H MCP | 6553 | `1114a7ba6a11` | untracked | untracked; see F6 | repo | yes | no | Active MCP |
| `aerora_mcp/tools/__init__.py` | H MCP | 0 | `e3b0c44298fc` | untracked | untracked; see F6 | repo | yes | no | Active MCP |
| `bootstrap_adp24_sim_phase1.ps1` | G AWS (automation) | 9372 | `17e6ad47bf56` | untracked | superseded | repo | archive | no |  |
| `configs/project.yaml` | B CONFIGURATION | 896 | `58ca32d51211` | tracked | matches handoff §29 (CRLF-only diff) | repo | with change record | no | Safety flags |
| `cost-report.json` | I LOGS (billing) | 83330 | `d8a7b90feeb4` | untracked | Cost Explorer Sept 1-14; untracked | AWS | - | - | Do NOT commit |
| `deploy_adp24_phase1_safe.ps1` | G AWS (automation) | 5155 | `6f60f8dc96b1` | untracked | superseded | repo | archive | no |  |
| `deploy_adp24_phase1_to_aws.ps1` | G AWS (automation) | 4974 | `d7908672292b` | untracked | superseded | repo | archive | no |  |
| `ec2-quotas.json` | L GENERATED TEMPORARY | 0 | `e3b0c44298fc` | untracked | 0 bytes | - | yes | no |  |
| `infra/iam/AeroraADP24CloudWatchPolicy.json` | G AWS | 794 | `a8f004df43c3` | tracked | policy sources (CRLF-only diffs) | live IAM | human approval | no |  |
| `infra/iam/AeroraADP24ComputeInspectionPolicy.json` | G AWS | 1444 | `943e44d45b02` | untracked | policy sources (CRLF-only diffs) | live IAM | human approval | no |  |
| `infra/iam/AeroraADP24EC2InspectionPolicy.json` | G AWS | 1014 | `6e4b0f27fb96` | tracked | policy sources (CRLF-only diffs) | live IAM | human approval | no |  |
| `infra/iam/AeroraADP24ECRPolicy.json` | G AWS | 1023 | `11c0b557e94c` | tracked | policy sources (CRLF-only diffs) | live IAM | human approval | no |  |
| `infra/iam/AeroraADP24GPUQuotaRequestPolicy.json` | G AWS | 788 | `518813625240` | tracked | policy sources (CRLF-only diffs) | live IAM | human approval | no |  |
| `infra/iam/AeroraADP24S3Policy.json` | G AWS | 872 | `aac46af80714` | tracked | policy sources (CRLF-only diffs) | live IAM | human approval | no |  |
| `infra/iam/AeroraADP24ServiceQuotaInspectionPolicy.json` | G AWS | 501 | `4e186e181006` | tracked | policy sources (CRLF-only diffs) | live IAM | human approval | no |  |
| `infra/iam/AeroraADP24SimulationWorkerPolicy.json` | G AWS | 2926 | `34c81bffb65f` | tracked | policy sources (CRLF-only diffs) | live IAM | human approval | no |  |
| `infra/iam/ec2-trust-policy.json` | G AWS | 190 | `2db637773718` | untracked | policy sources (CRLF-only diffs) | live IAM | human approval | no |  |
| `infra/iam/s3-encryption.json` | G AWS | 151 | `737ad2b7ef04` | tracked | policy sources (CRLF-only diffs) | live IAM | human approval | no |  |
| `remote/evaluate.sh` | H MCP | 588 | `0531a63ad24b` | untracked | untracked; see F6 | repo | yes | no | Worker presence UNKNOWN |
| `remote/generate_synthetic.sh` | H MCP | 1126 | `824cfeb9220d` | untracked | untracked; see F6 | repo | yes | no | Worker presence UNKNOWN |
| `remote/run_simulation.sh` | H MCP | 1022 | `1a24ff7fb075` | untracked | untracked; see F6 | repo | yes | no | Worker presence UNKNOWN |
| `remote/train_smoke.sh` | H MCP | 766 | `698c07009bcf` | untracked | untracked; see F6 | repo | yes | no | Worker presence UNKNOWN |
| `reports/bootstrap/bootstrap_20260929_143023.txt` | E VALIDATION | 4296 | `7956d9f76cae` | tracked, modified | all 4 runs FINAL STATUS Failed; staged | S3 reports/bootstrap/ | no (evidence) | yes |  |
| `reports/bootstrap/bootstrap_20260929_151832.txt` | E VALIDATION | 4380 | `ab6ed7f5aaae` | tracked, modified | all 4 runs FINAL STATUS Failed; staged | S3 reports/bootstrap/ | no (evidence) | yes |  |
| `reports/bootstrap/bootstrap_20260929_162511.txt` | E VALIDATION | 4283 | `46046ec7261d` | tracked, modified | all 4 runs FINAL STATUS Failed; staged | S3 reports/bootstrap/ | no (evidence) | yes |  |
| `reports/bootstrap/bootstrap_20260929_194453.txt` | E VALIDATION | 16362 | `fff082cfe544` | tracked, modified | all 4 runs FINAL STATUS Failed; staged | S3 reports/bootstrap/ | no (evidence) | yes |  |
| `simulation/aws/README.md` | B CONFIGURATION | 364 | `820c90574b5d` | tracked | matches handoff baseline (targets/placeholders) | repo | with change record | no |  |
| `simulation/aws/runbook.md` | B CONFIGURATION | 576 | `5419c5f4acde` | tracked | matches handoff baseline (targets/placeholders) | repo | with change record | no |  |
| `simulation/common/config/adp24_digital_twin.yaml` | B CONFIGURATION | 1229 | `702a04cf125a` | untracked | matches handoff baseline (targets/placeholders) | repo | with change record | no |  |
| `simulation/common/scenarios/industrial_wall_smoke.yaml` | B CONFIGURATION | 511 | `1f5aafd2defd` | tracked | matches handoff baseline (targets/placeholders) | repo | with change record | no |  |
| `simulation/common/schemas/dataset_manifest.schema.json` | B CONFIGURATION | 471 | `668df7852611` | tracked | matches handoff baseline (targets/placeholders) | repo | with change record | no |  |
| `simulation/configs/adp24_simulation.yaml` | B CONFIGURATION | 1003 | `3590e43709d0` | tracked | matches handoff baseline (targets/placeholders) | repo | with change record | no |  |
| `simulation/gazebo/Dockerfile` | A SOURCE (inactive) | 699 | `de956f0b8907` | tracked | ROS 2 Jazzy base; baseline is Humble | repo | human decision | no | Do not use |
| `simulation/gazebo/README.md` | B CONFIGURATION | 340 | `1fc532ea16be` | tracked | matches handoff baseline (targets/placeholders) | repo | with change record | no |  |
| `simulation/isaac/Dockerfile` | A SOURCE (inactive) | 574 | `0925fb2f3ca7` | tracked | conflicts with no-Docker rule | repo | human decision | no | Do not use |
| `simulation/isaac/README.md` | C DOCUMENTATION | 762 | `b285bc42dfce` | tracked, modified | uncommitted edit | repo | yes | no |  |
| `simulation/isaac/scripts/adp24_scene.py` | A SOURCE | 5463 | `545f2f50617f` | untracked | STALE pre-fix (`/World/AD-P24`, `CreateSize`) | WORKER copy | after reconciliation | no | Not the script behind Phase 1 checkpoint |
| `ssm-clean-diagnostic.json` | K FAILED/DEBUG | 938 | `b0d67cc509b6` | untracked | Phase 1 debug SSM payloads, Sept 23-29 | - | no (evidence) | yes |  |
| `ssm-diagnostic.json` | K FAILED/DEBUG | 961 | `52080162b1e2` | untracked | Phase 1 debug SSM payloads, Sept 23-29 | - | no (evidence) | yes |  |
| `ssm-inspect.json` | K FAILED/DEBUG | 1035 | `0d263f524d07` | untracked | Phase 1 debug SSM payloads, Sept 23-29 | - | no (evidence) | yes |  |
| `ssm-locate-phase1.json` | K FAILED/DEBUG | 890 | `2009f77dddbf` | untracked | Phase 1 debug SSM payloads, Sept 23-29 | - | no (evidence) | yes |  |
| `ssm-patch-scene.json` | K FAILED/DEBUG | 390 | `7549276a7943` | untracked | Phase 1 debug SSM payloads, Sept 23-29 | - | no (evidence) | yes |  |
| `ssm-phase1-api-result.json` | K FAILED/DEBUG | 48 | `181fe4c0c8bb` | untracked | Phase 1 debug SSM payloads, Sept 23-29 | - | no (evidence) | yes |  |
| `ssm-phase1-api.json` | K FAILED/DEBUG | 869 | `da8b9f220674` | untracked | Phase 1 debug SSM payloads, Sept 23-29 | - | no (evidence) | yes |  |
| `ssm-phase1-deep-inspect.json` | K FAILED/DEBUG | 1038 | `783f8fa70cfc` | untracked | Phase 1 debug SSM payloads, Sept 23-29 | - | no (evidence) | yes |  |
| `ssm-phase1-final-check.json` | K FAILED/DEBUG | 748 | `6b8aaeb30120` | untracked | Phase 1 debug SSM payloads, Sept 23-29 | - | no (evidence) | yes |  |
| `ssm-phase1-python-check.json` | K FAILED/DEBUG | 591 | `42ecbdc68356` | untracked | Phase 1 debug SSM payloads, Sept 23-29 | - | no (evidence) | yes |  |
| `ssm-phase1-targeted.json` | K FAILED/DEBUG | 697 | `1c33a5d64215` | untracked | Phase 1 debug SSM payloads, Sept 23-29 | - | no (evidence) | yes |  |
| `ssm-read-result.json` | K FAILED/DEBUG | 474 | `8a9dcd9ff53f` | untracked | Phase 1 debug SSM payloads, Sept 23-29 | - | no (evidence) | yes |  |
| `ssm-run-fixed-scene.json` | K FAILED/DEBUG | 886 | `b5a1d11b5ae6` | untracked | Phase 1 debug SSM payloads, Sept 23-29 | - | no (evidence) | yes |  |
| `ssm-run-scene.json` | K FAILED/DEBUG | 837 | `45edfd1c0695` | untracked | Phase 1 debug SSM payloads, Sept 23-29 | - | no (evidence) | yes |  |
| `tools/bootstrap_adp24_realworld.ps1` | G AWS (automation) | 29048 | `02557405e557` | untracked | HAZARD F3 | repo | after review | no | Do not rerun until reconciled |
| `tools/phase2/Invoke-ADP24Phase2Step1.ps1` | A SOURCE | 27113 | `7db9013ba125` | untracked | NEW; tested offline; NOT yet run on real worker | repo | yes | no | Step 1 patch/validate/orchestrate |
| `tools/phase2/README.md` | A SOURCE | 4504 | `a2699319ef8b` | untracked | NEW; tested offline; NOT yet run on real worker | repo | yes | no | Step 1 patch/validate/orchestrate |
| `tools/phase2/patch_createattribute.py` | A SOURCE | 15859 | `4ac2b4d5ad00` | untracked | NEW; tested offline; NOT yet run on real worker | repo | yes | no | Step 1 patch/validate/orchestrate |
| `tools/phase2/SETUP_GUIDE.md` | C DOCUMENTATION | 8791 | `f3c83db219a2` | untracked | NEW 2026-10-08: operator step-by-step guide | repo | yes | no | Read before first run |
| `tools/phase2/remote_capture.sh` | A SOURCE | 8137 | `721201c895a2` | untracked | 2026-10-08: S3 gate now fail-closed; tested offline; NOT yet run on real worker | repo | yes | no | Step 1 patch/validate/orchestrate |
| `tools/phase2/remote_fix.sh` | A SOURCE | 8222 | `755937fa1a42` | untracked | 2026-10-08: S3 gate now fail-closed; tested offline; NOT yet run on real worker | repo | yes | no | Step 1 patch/validate/orchestrate |
| `tools/phase2/tests/fixtures/fake_phase2_step1_sensorized.py` | A SOURCE (test) | 4818 | `4099a4f2e790` | untracked | NEW; 25/25 pass on mock worker | repo | yes | no | Test doubles only; never produce data |
| `tools/phase2/tests/mock/fake_aws.py` | A SOURCE (test) | 6108 | `549206607115` | untracked | NEW; 25/25 pass on mock worker | repo | yes | no | Test doubles only; never produce data |
| `tools/phase2/tests/test_orchestrator_pwsh.py` | A SOURCE (test) | 7200 | `180535ffe396` | untracked | NEW; 25/25 pass on mock worker | repo | yes | no | Test doubles only; never produce data |
| `tools/phase2/tests/test_patch_createattribute.py` | A SOURCE (test) | 9177 | `559ff4987a63` | untracked | NEW; 25/25 pass on mock worker | repo | yes | no | Test doubles only; never produce data |
| `tools/phase2/tests/test_remote_scripts_e2e.py` | A SOURCE (test) | 10593 | `10144d3921a3` | untracked | NEW; 25/25 pass on mock worker | repo | yes | no | Test doubles only; never produce data |
| `tools/phase2/tests/test_validate_phase2_step1.py` | A SOURCE (test) | 5842 | `ba2501e4003d` | untracked | NEW; 25/25 pass on mock worker | repo | yes | no | Test doubles only; never produce data |
| `tools/phase2/validate_phase2_step1.py` | A SOURCE | 32961 | `cf1ca8010e88` | untracked | NEW; tested offline; NOT yet run on real worker | repo | yes | no | Step 1 patch/validate/orchestrate |

## 3b. v0.2 platform artifacts (added 2026-10-08)

Statuses: VERIFIED OFFLINE = executed by the test suite (pytest: 54 tests incl. slow, all pass; 25 of them are the Step 1 tooling tests) on Linux with pxr 0.25.11 / TF 2.20 CPU
and/or end-to-end on a mock AWS; UNVERIFIED = depends on Isaac Sim / Gazebo / ROS / GPU on the worker and has never run there.
Section 3 rows for `tools/phase2/*` hashes are superseded by the rows below where modified.

| Path | Class | Bytes | sha256 (12) | Git | Status |
|---|---|---|---|---|---|
| `adp24/__init__.py` | A SOURCE | 910 | `e4a3ce50a2ff` | untracked | VERIFIED OFFLINE |
| `adp24/classes.py` | A SOURCE | 1564 | `03a162418abe` | untracked | VERIFIED OFFLINE |
| `adp24/cloud/__init__.py` | A SOURCE | 0 | `e3b0c44298fc` | untracked | VERIFIED OFFLINE |
| `adp24/cloud/fetch_dataset.py` | A SOURCE | 2388 | `5fb7af7cab2c` | untracked | VERIFIED OFFLINE |
| `adp24/config.py` | A SOURCE | 3768 | `78b4ad83fd8d` | untracked | VERIFIED OFFLINE |
| `adp24/dataset/__init__.py` | A SOURCE | 0 | `e3b0c44298fc` | untracked | VERIFIED OFFLINE |
| `adp24/dataset/build.py` | A SOURCE | 8178 | `d074ee1d290a` | untracked | VERIFIED OFFLINE |
| `adp24/metrics.py` | A SOURCE | 4483 | `8d97b2201152` | untracked | VERIFIED OFFLINE |
| `adp24/pipeline/__init__.py` | A SOURCE | 0 | `e3b0c44298fc` | untracked | VERIFIED OFFLINE |
| `adp24/pipeline/run.py` | A SOURCE | 5960 | `8d0086ee3c7c` | untracked | VERIFIED OFFLINE |
| `adp24/planning/__init__.py` | A SOURCE | 0 | `e3b0c44298fc` | untracked | VERIFIED OFFLINE |
| `adp24/planning/core.py` | A SOURCE | 22802 | `01d4fc3b9e10` | untracked | VERIFIED OFFLINE |
| `adp24/planning/gazebo_eval.py` | A SOURCE | 6027 | `0a2cd4741e50` | untracked | VERIFIED OFFLINE |
| `adp24/planning/sim_mission.py` | A SOURCE | 6904 | `c2ee5998eaa9` | untracked | VERIFIED OFFLINE |
| `adp24/pxr_env.py` | A SOURCE | 1148 | `5d24059dfb56` | untracked | VERIFIED OFFLINE |
| `adp24/qa/__init__.py` | A SOURCE | 0 | `e3b0c44298fc` | untracked | VERIFIED OFFLINE |
| `adp24/qa/preview.py` | A SOURCE | 2332 | `e20f2bdc3105` | untracked | VERIFIED OFFLINE |
| `adp24/qa/qa.py` | A SOURCE | 15872 | `a4358dbd02ee` | untracked | VERIFIED OFFLINE |
| `adp24/render/__init__.py` | A SOURCE | 0 | `e3b0c44298fc` | untracked | VERIFIED OFFLINE |
| `adp24/render/geometric.py` | A SOURCE | 6916 | `9ae006502dff` | untracked | VERIFIED OFFLINE |
| `adp24/render/isaac_rgb.py` | A SOURCE | 5136 | `8da34f36b83e` | untracked | UNVERIFIED (needs worker; QA Q14 decides) |
| `adp24/sample/__init__.py` | A SOURCE | 0 | `e3b0c44298fc` | untracked | VERIFIED OFFLINE |
| `adp24/sample/generate.py` | A SOURCE | 10156 | `161b399337c5` | untracked | VERIFIED OFFLINE |
| `adp24/sample/png.py` | A SOURCE | 4178 | `f13c543e68e8` | untracked | VERIFIED OFFLINE |
| `adp24/sample/writer.py` | A SOURCE | 3431 | `f069a3f8212a` | untracked | VERIFIED OFFLINE |
| `adp24/scene/__init__.py` | A SOURCE | 0 | `e3b0c44298fc` | untracked | VERIFIED OFFLINE |
| `adp24/scene/catalog.py` | A SOURCE | 3545 | `4a8d4d1613a1` | untracked | VERIFIED OFFLINE |
| `adp24/scene/randomize.py` | A SOURCE | 16158 | `0a7211f1dc21` | untracked | VERIFIED OFFLINE |
| `adp24/scene/sdf_writer.py` | A SOURCE | 5988 | `a682d8aa515f` | untracked | VERIFIED OFFLINE |
| `adp24/scene/spec.py` | A SOURCE | 7193 | `c5f15d9fc145` | untracked | VERIFIED OFFLINE |
| `adp24/scene/usd_writer.py` | A SOURCE | 13979 | `1ed3a29c8011` | untracked | VERIFIED OFFLINE |
| `adp24/sensors/__init__.py` | A SOURCE | 0 | `e3b0c44298fc` | untracked | VERIFIED OFFLINE |
| `adp24/sensors/models.py` | A SOURCE | 5483 | `2b1ecd8b3a3a` | untracked | VERIFIED OFFLINE |
| `adp24/sensors/raycast.py` | A SOURCE | 8081 | `b2abdd3c6d7a` | untracked | VERIFIED OFFLINE |
| `adp24/surface.py` | A SOURCE | 2960 | `3cd2f4ca510b` | untracked | VERIFIED OFFLINE |
| `configs/phase2/environment.yaml` | B CONFIGURATION | 1586 | `9637ada0588f` | untracked | VERIFIED OFFLINE |
| `configs/phase2/generation.yaml` | B CONFIGURATION | 722 | `e886247652e2` | untracked | VERIFIED OFFLINE |
| `configs/phase2/planning.yaml` | B CONFIGURATION | 1610 | `7d2d32a8a67b` | untracked | VERIFIED OFFLINE |
| `configs/phase2/qa.yaml` | B CONFIGURATION | 968 | `17cf08206758` | untracked | VERIFIED OFFLINE |
| `configs/phase2/sensors.yaml` | B CONFIGURATION | 699 | `23728b65db62` | untracked | VERIFIED OFFLINE |
| `configs/training/perception_multitask.yaml` | B CONFIGURATION | 1655 | `2c86f1392a11` | untracked | VERIFIED OFFLINE |
| `configs/training/smoke.yaml` | B CONFIGURATION | 310 | `a5240f2907ed` | untracked | VERIFIED OFFLINE |
| `deployment/__init__.py` | A SOURCE | 0 | `e3b0c44298fc` | untracked | VERIFIED OFFLINE |
| `deployment/export_tflite.py` | A SOURCE | 5785 | `3c7a655dad40` | untracked | VERIFIED OFFLINE |
| `docs/PHASE2_ARCHITECTURE.md` | C DOCUMENTATION | 8760 | `5406a8494a50` | untracked | VERIFIED OFFLINE |
| `docs/SETUP_GUIDE.md` | C DOCUMENTATION | 11357 | `dbd1d3c38970` | untracked | VERIFIED OFFLINE |
| `evaluation/__init__.py` | A SOURCE | 0 | `e3b0c44298fc` | untracked | VERIFIED OFFLINE |
| `evaluation/evaluate.py` | A SOURCE | 9378 | `cd1dbdb775f2` | untracked | VERIFIED OFFLINE |
| `pytest.ini` | B CONFIGURATION | 178 | `2ade59938930` | untracked | VERIFIED OFFLINE |
| `registry/model_registry.py` | A SOURCE / MLOps | 5622 | `952ab5ecb221` | untracked | VERIFIED OFFLINE |
| `registry/models.json` | A SOURCE / MLOps | 38 | `a8485ebe5f8c` | untracked | VERIFIED OFFLINE |
| `remote/LEGACY.md` | G AWS (worker task runner) | 480 | `d60e3eab9e0b` | untracked | VERIFIED OFFLINE |
| `remote/adp24_task.sh` | G AWS (worker task runner) | 16699 | `8cda0ba5a6e1` | untracked | VERIFIED OFFLINE |
| `ros2/adp24_planning/adp24_planning/__init__.py` | A SOURCE (ROS 2) | 0 | `e3b0c44298fc` | untracked | VERIFIED OFFLINE |
| `ros2/adp24_planning/adp24_planning/mission_node.py` | A SOURCE (ROS 2) | 8991 | `4e24175be1dc` | untracked | UNVERIFIED (compiled py3.10; needs ROS) |
| `ros2/adp24_planning/launch/adp24_mission.launch.py` | A SOURCE (ROS 2) | 1423 | `d7664eed66d7` | untracked | VERIFIED OFFLINE |
| `ros2/adp24_planning/package.xml` | A SOURCE (ROS 2) | 773 | `efe856c6b4e9` | untracked | VERIFIED OFFLINE |
| `ros2/adp24_planning/resource/adp24_planning` | A SOURCE (ROS 2) | 0 | `e3b0c44298fc` | untracked | VERIFIED OFFLINE |
| `ros2/adp24_planning/setup.cfg` | A SOURCE (ROS 2) | 97 | `f340d2b4fe92` | untracked | VERIFIED OFFLINE |
| `ros2/adp24_planning/setup.py` | A SOURCE (ROS 2) | 590 | `cd245d889dce` | untracked | VERIFIED OFFLINE |
| `simulation/common/schemas/dataset_sample.schema.json` | D SIMULATION (source) | 2441 | `98a0e32d94fb` | untracked | VERIFIED OFFLINE |
| `simulation/gazebo/models/adp24/model.config` | D SIMULATION (source) | 299 | `382131b9cfd3` | untracked | VERIFIED OFFLINE |
| `simulation/gazebo/models/adp24/model.sdf` | D SIMULATION (source) | 14707 | `3585b3532929` | untracked | GENERATED; ASSUMED parameters; UNVERIFIED in Gazebo |
| `simulation/gazebo/models/generate_adp24_model.py` | D SIMULATION (source) | 9186 | `9dc9e088ec6f` | untracked | VERIFIED OFFLINE |
| `simulation/gazebo/run_planning_mission.sh` | D SIMULATION (source) | 3501 | `999631b6b06a` | untracked | UNVERIFIED (needs worker) |
| `simulation/isaac/scripts/phase2_step2_environment.py` | D SIMULATION (source) | 2253 | `c939bb7fd094` | untracked | VERIFIED OFFLINE |
| `simulation/isaac/scripts/phase2_step3_generate.py` | D SIMULATION (source) | 2597 | `d0130423c36a` | untracked | UNVERIFIED (needs worker) |
| `tests/conftest.py` | A SOURCE (test) | 3179 | `c3f0fc0b527e` | untracked | VERIFIED OFFLINE |
| `tests/mock/fake_aws.py` | A SOURCE (test) | 6718 | `eb6e6834b062` | untracked | VERIFIED OFFLINE |
| `tests/test_control_plane.py` | A SOURCE (test) | 5162 | `76b038d8be6a` | untracked | VERIFIED OFFLINE |
| `tests/test_dataset_pipeline.py` | A SOURCE (test) | 5396 | `9f1a65bef54a` | untracked | VERIFIED OFFLINE |
| `tests/test_planning.py` | A SOURCE (test) | 3353 | `2da37bae9408` | untracked | VERIFIED OFFLINE |
| `tests/test_scene_and_sensors.py` | A SOURCE (test) | 6697 | `3b43d42ebbe1` | untracked | VERIFIED OFFLINE |
| `tests/test_training_eval_registry.py` | A SOURCE (test) | 4765 | `40fdf0b87d4f` | untracked | VERIFIED OFFLINE |
| `tools/adp24.ps1` | H MCP / control plane | 620 | `ada52d9bd6df` | untracked | VERIFIED OFFLINE |
| `tools/adp24ctl.py` | H MCP / control plane | 15443 | `e80332bf8045` | untracked | VERIFIED OFFLINE |
| `tools/phase2/SETUP_GUIDE.md` | H MCP / control plane | 8791 | `f3c83db219a2` | untracked | VERIFIED OFFLINE |
| `training/__init__.py` | A SOURCE | 0 | `e3b0c44298fc` | untracked | VERIFIED OFFLINE |
| `training/adp24_perception/__init__.py` | A SOURCE | 0 | `e3b0c44298fc` | untracked | VERIFIED OFFLINE |
| `training/adp24_perception/data.py` | A SOURCE | 5574 | `ceff1b6473c9` | untracked | VERIFIED OFFLINE |
| `training/adp24_perception/gpu_smoke.py` | A SOURCE | 1747 | `582665f38674` | untracked | UNVERIFIED on Blackwell GPU |
| `training/adp24_perception/losses.py` | A SOURCE | 1743 | `401353baeb1c` | untracked | VERIFIED OFFLINE |
| `training/adp24_perception/model.py` | A SOURCE | 5818 | `641ddb634897` | untracked | VERIFIED OFFLINE |
| `training/adp24_perception/train.py` | A SOURCE | 10451 | `a3a235f17514` | untracked | VERIFIED OFFLINE |
| `training/requirements-worker.txt` | A SOURCE | 363 | `23a4fa0762d9` | untracked | VERIFIED OFFLINE |
| `.gitignore` | (modified) | 768 | `aa53512e85c3` | tracked, modified | VERIFIED OFFLINE |
| `aerora_mcp/server.py` | (modified) | 5163 | `fd0693e78a16` | untracked, modified | VERIFIED OFFLINE |
| `tools/phase2/README.md` | (modified) | 4504 | `a2699319ef8b` | untracked, modified | VERIFIED OFFLINE |
| `tools/phase2/remote_capture.sh` | (modified) | 8137 | `721201c895a2` | untracked, modified | VERIFIED OFFLINE |
| `tools/phase2/remote_fix.sh` | (modified) | 8222 | `755937fa1a42` | untracked, modified | VERIFIED OFFLINE |
| `tools/phase2/tests/test_remote_scripts_e2e.py` | (modified) | 10593 | `10144d3921a3` | untracked, modified | VERIFIED OFFLINE |
| `CLAUDE.md` | (modified, F9) | 6175 | `2995e13c1e43` | tracked, modified | Isaac/Gazebo/Python runtimes + command-centre rules |

## 4. AWS / S3 artifacts (REPORTED unless noted)

Bucket `s3://aerora-adp24-273709947018-us-east-1` (us-east-1, account 273709947018) — authoritative store.

| Prefix / object | Class | Status | Validation | Phase | Safe to modify | Immutable | Evidence |
|---|---|---|---|---|---|---|---|
| `simulation/phase1/adp24_phase1_20260930_095714/adp24_phase1.usda` | J IMMUTABLE BASELINE | Phase 1 checkpoint, 6849 bytes, default prim `/World/AD_P24`, Isaac Sim 6.1.0 | validated: true (manifest) | Phase 1 | **No** | **Yes** (convention only, F5) | Handoff §12; verified by Preflight |
| `simulation/phase1/adp24_phase1_20260930_095714/manifest.json` | J IMMUTABLE BASELINE | Phase 1 manifest, `release_status: simulation_artifact_only` | — | Phase 1 | **No** | **Yes** | Handoff §I |
| `simulation/runs/20260929_194453/adp24_phase1.usda` | K FAILED/DEBUG | **11-byte invalid USD** from hyphen failure | FAILED (`SCENE_STATUS=FAILED_EMPTY_OR_INVALID_USD`) | Pre-Phase 1 | Keep as evidence; never consume | — | Bootstrap report |
| `manifests/simulation/20260929_194453/run_manifest.json` | K FAILED/DEBUG | Manifest of the failed run (`scene_exit_code: 20`, `usd_size_bytes: 11`) | FAILED | Pre-Phase 1 | Keep; never consume | — | Bootstrap report |
| `reports/bootstrap/20260929_194453/adp24_realworld_scene.log` | I LOGS | Failed-run scene log | — | Pre-Phase 1 | Keep | — | Bootstrap report |
| `automation/bootstrap/20260929_143023/` … `/20260929_194453/` (4 runs) | G AWS | Staged source + remote bootstrap scripts (stale `adp24_scene.py`) | — | Pre-Phase 1 | Keep | — | Bootstrap reports |
| `simulation/runs/` other runs, `manifests/simulation/` other entries | UNKNOWN | Earlier bootstrap runs may also have uploaded invalid USDs (upload is ungated) | UNKNOWN | — | — | — | Preflight writes `s3_simulation_listing.txt` |
| `simulation/phase2/step1/<run_id>/` | D SIMULATION (future) | Does not exist yet. Written only by `-Mode Fix` on validation PASS; `_VALIDATED.json` written last | — | Phase 2 Step 1 | No (new immutable prefix per run) | Yes | `tools/phase2/remote_fix.sh` |
| `reports/phase2_step1/<run_id>/` | E VALIDATION (future) | Failed Step 1 runs: logs, validation report, patch report. Never under `simulation/` | — | Phase 2 Step 1 | No | Yes | `remote_fix.sh` |
| `automation/phase2_step1/{tools,capture,runs}/` | G AWS / I LOGS (future) | Staged tooling, capture evidence, full remote logs (SSM stdout truncates at 24k chars) | — | Phase 2 Step 1 | No | Yes | Orchestrator |
| `automation/releases/<release_id>.tar.gz` | G AWS (future) | Immutable code releases shipped by adp24ctl | — | all | No | Yes | tools/adp24ctl.py |
| `automation/tasks/<run_id>/task.log` | I LOGS (future) | Authoritative task logs (final ADP24_TASK_STATUS line) | — | all | No | Yes | remote/adp24_task.sh |
| `simulation/phase2/step2/<run_id>/` | D SIMULATION (future, gated) | Randomized environments (USD/SDF/spec/catalog) | validation.json per scene | Step 2 | No | Yes | task step2 |
| `synthetic/{validated,rejected,previews,manifests}/…`, `validation/synthetic/<run>/` | F DATASET (future, gated) | Accepted samples, rejected samples (never deleted), previews, dataset versions, QA reports | QA Q01-Q16 | Steps 3-5 | No | Yes | task pipeline |
| `experiments/smoke/…` | L / F (future) | Smoke outputs; never training data | — | — | No | — | `--smoke` |
| `models/development/<run>/…` (+ `evaluation/`, `export/`) | MLOps (future) | Development models, evaluations, TFLite exports | evaluation_report.json | AI | No | Yes | tasks train/evaluate/export |
| `experiments/failure_mining/<run>/`, `experiments/gazebo/<run>/`, `reports/worker/<run>/`, `automation/worker_backup/<run>/` | (future) | Targeted overrides, Gazebo missions, worker inventories, worker backups | — | — | No | Yes | tasks |
| Other prefixes (`raw/ synthetic/ real/ processed/ validation/ models/ checkpoints/ candidates/ production/ experiments/ logs/`) | — | Reported to exist; contents UNKNOWN | — | — | — | — | Handoff §7 |

Other AWS resources (REPORTED): ECR `adp24-sim, adp24-data, adp24-train, adp24-eval, adp24-edge` (contents UNKNOWN); CloudWatch `/aerora/adp24` (30-day retention); IAM role `AeroraADP24SimulationWorkerRole` + instance profile; local profiles `aerora-adp24` (use) and `aws-admin` (refused by tooling).

## 5. Worker artifacts — `i-049bfc8c905599866` (REPORTED; Capture records sha256 and listings)

| Path | Class | Status | Safe to modify | Evidence |
|---|---|---|---|---|
| `/opt/dlami/nvme/adp24/isaac-sim/` (Isaac Sim 6.1.0 native, Python 3.12.13) | — | Working (`OMNI_OK ISAACSIM_OK OMNI_KIT_OK`) | **No** (no recursive chown, no Docker swap) | Bootstrap reports |
| `/opt/dlami/nvme/adp24/isaac-cache/` + `kit-cache` | L | Cache | No reformat; LVM untouched | Handoff §11 |
| `.../workspace/adp24-sim/simulation/isaac/scripts/phase2_step1_sensorized.py` | A SOURCE | **Authoritative running copy**; not in repo | Via `-Mode Fix` only | Handoff §17 |
| `.../phase2_step1_sensorized.py.before_camera_fix` | K | Backup before camera-API fix | No (evidence) | Handoff §K |
| `.../scripts/adp24_scene.py` (+ `.bak_20260924_isaac61`, `.pre_realworld_bootstrap`) | A / K | Worker copy differs from repo (F2); overwritten by each bootstrap (F3) | Not until reconciled | SSM history, bootstrap reports |
| `/opt/dlami/nvme/adp24/isaac-cache/runs/adp24_phase2_step1_sensorized/` (incl. `failure.json`) | K | Last failed Step 1 run | Moved aside, never deleted | Handoff §J |
| `.../runs/adp24_phase2_step1_sensorized/phase2_step1_sensorized.usda`, `manifest.json` | D | **Not valid** (latest run failed) | — | Handoff §J |
| ROS 2 Humble, Gazebo Sim 6.18.0 (`ign gazebo`), `ros_gz` packages | — | Installed | No | Bootstrap 20260929_194453 |
| `/opt/dlami/nvme/adp24/evidence/phase2_step1/` | E | Created by this tooling | No (evidence) | `remote_*.sh` |

## 6. UNKNOWNs resolved by `-Mode Capture` (not guessed)

- Exact source and sha256 of `phase2_step1_sensorized.py`; every `CreateAttribute` call site and whether the documented line ~208–230 helper is the only one.
- Whether the reproduced failure today is still exactly `Prim.CreateAttribute(Prim, str, str)` (Fix refuses otherwise).
- Whether `python.sh` actually handles `--no-ros-env` (detected, not assumed).
- Contents of `failure.json`, latest Kit logs, and which `adp24_scene.py` produced the Phase 1 checkpoint.
- Whether `remote/*.sh` (MCP) exist on the worker.
- Bucket versioning status and the full `simulation/` and `manifests/` listings (Preflight).

## 7. Maintenance

Regenerate Section 3 after any change set. Update Section 1 only from validator output (`validation_report.json`), never from exit codes. A Phase 2 Step 1 PASS requires all ten completion criteria in the handoff (§37), including the S3 publish and a clean, committed Git state.
