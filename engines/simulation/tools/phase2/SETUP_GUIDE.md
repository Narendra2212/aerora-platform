# AD-P24 Phase 2 Step 1 — Step-by-step setup and run guide

Audience: Narendra, running from the Windows control plane `C:\Aerora\AD-P24-AI`.
Scope: **Phase 2 Step 1 only** (sensorized simulation repair + validation). Simulation
infrastructure only — nothing here establishes flight readiness or sensor calibration.

## What is ready and what is not

| Item | State |
|---|---|
| Step 1 repair / capture / validate / publish tooling (`tools/phase2/`) | READY — 25/25 offline tests pass (real pxr 0.25.11, PowerShell 7.4.6, mock AWS) |
| Run against the real worker | NOT YET DONE — that is this guide |
| Phase 2 Steps 2–5, training, evaluation, Gazebo/ROS planning, MCP fixes | NOT GENERATED — blocked behind the Step 1 gate on purpose |

Total time: ~15 min setup, then ~30–60 min of worker time (Capture + Fix).
Cost note: the GPU worker bills while running — but read Step 11 **before** you ever stop it.

---

## Step 0 — Safety rules for this session

- Do **not** run `tools\bootstrap_adp24_realworld.ps1` (it overwrites the worker's scene script with the stale local copy — inventory F3).
- Do **not** use the `aws-admin` profile (the tooling refuses it anyway).
- Do **not** delete anything on the worker or in S3. The tooling only moves aside and adds new prefixes.
- Do **not** open and re-save the `.sh` files in Notepad (they must keep LF line endings).

## Step 1 — Back up the repository (1 min)

```powershell
cd C:\Aerora
Compress-Archive -Path .\AD-P24-AI -DestinationPath .\AD-P24-AI_backup_$(Get-Date -Format yyyyMMdd_HHmm).zip
```
(If `.venv` makes this slow, it is fine to exclude it; it can be rebuilt.)

## Step 2 — Check local prerequisites (2 min)

Run each line; each must print a version.

```powershell
git --version
aws --version            # AWS CLI v2 required
pwsh --version           # PowerShell 7 required (tested on 7.4)
```

If `pwsh` is missing: `winget install --id Microsoft.PowerShell -e`, then open a **new** terminal.
If `aws` is missing: `winget install --id Amazon.AWSCLI -e`.

Python is only needed for the optional local tests in Step 4.

## Step 3 — Install the overlay (2 min)

1. Extract `adp24_phase2_step1_tooling_overlay_v2.zip` **into** `C:\Aerora\AD-P24-AI`
   (choose "replace" if asked about `reports\current_artifact_inventory.md`).
2. Check and unblock the downloaded scripts (Windows marks files from a zip as "from the internet"):

```powershell
cd C:\Aerora\AD-P24-AI
Test-Path .\tools\phase2\Invoke-ADP24Phase2Step1.ps1     # must be True
Get-ChildItem -Recurse .\tools\phase2 | Unblock-File
git status --short tools reports .gitattributes            # new files show as ??
```

The overlay adds files only. It does not change any existing source file.

## Step 4 — (Optional) run the offline tests locally (3 min)

```powershell
py -3.12 -m venv .venv\phase2-tests
.\.venv\phase2-tests\Scripts\python -m pip install usd-core==25.11 numpy pillow pytest
.\.venv\phase2-tests\Scripts\python -m pytest tools\phase2\tests -q
```
Expected: `25 passed` (on Windows, the bash end-to-end tests may be skipped/fail if no bash is
installed — that is a local test limitation, not a tooling fault; they passed on Linux).
Skip this step if you are short on time.

## Step 5 — Verify AWS identity (1 min)

```powershell
aws sts get-caller-identity --profile aerora-adp24
```
Expected: `"Account": "273709947018"`. If you get an error, run `aws configure --profile aerora-adp24`
(never paste keys into chat or commit them).

## Step 6 — Start the GPU worker (3–5 min)

Repository IAM policies do not grant `ec2:StartInstances` to `aerora-adp24`, so start it from the
AWS Console (skip if it is already running): **EC2 → Instances → `i-049bfc8c905599866` → Instance state → Start**.

Then wait until SSM sees it:

```powershell
aws ssm describe-instance-information --profile aerora-adp24 --region us-east-1 `
  --filters "Key=InstanceIds,Values=i-049bfc8c905599866" `
  --query "InstanceInformationList[0].PingStatus" --output text
```
Repeat every ~30 s until it prints `Online`.

## Step 7 — Preflight (read-only, ~1 min)

```powershell
pwsh -File .\tools\phase2\Invoke-ADP24Phase2Step1.ps1 -Mode Preflight
```

Check in the output / `reports\phase2_step1\preflight_<timestamp>\`:
- account `273709947018`, worker `Online`
- Phase 1 checkpoint present and its size matches its manifest (6849 bytes)
- bucket versioning status (just record it)

If Preflight fails, **stop** and send the folder `reports\phase2_step1\preflight_<timestamp>\`.

## Step 8 — Capture + reproduce (no edits, ~5–20 min)

```powershell
pwsh -File .\tools\phase2\Invoke-ADP24Phase2Step1.ps1 -Mode Capture
```

What it does: copies tooling to S3, saves evidence on the worker, runs the current Step 1 script
**unmodified** to reproduce the error, pulls the worker's `phase2_step1_sensorized.py` into
`simulation\isaac\scripts\` (it is missing locally), and writes everything to
`reports\phase2_step1\capture_<id>\`. Note the printed **CaptureId**.

## Step 9 — STOP and review (human checkpoint)

Open in `reports\phase2_step1\capture_<id>\`:
- `repro_traceback.txt` — should show `Prim.CreateAttribute(Prim, str, str)`
- `createattr_proposed.diff` — the exact lines that will change (only the type argument is wrapped)
- `capture_status.json`

Send these three files (plus the new `simulation\isaac\scripts\phase2_step1_sensorized.py`) to Claude
before Step 10. If the traceback shows a **different** error, do not run Fix — the tool will refuse anyway.

## Step 10 — Fix, rerun, validate, publish (~10–30 min)

```powershell
pwsh -File .\tools\phase2\Invoke-ADP24Phase2Step1.ps1 -Mode Fix -CaptureId <id> -Commit
```

Possible results (final line `ADP24_FIX_STATUS=...`):

| Status | Meaning | Next |
|---|---|---|
| `PASS` | Validated artifact + manifest published to `s3://.../simulation/phase2/step1/<run_id>/`, `_VALIDATED.json` written last; Step 1 paths committed | Send the validation report; Step 1 done once docs are updated |
| `FAIL_VALIDATION` | Patch worked but outputs did not pass (most likely: no RGB/depth/LiDAR frames written to disk — inventory F14) | Send `reports\phase2_step1\<run_id>\`; next minimal patch is a frame-capture block |
| `FAIL_PATCH` / `FAIL_COMPILE` | Patcher or compile refused | Send the run folder |
| `ABORTED_SHA_MISMATCH` | Worker script changed since Capture | Re-run Step 8 |
| `ABORTED` (`not listable` / `populated`) | S3 gate refused to write | Send output; do not force |

Rollback on the worker (only if asked): the original is kept as
`phase2_step1_sensorized.py.before_createattr_fix_<run_id>` next to the script.

## Step 11 — Stop the worker (cost control) — READ FIRST

**Risk:** Isaac Sim 6.1.0, its cache and the Step 1 script all live on `/opt/dlami/nvme`.
On Deep Learning AMIs that path is normally built on **instance-store NVMe**, which AWS **erases on
Stop/Hibernate** (a Reboot keeps it). Whether this applies to your worker is UNKNOWN until checked:

```powershell
aws ec2 describe-instance-types --instance-types g7.2xlarge --profile aerora-adp24 --region us-east-1 `
  --query "InstanceTypes[0].[InstanceStorageSupported,InstanceStorageInfo.TotalSizeInGB]" --output text
```

- `False` → the NVMe volume is EBS-backed; Stop is safe.
- `True` → Stop **will wipe** the Isaac install, cache and any un-uploaded outputs. Do not stop it
  until Claude has added (a) a backup of the worker's scripts/evidence to S3 and (b) a scripted
  Isaac reinstall/restore step. Until then, keep the run window short and decide stop-vs-run
  consciously (the Capture step already copies the Step 1 script and its backups to S3).

If you have already stopped and restarted this worker since 24 Sept and Isaac still worked, the
volume is persistent — tell Claude so the inventory can record it as VERIFIED.

Never use **Terminate**.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `running scripts is disabled on this system` | Use `pwsh -ExecutionPolicy Bypass -File ...` or re-run the `Unblock-File` line |
| `PingStatus is ConnectionLost` | Worker still booting; wait and retry Step 6 check |
| `AccessDenied` on `ssm send-command` | Profile lacks the SSM policy in `adp24-ssm-policy.json` — IAM change needs your approval |
| Script hangs > 45 min | SSM timeout will end it; send the partial `reports\phase2_step1\` folder |
| `$'\r': command not found` in remote log | A `.sh` file got CRLF line endings — re-extract the zip |

## After Step 1 passes

Only then: Phase 2 Step 2 (industrial environment + domain randomization) → Step 3 (synthetic
generator) → Step 4 (dataset QA + S3) → Step 5 (one-command pipeline via MCP), then TensorFlow
training on the worker (currently NOT installed there — bootstrap 20260929_194453).
