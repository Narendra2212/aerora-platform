# AD-P24 Phase 2 + AI platform architecture (v0.2)

Scope: simulation, synthetic data, training, evaluation, edge export, Gazebo/ROS 2 planning and the
local command centre. **Software / simulation only** — nothing here is evidence of flight readiness,
sensor calibration, propulsion, structure, battery or AI accuracy on real data.

## 1. Command centre

```
Claude Code (local, C:\Aerora\AD-P24-AI)
   │  MCP: aerora_status · adp24_run_task · adp24_task_status · aws_artifacts      (aerora_mcp/server.py v0.2)
   │  CLI: tools\adp24.ps1  →  tools/adp24ctl.py                                     (same code path)
   ▼
AWS CLI, profile aerora-adp24 (aws-admin refused; account 273709947018 enforced)
   │  1. build immutable release tarball  → s3://…/automation/releases/<release_id>.tar.gz
   │  2. SSM AWS-RunShellScript, Base64 payload, real CommandId, poll GetCommandInvocation
   ▼
GPU worker i-049bfc8c905599866 (no SSH, no Docker)
   │  release extracted to /opt/dlami/nvme/adp24/releases/<release_id>/  (never over the Step 1 working copy)
   │  remote/adp24_task.sh <task> <run_id> KEY=VALUE…   → log mirrored to s3://…/automation/tasks/<run_id>/task.log
   ▼
S3 (authoritative)
```

Task success = the final `ADP24_TASK_STATUS=` line of the S3 task log. SSM "Success" and process exit codes
are never treated as engineering success (Kit exits 0 after Python tracebacks on this worker — F4).

| Task | What it does | Writes (S3) |
|---|---|---|
| `worker_inventory` | GPU, disks, NVMe backing (instance-store vs EBS → F15), Isaac/ROS/Gazebo/venv presence | `reports/worker/<run>/` |
| `backup_worker` | tar of workspace + evidence; `ISAAC_INSTALL=1` also streams the Isaac install as one tar (keeps exec bits/symlinks) | `automation/worker_backup/<run>/`, `automation/worker_backup/isaac/isaac-sim-<ver>.tar` |
| `restore_isaac` | after a stop on instance-store NVMe: restore Isaac (+ optional `WORKSPACE_BACKUP=`) | — |
| `setup_training_env` | venv at `$ADP24_VENV` with `training/requirements-worker.txt`; GPU smoke | `reports/training/<run>/` |
| `step2` | Phase 2 Step 2: N randomized environments → USD + SDF + validation | gated → `simulation/phase2/step2/<run>/` |
| `pipeline` | Steps 3–5: generate (isaac / geometric) → QA → previews → dataset version | gated → `synthetic/validated/<run>/`, `synthetic/manifests/<dataset>/` |
| `train` | TensorFlow multi-task training on a published dataset | `models/development/<run>/` |
| `evaluate` | metrics, promotion-gate check, failure mining → targeted override | `models/development/<model>/evaluation/<run>/`, `experiments/failure_mining/<run>/` |
| `export` | TFLite fp32/fp16/int8 + CPU benchmark + parity | `models/development/<model>/export/<run>/` |
| `gazebo_planning` | ign gazebo 6 + ROS 2 Humble mission with LiDAR planning, scored against truth | `experiments/gazebo/<run>/` |

### Gates (enforced on the worker, not only locally)
* **Step 1 gate**: `step2` and `pipeline` publish to their validated prefixes only if
  `s3://…/simulation/phase2/step1/*/_VALIDATED.json` exists (written by `tools/phase2` on a Step 1 PASS).
  Otherwise `step2` results go to `reports/phase2_step2/` and `pipeline` keeps accepted samples on the worker
  (status `GATED_STEP1_NOT_VALIDATED`). `SMOKE=1` stages under `experiments/smoke/` — never training data.
* Every S3 destination prefix must be empty **and listable** (fail-closed); `simulation/phase1/` is never written.
* `_VALIDATED.json` is uploaded last; its absence = incomplete publish.

## 2. Data flow

```
configs/phase2/environment.yaml ─┐
            seed ────────────────┴─► adp24.scene.randomize ─► SceneSpec (analytic, single source of truth)
                                                   │
          ┌────────────────────────────────────────┼──────────────────────────────┐
          ▼                                        ▼                              ▼
 adp24.scene.usd_writer (pxr)          adp24.sensors.raycast (numpy)      adp24.scene.sdf_writer
 Isaac stage + data camera             exact labels: depth, semantic,     Gazebo world (+ model://adp24)
          │                            instance, normals, paintable,              │
          ▼                            coated, LiDAR (OS1-32-like)                ▼
 Isaac RTX RGB + depth cross-check ──► adp24.sample.writer (schema v1.1)   ROS 2 mission node
          (or geometric shading)                │                          (adp24.planning.core)
                                                ▼
                                   adp24.qa (Q01–Q16, reject → rejected/)
                                                ▼
                                   adp24.dataset.build (scene-seed splits, leakage checks, card)
                                                ▼
                    training.adp24_perception → evaluation (failure mining) → deployment (TFLite) → registry
                                                ▲                    │
                                                └── targeted_env_override.yaml (pipeline ENV_OVERRIDE_S3=…)
```

Why labels come from the raycaster even with Isaac: they are exact for the authored geometry, identical across
backends, and cheap to verify. Isaac contributes photoreal RGB; QA check **Q14** rejects any Isaac frame whose
`distance_to_image_plane` depth disagrees with the analytic depth (median > 5 cm or < 50 % overlap) — this is what
proves the Isaac camera, transform and intrinsics conventions on the first worker run.

## 3. Sensors (simulation targets, uncalibrated)

| Sensor | Model |
|---|---|
| RGB | 1280×720, 30 Hz, pinhole, HFOV 69.4° (ASSUMED), no distortion |
| Depth | z-depth 0.10–100 m, stored uint16 × 2 mm |
| Segmentation | 12 classes (label schema 1.0, `adp24/classes.py`), instance ids |
| Normals | camera optical frame |
| LiDAR | OS1-32-like: 32 ch, 512 az, 20 Hz, ±22.5°, 0.3–100 m, σ 1 cm (ASSUMED) |
| State / surface | pose, velocity, stand-off, incidence, wall plane, coverage fractions; paint system never simulated as active |

## 4. Schema change log

| Version | Change | Compatibility |
|---|---|---|
| 1.0 | `dataset_manifest.schema.json`: scenario_id, frame_id, simulator ∈ {gazebo, isaac_sim}, timestamp_s, artifacts | — |
| 1.1 | `dataset_sample.schema.json`: adds lineage, sensors, vehicle_state, surface_relationship, physical_verification, rgb_source; adds simulator `adp24_geometric` | Isaac samples (`simulator: isaac_sim`) validate against 1.0. Geometric samples are rejected by 1.0 consumers **by design** (they are smoke/fallback data, not Isaac output). |

## 5. Planning (Gazebo / ROS 2)

`MissionManager` (shared by the ROS 2 node and the offline simulator): **SURVEY** (vertical climb until the wall's
top edge is inside the LiDAR FOV) → **PLAN** (RANSAC vertical wall facing the vehicle; boustrophedon passes at the
TARGET stand-off, carved around obstacles with a planning buffer above the abort thresholds; unsafe transit legs
get detours or the plan is truncated) → **EXECUTE** (continuous re-validation against an accumulated 10 cm voxel
obstacle map) → **DONE / ABORTED**. The safety monitor aborts on: free obstacle < 1.0 m, wall-attached feature
(pipe/beam) < 0.6 m, person < 3.0 m, stand-off < 0.6 m, stale LiDAR > 0.5 s. `paint_enable` is hard-wired False
(planning.yaml `paint_enable_autonomous: false`). The follower outputs velocity set-points consumed only by
Gazebo's MulticopterVelocityControl — **not flight software**.

## 6. Verification status (2026-10-08)

| Component | Status | Evidence |
|---|---|---|
| Scene randomization, USD/SDF writers, raycaster, generator, QA, dataset build | VERIFIED OFFLINE | pytest (pxr 0.25.11 = Isaac 6.1 USD), Python 3.10/3.12/3.13 |
| Control plane + task runner + MCP | VERIFIED ON MOCK AWS | pytest end-to-end, SSM payloads executed locally |
| TF training / evaluation / TFLite export / registry | VERIFIED OFFLINE (CPU, TF 2.20) | pytest + smoke training (64 tiny samples: pipeline works, accuracy meaningless); TFLite parity fp32 exact, int8 mean abs diff ≤ 0.003 |
| Planning stack | VERIFIED IN KINEMATIC SIM | 12 randomized missions: 8 PASS, 4 SAFE_ABORT (2 person-near-start, 2 late-seen obstacles), **0 collisions**; true stand-off error 0.06–0.09 m; coverage of true wall 15–68 % (limits: 6 m survey ceiling, obstacle carving, edge margins) |
| Isaac RTX RGB backend (`adp24/render/isaac_rgb.py`) | **UNVERIFIED** | needs first worker run; Q14 cross-check decides |
| Gazebo world/model/bridge + ROS node (`run_planning_mission.sh`) | **UNVERIFIED** | needs first worker run (plugin names target Gazebo 6.18 / Humble) |
| TF GPU on Blackwell (TF 2.20 wheels) | **UNVERIFIED** | `setup_training_env` GPU smoke reports the truth |
| Worker NVMe persistence on stop (F15) | **MEASURED: EPHEMERAL** (2026-10-09, run adp24_worker_inventory_20261009_080047) | /opt/dlami/nvme on nvme1n1 instance store (~40 GB used); root EBS 146 GB holds ROS 2 + Gazebo. TF venv now defaults to `/opt/adp24/venvs` (EBS) |
| Model accuracy on real data, sim-to-real, flight | **NOT STARTED** | — |

## 7. Known limitations (honest list)

* Labels are exact only for the analytic primitives (boxes, cylinders, spheres, plane); no meshes, no articulated humans.
* Geometric RGB is not photoreal; production models must train on Isaac RGB (`rgb_source: isaac_rtx`).
* Late-discovered obstacles can still end a mission in SAFE_ABORT (replanning detours or truncates, never pushes through).
* The coverage planner assumes one dominant planar wall per mission; curved/multi-plane structures are future work.
* Survey ceiling is 6 m (`MissionManager.survey_max_alt_m`); taller walls are only partly planned.
* The Gazebo hexacopter uses ASSUMED inertia/motor constants and the generic MulticopterVelocityControl — not the
  AD-P24 flight controller; mission results say nothing about real flight dynamics.
