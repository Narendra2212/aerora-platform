# tools/phase2 — Phase 2 Step 1 repair and validation gate

Purpose: make **Phase 2 Step 1 (sensorized AD-P24 simulation)** genuinely pass, with evidence,
without redesigning the sensor stack. Simulation infrastructure only — nothing here establishes
flight readiness, sensor calibration or physical performance.

## The blocker (reproduced offline on pxr 0.25.11, the USD build inside Isaac Sim 6.1.0)

```
Boost.Python.ArgumentError: Prim.CreateAttribute(Prim, str, str)
```

The Step 1 metadata helper passes a Python `str` as the USD type with two positional arguments.
pxr requires an `Sdf.ValueTypeName`. The minimal fix wraps only that argument in a resolver
(`Sdf.ValueTypeNames.Find`) and raises a named error for unknown types. Nothing else changes.

First-time operators: follow [`SETUP_GUIDE.md`](SETUP_GUIDE.md) step by step.

## Workflow (run from `C:\Aerora\AD-P24-AI`, profile `aerora-adp24`, worker started)

| Step | Command | Writes |
|---|---|---|
| 1. Preflight (read-only) | `.\tools\phase2\Invoke-ADP24Phase2Step1.ps1 -Mode Preflight` | `reports/phase2_step1/preflight_<ts>/` only |
| 2. Capture + reproduce | `... -Mode Capture` | S3 `automation/phase2_step1/{tools,capture}/<id>/`; worker evidence dir; adds the worker's Step 1 script to the repo if missing. **No source edits.** |
| 3. Review | open `reports/phase2_step1/capture_<id>/createattr_proposed.diff` and `repro_traceback.txt` | — |
| 4. Fix + validate | `... -Mode Fix -CaptureId <id> [-Commit]` | worker script patched (timestamped backup); S3 `simulation/phase2/step1/<run_id>/` **only on PASS**, otherwise `reports/phase2_step1/<run_id>/` |

`-DryRun` on Capture/Fix prints the exact Base64-decoded bash that would be sent and writes nothing.

## Gates enforced in code

- Account must be `273709947018`; the `aws-admin` profile is refused; worker must be SSM `Online`.
- Phase 1 checkpoint size is checked against its manifest before anything runs.
- Fix refuses unless Capture reproduced `CREATEATTRIBUTE_STR_TYPE` and the worker script sha256
  still equals the one Capture analysed (protects against bootstrap overwrites in between).
- Any S3 destination prefix that already contains objects **or cannot be listed** is refused (fail-closed); `simulation/phase1/` is never written.
- The previous run directory is moved aside (`.prev_<run_id>`), never deleted.
- **Exit codes are not evidence.** Kit returned 0 after a Python traceback on this worker
  (bootstrap 20260929_194453). `validate_phase2_step1.py` decides PASS/FAIL from the USD,
  decoded sensor data, and the run log.
- `_VALIDATED.json` is written last in the PASS prefix; its absence means the publish is incomplete.

## Validation checks (`validate_phase2_step1.py`)

Blocking: run dir; USD > 1 KB; opens with Z-up / 1 m units; default prim; all Phase 1 baseline
prims; ≥1 camera and ≥1 LiDAR prim under `/World/AD_P24`; semantic labels; custom metadata with
authored values; ≥1 non-blank RGB frame; ≥1 depth frame with ≥1 % pixels in [0.10, 100] m;
≥1 LiDAR point set with finite non-zero points; no zero-byte or pre-run (stale) files; no fatal
patterns in the run log. Warnings: resolution vs 1280×720 target, camera clipping/aspect vs
targets, state/surface metadata naming (heuristic, review required), segmentation/normals
(Step 3 targets). Outputs `validation_report.{json,md}` and `run_manifest.json` (lineage,
per-file sha256, Phase 1 reference, all physical verification flags `false`).

## Rollback (worker)

```
cd /opt/dlami/nvme/adp24/workspace/adp24-sim/simulation/isaac/scripts
cp phase2_step1_sensorized.py.before_createattr_fix_<run_id> phase2_step1_sensorized.py
```

## Tests

```
pip install usd-core==25.11 numpy pillow pytest     # pxr matching Isaac Sim 6.1.0
python -m pytest tools/phase2/tests -q              # pwsh tests skip if PowerShell 7 absent
```

The tests prove the patcher against real pxr 0.25.11, the validator's gate logic, the worker
scripts' guards on a mock worker, and the PowerShell orchestrator end to end with a fake AWS CLI.
They **do not** prove anything about Isaac Sim, its sensors, or the real Step 1 script; only the
real worker run (step 4) can do that.

## Notes

- Run logs (`*.log`) are gitignored; S3 copies under `automation/phase2_step1/` and the result
  prefixes are authoritative.
- Do **not** run `tools/bootstrap_adp24_realworld.ps1` until `adp24_scene.py` is reconciled:
  it copies the stale local scene script over the worker copy (see inventory finding F3).
