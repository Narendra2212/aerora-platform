#!/usr/bin/env bash
# =============================================================================
# Aerora AD-P24 - Phase 2 Step 1: minimal patch -> rerun -> validate -> publish
#
# Runs ON THE WORKER via SSM (launched by Invoke-ADP24Phase2Step1.ps1 -Mode Fix).
#
# Gates:
#   * Step 1 script sha256 must equal the sha256 analyzed during Capture
#   * patch touches only CreateAttribute type arguments (+ shim); timestamped backup
#   * the previous run directory is moved aside (never deleted)
#   * validator decides PASS/FAIL (Kit exit codes are not evidence)
#   * PASS  -> s3://<bucket>/simulation/phase2/step1/<RUN_ID>/   (new, immutable prefix)
#     FAIL  -> s3://<bucket>/reports/phase2_step1/<RUN_ID>/      (no artifact under simulation/)
#   * both destination prefixes must be empty before anything is written
#
# Usage: remote_fix.sh <RUN_ID> <BUCKET> <TOOLS_S3_PREFIX> <EXPECT_STEP1_SHA|SKIP> <GIT_COMMIT> <INCLUDE_RELATED 0|1>
# =============================================================================
set -uo pipefail

RUN_ID="${1:?run id}"
BUCKET="${2:?bucket}"
TOOLS_S3="${3:?tools s3 prefix}"
EXPECT_SHA="${4:?expected sha or SKIP}"
GIT_COMMIT="${5:-UNKNOWN}"
INCLUDE_RELATED="${6:-0}"

ISAAC="${ADP24_ISAAC:-/opt/dlami/nvme/adp24/isaac-sim}"
ROOT="${ADP24_ROOT:-/opt/dlami/nvme/adp24/workspace/adp24-sim}"
CACHE="${ADP24_CACHE:-/opt/dlami/nvme/adp24/isaac-cache}"
EVROOT="${ADP24_EVIDENCE_ROOT:-/opt/dlami/nvme/adp24/evidence}"
RUN_TIMEOUT="${ADP24_RUN_TIMEOUT:-1200}"
STEP1_ARGS="${ADP24_STEP1_ARGS:-}"

SCRIPTS="$ROOT/simulation/isaac/scripts"
STEP1="$SCRIPTS/phase2_step1_sensorized.py"
RUNDIR="$CACHE/runs/adp24_phase2_step1_sensorized"
USD="${ADP24_STEP1_USD:-$RUNDIR/phase2_step1_sensorized.usda}"
WORK="$EVROOT/phase2_step1/run_$RUN_ID"
PASS_S3="s3://$BUCKET/simulation/phase2/step1/$RUN_ID"
FAIL_S3="s3://$BUCKET/reports/phase2_step1/$RUN_ID"
LOG_S3="s3://$BUCKET/automation/phase2_step1/runs/$RUN_ID"
LOG="$WORK/remote_fix.log"

die() { echo "ADP24_FIX_STATUS=ABORTED"; echo "ADP24_FIX_ABORT_REASON=$*"; exit 3; }
# Fail closed: stderr is captured too, so an AccessDenied/network error counts as "not empty".
s3_empty() { [ -z "$(aws s3 ls "$1/" --recursive 2>&1 | head -1)" ]; }

[[ "$RUN_ID" =~ ^adp24_phase2_step1_[0-9]{8}_[0-9]{6}$ ]] || die "invalid run id: $RUN_ID"
for p in "$PASS_S3" "$FAIL_S3" "$LOG_S3"; do
    [[ "$p" != *"/simulation/phase1/"* ]] || die "refusing phase1 prefix"
    s3_empty "$p" || die "S3 prefix already populated or not listable: $p"
done
[ -e "$WORK" ] && die "work dir exists: $WORK"
[ -f "$STEP1" ] || die "Step 1 script missing: $STEP1"
mkdir -p "$WORK" || die "cannot create $WORK"

exec > >(tee -a "$LOG") 2>&1

STATUS="ABORTED"
finish() {
    local rc=$?
    echo "ADP24_FIX_STATUS=$STATUS"     # before upload, so the S3 log carries the final status
    sync; sleep 1
    aws s3 cp "$LOG" "$LOG_S3/remote_fix.log" --only-show-errors || echo "LOG_UPLOAD=FAILED"
    exit $rc
}
trap finish EXIT

echo "============================================================"
echo "AD-P24 PHASE 2 STEP 1 - PATCH / RUN / VALIDATE"
echo "RUN_ID=$RUN_ID"
echo "GIT_COMMIT=$GIT_COMMIT"
echo "TIME_UTC=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo "============================================================"

BEFORE_SHA="$(sha256sum "$STEP1" | cut -d' ' -f1)"
echo "STEP1_SHA256_BEFORE=$BEFORE_SHA"
if [ "$EXPECT_SHA" != "SKIP" ] && [ "$BEFORE_SHA" != "$EXPECT_SHA" ]; then
    STATUS="ABORTED_SHA_MISMATCH"
    echo "EXPECTED=$EXPECT_SHA"
    echo "The worker script changed since Capture (e.g. bootstrap overwrite or manual edit)."
    echo "Re-run -Mode Capture before patching."
    exit 4
fi

NOROS=""
grep -q -- '--no-ros-env' "$ISAAC/python.sh" "$ISAAC/setup_python_env.sh" 2>/dev/null && NOROS="--no-ros-env"
echo "NOROS_FLAG_SUPPORTED=$([ -n "$NOROS" ] && echo true || echo false)"
PY() { "$ISAAC/python.sh" $NOROS "$@"; }

echo "=== STAGE TOOLS ==="
aws s3 cp "$TOOLS_S3" "$WORK/tools/" --recursive --only-show-errors || die "tool staging failed"
PY -m py_compile "$WORK/tools/patch_createattribute.py" "$WORK/tools/validate_phase2_step1.py" || die "tool compile failed"

echo "=== PATCH (CreateAttribute type arguments only) ==="
REL=(); [ "$INCLUDE_RELATED" = "1" ] && REL=(--include-related)
PY "$WORK/tools/patch_createattribute.py" --apply --file "$STEP1" "${REL[@]}" \
    --report "$WORK/patch_report.json" --diff "$WORK/patch.diff" \
    --backup-suffix ".before_createattr_fix_$RUN_ID"
PATCH_RC=$?
echo "PATCH_RC=$PATCH_RC"
cat "$WORK/patch.diff" 2>/dev/null
if [ "$PATCH_RC" != "0" ]; then
    STATUS="FAIL_PATCH"
    aws s3 cp "$WORK" "$FAIL_S3/" --recursive --exclude "tools/*" --only-show-errors
    exit 5
fi
cp -p "$STEP1" "$WORK/phase2_step1_sensorized.patched.py"
AFTER_SHA="$(sha256sum "$STEP1" | cut -d' ' -f1)"
echo "STEP1_SHA256_AFTER=$AFTER_SHA"

echo "=== COMPILE (Isaac Python) ==="
if ! PY -m py_compile "$STEP1"; then
    STATUS="FAIL_COMPILE"
    aws s3 cp "$WORK" "$FAIL_S3/" --recursive --exclude "tools/*" --only-show-errors
    exit 6
fi
echo "COMPILE=PASS"

echo "=== PRESERVE PREVIOUS RUN DIRECTORY ==="
if [ -d "$RUNDIR" ]; then
    mv "$RUNDIR" "$RUNDIR.prev_$RUN_ID" && echo "PREVIOUS_RUNDIR=$RUNDIR.prev_$RUN_ID" || die "cannot move previous run dir"
fi

echo "=== RUN PHASE 2 STEP 1 ==="
RUN_START=$(date +%s)
( cd "$ROOT" && timeout "$RUN_TIMEOUT" "$ISAAC/python.sh" $NOROS "$STEP1" $STEP1_ARGS ) > "$WORK/run.log" 2>&1
RUN_RC=$?
echo "RUN_RC=$RUN_RC (informational only)"
echo "RUN_SECONDS=$(( $(date +%s) - RUN_START ))"
echo "--- run.log tail ---"; tail -n 60 "$WORK/run.log"

echo "=== VALIDATE ==="
CFG=()
for c in configs/project.yaml simulation/configs/adp24_simulation.yaml \
         simulation/common/config/adp24_digital_twin.yaml \
         simulation/common/scenarios/industrial_wall_smoke.yaml; do
    [ -f "$ROOT/$c" ] && CFG+=(--config "$ROOT/$c")
done
PY "$WORK/tools/validate_phase2_step1.py" \
    --run-dir "$RUNDIR" --usd "$USD" --log "$WORK/run.log" \
    --out-dir "$WORK/validation" --run-id "$RUN_ID" \
    --script "$STEP1" --git-commit "$GIT_COMMIT" --isaac-root "$ISAAC" \
    --run-start "$RUN_START" "${CFG[@]}" | tee "$WORK/validator_stdout.txt"
VRC=${PIPESTATUS[0]}
echo "VALIDATION_RC=$VRC"
# Publish only if ALL THREE agree (exit codes alone are not evidence on this worker - F4/F21):
#   exit code 0, stdout says VALIDATION_STATUS=PASS, validation_report.json says "status": "PASS"
V_OUT="$(grep -m1 '^VALIDATION_STATUS=' "$WORK/validator_stdout.txt" | cut -d= -f2)"
V_JSON="$(python3 -c "import json,sys;print(json.load(open(sys.argv[1])).get('status',''))" "$WORK/validation/validation_report.json" 2>/dev/null)"
echo "VALIDATION_STATUS_STDOUT=${V_OUT:-MISSING} VALIDATION_STATUS_REPORT=${V_JSON:-MISSING}"
if [ "$VRC" = "0" ] && [ "$V_OUT" = "PASS" ] && [ "$V_JSON" = "PASS" ]; then VALID=1; else VALID=0; fi
if [ "$VRC" = "0" ] && [ "$VALID" = "0" ]; then
    echo "VALIDATION_EXIT_CODE_DISAGREES=1 (exit 0 but status not PASS) - treated as FAIL"
fi

if [ -d "$RUNDIR" ]; then
    find "$RUNDIR" -printf '%TY-%Tm-%Td %TH:%TM:%TS %12s %p\n' | sort > "$WORK/rundir_listing.txt"
fi

if [ "$VALID" = "1" ]; then
    echo "=== PUBLISH (validated) -> $PASS_S3/ ==="
    set -e
    aws s3 cp "$RUNDIR" "$PASS_S3/artifact/" --recursive --only-show-errors
    aws s3 cp "$WORK/validation" "$PASS_S3/validation/" --recursive --only-show-errors
    aws s3 cp "$WORK/validation/run_manifest.json" "$PASS_S3/manifest.json" --only-show-errors
    aws s3 cp "$WORK/phase2_step1_sensorized.patched.py" "$PASS_S3/source/phase2_step1_sensorized.py" --only-show-errors
    aws s3 cp "$WORK/patch_report.json" "$PASS_S3/source/patch_report.json" --only-show-errors
    aws s3 cp "$WORK/patch.diff" "$PASS_S3/source/patch.diff" --only-show-errors
    aws s3 cp "$WORK/run.log" "$PASS_S3/logs/run.log" --only-show-errors
    set +e
    LOCAL_N=$(find "$RUNDIR" -type f | wc -l)
    REMOTE_N=$(aws s3 ls "$PASS_S3/artifact/" --recursive | wc -l)
    echo "ARTIFACT_FILES_LOCAL=$LOCAL_N ARTIFACT_FILES_S3=$REMOTE_N"
    if [ "$LOCAL_N" != "$REMOTE_N" ]; then
        STATUS="FAIL_UPLOAD_INCOMPLETE"
        exit 7
    fi
    MSHA="$(sha256sum "$WORK/validation/run_manifest.json" | cut -d' ' -f1)"
    printf '{"run_id":"%s","manifest_sha256":"%s","validated_utc":"%s","release_status":"simulation_artifact_only"}\n' \
        "$RUN_ID" "$MSHA" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$WORK/_VALIDATED.json"
    aws s3 cp "$WORK/_VALIDATED.json" "$PASS_S3/_VALIDATED.json" --only-show-errors   # written last
    echo "S3_RESULT_PREFIX=$PASS_S3/"
    STATUS="PASS"
else
    echo "=== RECORD FAILURE -> $FAIL_S3/ (no artifact under simulation/) ==="
    aws s3 cp "$WORK" "$FAIL_S3/" --recursive --exclude "tools/*" --only-show-errors
    if [ -d "$RUNDIR" ]; then
        aws s3 cp "$RUNDIR" "$FAIL_S3/rundir_small/" --recursive --exclude "*" \
            --include "*.json" --include "*.usda" --include "*.log" --include "*.txt" --only-show-errors
    fi
    echo "S3_RESULT_PREFIX=$FAIL_S3/"
    STATUS="FAIL_VALIDATION"
fi
