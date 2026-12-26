# AD-P24 AI platform — complete step-by-step setup and run guide

For: Narendra, Windows command centre `C:\Aerora\AD-P24-AI` → AWS GPU worker → S3.
Covers everything in the v0.2 package, **in the order it must be run**. Each part has a check; do not
continue past a failed check. Architecture and verification status: `docs/PHASE2_ARCHITECTURE.md`.

> Simulation and software only. Nothing in this guide produces flight approval, measured performance
> or real-world AI accuracy.

## What runs where

| Where | What |
|---|---|
| Your PC | Claude Code, git, AWS CLI, `tools\adp24.ps1` / MCP — commands only, no heavy compute |
| GPU worker `i-049bfc8c905599866` | Isaac Sim, synthetic data, QA, TensorFlow training, Gazebo + ROS 2 |
| S3 `aerora-adp24-273709947018-us-east-1` | every result, log, dataset, model (authoritative) |

## Rules for every session

- Never run `tools\bootstrap_adp24_realworld.ps1` (overwrites worker scripts — F3).
- Never use the `aws-admin` profile (refused by the tools).
- Never delete anything in S3 or on the worker; the tools only add new prefixes or move aside.
- **Read Part 2.3 before you ever stop the worker** (possible instance-store NVMe — F15).
- Do not open and re-save `.sh` files in Notepad (must stay LF).

---

## Part 1 — Local setup (once, ~20 min)

### 1.1 Back up the repository
```powershell
cd C:\Aerora
Compress-Archive -Path .\AD-P24-AI -DestinationPath .\AD-P24-AI_backup_$(Get-Date -Format yyyyMMdd_HHmm).zip
```

### 1.2 Prerequisites (each must print a version)
```powershell
git --version
aws --version       # AWS CLI v2      (missing: winget install --id Amazon.AWSCLI -e)
pwsh --version      # PowerShell 7    (missing: winget install --id Microsoft.PowerShell -e)
py -3.12 --version  # Python 3.12     (missing: winget install --id Python.Python.3.12 -e)
```
Open a **new** terminal after any install.

### 1.3 Install the package
Extract **directly into the repository root** (do NOT use Explorer's "Extract All" — it creates an extra
`adp24_platform_v0.2\` subfolder and nothing lands where it should):
```powershell
cd C:\Aerora\AD-P24-AI
Expand-Archive -Path "$HOME\Downloads\adp24_platform_v0.2.zip" -DestinationPath . -Force
Get-ChildItem -Recurse .\tools, .\remote, .\simulation | Unblock-File
git status --short | Select-Object -First 40
```
The zip has no top-level folder: it adds `adp24\`, `docs\`, `training\`, `evaluation\`, `deployment\`, `registry\`,
`ros2\`, `tests\`, files in `configs\`, `simulation\`, `remote\`, `tools\`, and replaces `aerora_mcp\server.py` (v0.2)
and `reports\current_artifact_inventory.md`. It already contains the Phase 2 Step 1 tooling (`tools\phase2\`), so the
earlier `adp24_phase2_step1_tooling_overlay*.zip` is not needed.
**Check:** `tools\adp24ctl.py`, `remote\adp24_task.sh`, `docs\SETUP_GUIDE.md` exist.

### 1.4 Command-centre Python (MCP venv)
The MCP venv already exists. Add PyYAML (used to write config mirrors into releases):
```powershell
.\.venv\aerora-mcp\Scripts\python.exe -m pip install pyyaml
```

### 1.5 (Recommended) run the offline test suite (~5 min, ~25 min with -m slow)
```powershell
py -3.12 -m venv .venv\adp24-tests
.\.venv\adp24-tests\Scripts\python -m pip install usd-core==25.11 numpy pillow pyyaml pytest jsonschema tensorflow-cpu==2.20.0
.\.venv\adp24-tests\Scripts\python -m pytest -m "not slow" -q
```
Expected on Windows: all pass, ~13 skipped (worker shell-script and mock-AWS tests only run on Linux). If you skip this, nothing is lost:
the same suite passed on Linux before packaging.

### 1.6 AWS identity
```powershell
aws sts get-caller-identity --profile aerora-adp24      # "Account": "273709947018"
```

### 1.7 Claude Code + MCP
`.mcp.json` is unchanged. Restart Claude Code in `C:\Aerora\AD-P24-AI`, run `/mcp`, confirm server **aerora**
lists `aerora_status`, `adp24_run_task`, `adp24_task_status`, `aws_artifacts`.

---

## Part 2 — Worker power + one-time persistence (v0.3)

Ask Claude Code (MCP) or use PowerShell. Starting the worker bills GPU time; nothing starts it automatically.

**Start / stop / state (replaces the AWS Console):**
- Claude Code: `Start the worker.` / `Stop the worker.` / `What state is the worker in?` (tool `adp24_worker`)
- PowerShell: `.\tools\adp24.ps1 worker start` (waits until SSM is Online, ~2–4 min) · `.\tools\adp24.ps1 worker stop` · `.\tools\adp24.ps1 worker state`

**Step 2.1 — one time only: keep Isaac Sim on the EBS disk (`persist_isaac`, ~20–30 min).**
`/opt/dlami/nvme` is instance store and is erased by every stop (F15). `persist_isaac` copies/restores Isaac Sim,
the workspace, `isaac-cache` (Phase 1 baseline, Kit cache) and `evidence` onto the root EBS disk
(`/opt/adp24/persist`), links the old NVMe paths to them and installs a boot unit (`adp24-relink.service`) that
re-creates the links after every start. It checks free EBS space first and stops (`ABORTED_INSUFFICIENT_EBS_SPACE`)
rather than filling the disk; growing the volume is a cost change that needs your approval.
- Claude Code: `Start the worker, then run persist_isaac with WORKSPACE_BACKUP=automation/worker_backup/adp24_backup_worker_20261012_194514/workspace.tgz and report WORKER_PERSISTENCE, EBS_FREE_GB_AFTER and ADP24_TASK_STATUS.`
- PowerShell: `.\tools\adp24.ps1 run persist_isaac WORKSPACE_BACKUP=automation/worker_backup/adp24_backup_worker_20261012_194514/workspace.tgz`
- **Done when:** `ADP24_TASK_STATUS=PASS` and `WORKER_PERSISTENCE=PERSISTED`.

After that a session is just **start → work → stop**. Every task re-links at start and prints
`WORKER_PERSISTENCE=PERSISTED`; `restore_isaac` still exists but finishes in seconds. Expect the first Isaac launch
after a start to be slower than before (EBS gp3 reads instead of NVMe, Kit cache kept). Datasets downloaded for
training stay on NVMe and are re-fetched from S3 automatically.

**Step 2.2 — one time only: training environment.** `Run setup_training_env.` (lives on EBS; survives stops).

**Without persistence** (old routine, still supported): after each start
`Run restore_isaac with WORKSPACE_BACKUP=automation/worker_backup/<backup run>/workspace.tgz` (~15–20 min).

### Step 2.3 — one time only: idle auto-stop (cost control, v0.3)

The worker bills ~$2.52/h on-demand (g7.2xlarge, on-demand list price, verify on the AWS bill) the whole time it
is **running**, whether or not anything is actually happening — a forgotten session is the single biggest way
to burn credits. Install a watchdog once so the worker stops itself (never terminates) when nobody is using it:

- Claude Code: `Install the idle auto-stop with IDLE_MIN=30 and MAX_UPTIME_H=24.` (tool `adp24_cost`, action
  `install_autostop`)
- PowerShell: `.\tools\adp24.ps1 autostop IDLE_MIN=30 MAX_UPTIME_H=24`

What it does, every 5 minutes on the worker:
- Stops the instance if it has been **idle** for `IDLE_MIN` minutes — "busy" means an adp24 task, the Step 1
  tool, Isaac Sim (Kit), an open SSM session, or GPU utilisation ≥ `GPU_BUSY_PCT` (default 10%).
- Stops it anyway once uptime hits the hard cap `MAX_UPTIME_H`, even if busy — this is the backstop against a
  stuck job; use `keepalive` (below) for a job you expect to run long.
- Before installing, it reads `instanceInitiatedShutdownBehavior` on the instance and **refuses to install**
  unless it is verified `"stop"` (never `"terminate"` or unreadable) — the watchdog can shut the OS down, so this
  check guarantees that shutdown always means *stop*, never *destroy the instance*.
- Logs every stop locally (`/opt/adp24/autostop/autostop.log` on the worker) and, if a bucket is configured,
  to `s3://.../reports/worker/autostop/`.

**Running a long job?** The hard cap will stop the worker mid-job if you don't extend it:
- Claude Code: `Pause auto-stop for 6 hours.` (tool `adp24_cost`, action `keepalive`, `HOURS=6`)
- PowerShell: `.\tools\adp24.ps1 keepalive HOURS=6`
- Clear it early with `HOURS=0`. A keepalive only pauses the *idle* and *uptime-cap* stop — you still stop the
  worker yourself (Part 11) when the job finishes.

**Checking what's being spent, any time:**
- Claude Code: `Give me a cost report.` (tool `adp24_cost`, action `report`)
- PowerShell: `.\tools\adp24.ps1 cost`
- Returns: current worker uptime and an estimated session cost; EBS and S3 size with estimated monthly cost
  (EBS bills even while the worker is stopped — if you're not training/running Isaac for a while, deleting
  unneeded datasets or snapshotting and shrinking the volume are cost changes and need your approval first);
  the last few auto-stops; and actual **month-to-date** AWS spend from Cost Explorer if the profile is permitted
  to read it (optional, ~$0.01 per report call — see `infra/cost/README.md` to grant it).
- All figures except the Cost-Explorer line are **estimates at list price** — always check the AWS Billing
  console for the real number.

---

## Part 3 — Phase 2 Step 1 (the gate for everything else)

v0.3 ships a clean Step 1 implementation (`simulation/isaac/scripts/phase2_step1_sensorized_v2.py`, task `step1`).
It uses the corrected scene `simulation/isaac/scenes/adp24_phase1_r2/` from the release, checked by sha256
(`ABORTED_SCENE_CHECKSUM` if it was changed). To change the scene, edit `tools/phase1/make_scene_r2.py` and run it.
The S3 baseline is never modified.
It flattens that scene (read-only), keeps every Phase 1 prim, adds the LiDAR prim under
`/World/AD_P24/Sensors`, semantic labels and typed state/surface metadata, renders RGB + depth with Isaac RTX
and writes analytic LiDAR scans. The patched worker script is left untouched.
- Claude Code: `Run step1 and report every CHECK line, RGB_BACKEND and ADP24_TASK_STATUS.`
- PowerShell: `.\tools\adp24.ps1 run step1`
- **PASS** → published to `simulation/phase2/step1/<run>/`; `.\tools\adp24.ps1 gate` → `"validated": true`.
- **FAIL_VALIDATION** → nothing is published; the report and log are in `reports/phase2_step1/<run>/`. Send
  `validation/validation_report.md` and `logs/run.log` to Claude.
- Publication needs all four: validator exit 0, stdout PASS, report PASS, `RGB_BACKEND=isaac_rtx`.

The older patch path (`tools\phase2\Invoke-ADP24Phase2Step1.ps1 -Mode Capture/Fix`) remains for reference.

---

## Part 4 — Worker tools / training venv (~15 min)

```powershell
.\tools\adp24.ps1 run setup_training_env
```
**Check:** `ADP24_TASK_STATUS=PASS` (GPU matmul OK). `FAIL_GPU_SMOKE` means TF 2.20 wheels do not drive the
Blackwell GPU yet — send `reports/training/<run>/gpu_smoke.json`; the pipeline (Parts 5–6) still works because it
only needs numpy/pyyaml/pillow from this venv.

---

## Part 5 — Phase 2 Step 2: environments + domain randomization (~5 min)

```powershell
.\tools\adp24.ps1 run step2 COUNT=20 SEED=1
```
**Check:** `PASS` → `simulation/phase2/step2/<run>/` (catalog, per-scene USD/SDF/spec, run_manifest with
coverage stats). Before Step 1 passes you get `GATED_STEP1_NOT_VALIDATED` and results under `reports/phase2_step2/`.

---

## Part 6 — Phase 2 Steps 3–5: synthetic data → QA → dataset (one command)

### 6.1 Smoke, geometric backend (CPU only, ~2 min)
```powershell
.\tools\adp24.ps1 run pipeline SCENES=10 SEED=101 BACKEND=geometric WORKERS=6 RENDER_SCALE=0.5 --smoke --attach
```
**Check:** `PASS`, `DATASET_ID=…`, prefix `experiments/smoke/pipeline/<run>/`. Preview:
`aws s3 cp s3://aerora-adp24-273709947018-us-east-1/synthetic/previews/<run>/contact_sheet.png . --profile aerora-adp24`

### 6.2 First Isaac run (proves the RTX backend — UNVERIFIED until this passes)
```powershell
.\tools\adp24.ps1 run pipeline SCENES=4 SEED=201 BACKEND=isaac WORKERS=1 --smoke --attach
```
**Check:** QA accepted ≥ 90 % and **no Q14 rejections** (Isaac depth matches analytic depth). If Q14 rejects,
stop and send `validation/synthetic/<run>/qa_report.json` — it means a camera convention mismatch, fixable in one place.

### 6.3 Production generation (after Step 1 gate is validated; detached)
```powershell
.\tools\adp24.ps1 run pipeline SCENES=500 SEED=1000 BACKEND=isaac WORKERS=2
.\tools\adp24.ps1 status <run_id>          # repeat until FINISHED
```
500 scenes × 4 frames = 2,000 samples. Use a **new SEED range per run** (e.g. 1000, 2000, …). The 100,000-sample
target = 25,000 scenes; scale only after QA rates and previews look right. Throughput: measure on the first run
(`pipeline_summary.json` → seconds); the analytic labels cost ~4 s/frame/CPU core at 1280×720 (measured offline).

---

## Part 7 — Train, evaluate, export, register

```powershell
.\tools\adp24.ps1 run train DATASET_ID=<dataset id> EPOCHS=30          # detached; poll with status
.\tools\adp24.ps1 run evaluate MODEL_RUN=<train run_id> DATASET_ID=<dataset id>
.\tools\adp24.ps1 run export MODEL_RUN=<train run_id> DATASET_ID=<dataset id>
```
For a smoke dataset add `SMOKE_PREFIX=experiments/smoke/pipeline/<pipeline run_id>`.
Register locally (registry is version-controlled):
```powershell
aws s3 cp s3://aerora-adp24-273709947018-us-east-1/models/development/<train run>/ .\reports\models\<train run>\ --recursive --exclude "checkpoints/*" --exclude "saved_model/*" --profile aerora-adp24
py registry\model_registry.py register --model-meta reports\models\<train run>\model_meta.json `
   --evaluation reports\models\<train run>\evaluation\<eval run>\evaluation_report.json `
   --export reports\models\<train run>\export\<export run>\export_report.json --s3-prefix models/development/<train run>/
```
Promotion to `candidate` is refused unless evaluation gates pass **and** you record `--approved-by "Your Name" --note "…"`.
Nothing can be promoted beyond `candidate` by software.

## Part 8 — Failure-mining loop (targeted generation)

`evaluate` prints `TARGETED_OVERRIDE_S3=experiments/failure_mining/<run>/targeted_env_override.yaml`.
```powershell
.\tools\adp24.ps1 run pipeline SCENES=200 SEED=5000 BACKEND=isaac WORKERS=2 ENV_OVERRIDE_S3=experiments/failure_mining/<run>/targeted_env_override.yaml
```
Then retrain on a dataset that includes the new run (Claude can build a multi-run dataset version).

## Part 9 — Gazebo + ROS 2 LiDAR painting mission (UNVERIFIED until first run)

```powershell
.\tools\adp24.ps1 run gazebo_planning SEED=2 DURATION=300
```
**Check:** `MISSION_STATUS=PASS` or `SAFE_ABORT` (both mean no collision). Results: `experiments/gazebo/<run>/`
(`mission_report.json`, `gazebo.log`, `bridge.log`, `mission_node.log`). If the first run fails at the bridge or
plugin level, send `gazebo.log` + `ign_topics.txt` — names target Gazebo 6.18 / ros_gz Humble and may need one rename.
Offline reference (runs anywhere): `python -m adp24.planning.sim_mission --seed 1 --count 12 --out <dir>`.

## Part 10 — Using Claude Code as the command centre

Example requests (Claude uses the MCP tools, you approve):
- "Check aerora status and the Step 1 gate."
- "Run a 10-scene geometric smoke pipeline and show me the QA report."
- "Generate 500 Isaac scenes with seed 3000, then train on the resulting dataset when it finishes."
- "Evaluate model run X on dataset Y and start a targeted generation run from the failure mining."
- "Run a Gazebo planning mission with seed 7 and summarise clearance and coverage."
- "Give me a cost report." / "Pause auto-stop for 6 hours, I'm starting a long training run."

## Part 11 — Stop the worker (cost control)

`Stop the worker.` (Claude Code) or `.\tools\adp24.ps1 worker stop` — never Terminate. With persistence
(Part 2.1) nothing else is needed. Without it, run a fresh `backup_worker` first and `restore_isaac` after the next start.

With the idle auto-stop installed (Step 2.3) you shouldn't normally need to remember this at all — the worker
stops itself after `IDLE_MIN` minutes of inactivity or at the `MAX_UPTIME_H` hard cap. Manually stopping is still
useful right after you finish a session (don't wait for the idle timer to burn the remaining minutes), and
`.\tools\adp24.ps1 cost` any time you want to see current uptime/spend before deciding.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `running scripts is disabled` | `pwsh -ExecutionPolicy Bypass -File …` or re-run `Unblock-File` |
| `PingStatus is ConnectionLost` / `NotRegistered` | worker stopped or booting: `.\tools\adp24.ps1 worker start` |
| `ABORTED_NEEDS_RESTORE` | Isaac or the Phase 1 baseline is missing: Part 2.1 (persist) or `restore_isaac` |
| `ABORTED_INSUFFICIENT_EBS_SPACE` | root EBS too small for persistence; send the PERSIST_NEED_GB / EBS_FREE_GB line (resizing = cost change, your approval) |
| `ABORTED_S3_PREFIX_NOT_EMPTY_OR_UNLISTABLE` | a run id collision or S3 permission issue — never force; send the log |
| `ABORTED_NO_TF_VENV` | run Part 4 first (also needed after a stop on ephemeral NVMe) |
| `GATED_STEP1_NOT_VALIDATED` | expected until Part 3 passes; use `--smoke` for trials |
| `$'\r': command not found` | a `.sh` got CRLF; re-extract the zip (releases normalise LF automatically) |
| status stays `RUNNING` | detached task still working; `status` again later; full log in S3 `automation/tasks/<run>/task.log` |
| a Claude Code MCP call (`adp24_run_task`, `aws_artifacts`, `aerora_status`, ...) "times out" or seems stuck for ~30 min | **Fixed in v0.3.1 (F26).** Before v0.3.1, `adp24_run_task` over MCP waited on the task itself (`persist_isaac` and `step1` are not detached by default in the CLI's own `TASKS` table), and the MCP server handled one request at a time - so every other call, however fast, silently queued behind it and was reported as timed out by Claude Code, even though nothing on the worker had actually failed. v0.3.1 makes `adp24_run_task` always detach when called over MCP (any task), and makes the server handle requests concurrently so one slow call never blocks another. Always check S3 (`adp24_task_status` or `aws s3 cp s3://.../automation/tasks/<run_id>/task.log -`) for the real outcome before assuming a "timed out" call actually failed - the task itself may already have finished and passed. |
| `autostop` refuses: "instanceInitiatedShutdownBehavior is 'terminate'" | the instance would be destroyed, not stopped, by an OS shutdown — auto-stop is never installed in this state; changing it is an infrastructure change (your approval), tell Claude to proceed only if you want that |
| `autostop` refuses: "not permitted" | the `aerora-adp24` profile can't read `ec2:DescribeInstanceAttribute`; see `infra/cost/README.md` |
| worker stopped itself unexpectedly | check `/opt/adp24/autostop/autostop.log` on the worker or `s3://.../reports/worker/autostop/` — most likely it sat idle past `IDLE_MIN`, or a long job hit `MAX_UPTIME_H` without a `keepalive` |
