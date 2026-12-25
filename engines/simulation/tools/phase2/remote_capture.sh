#!/usr/bin/env bash
# =============================================================================
# Aerora AD-P24 - Phase 2 Step 1: evidence capture + failure reproduction
#
# Runs ON THE WORKER via SSM (launched by Invoke-ADP24Phase2Step1.ps1 -Mode Capture).
#
# Does NOT modify any source file. Worker state changes are limited to:
#   * a new evidence directory under $EVROOT/phase2_step1/capture_<ID>/
#   * the existing Step 1 run directory is moved aside for the reproduction run
#     and moved back afterwards (the reproduction output is kept as evidence)
# S3 writes go ONLY to a new prefix: automation/phase2_step1/capture/<ID>/
#
# Usage: remote_capture.sh <CAPTURE_ID> <BUCKET> <TOOLS_S3_PREFIX>
# =============================================================================
set -uo pipefail

CAPTURE_ID="${1:?capture id}"
BUCKET="${2:?bucket}"
TOOLS_S3="${3:?tools s3 prefix}"

ISAAC="${ADP24_ISAAC:-/opt/dlami/nvme/adp24/isaac-sim}"
ROOT="${ADP24_ROOT:-/opt/dlami/nvme/adp24/workspace/adp24-sim}"
CACHE="${ADP24_CACHE:-/opt/dlami/nvme/adp24/isaac-cache}"
EVROOT="${ADP24_EVIDENCE_ROOT:-/opt/dlami/nvme/adp24/evidence}"
REPRO_TIMEOUT="${ADP24_REPRO_TIMEOUT:-900}"
STEP1_ARGS="${ADP24_STEP1_ARGS:-}"

SCRIPTS="$ROOT/simulation/isaac/scripts"
STEP1="$SCRIPTS/phase2_step1_sensorized.py"
RUNDIR="$CACHE/runs/adp24_phase2_step1_sensorized"
ASIDE="$RUNDIR.pre_capture_$CAPTURE_ID"
WORK="$EVROOT/phase2_step1/capture_$CAPTURE_ID"
S3P="s3://$BUCKET/automation/phase2_step1/capture/$CAPTURE_ID"
LOG="$WORK/remote_capture.log"

die() { echo "ADP24_CAPTURE_STATUS=ABORTED"; echo "ADP24_CAPTURE_ABORT_REASON=$*"; exit 3; }

[[ "$CAPTURE_ID" =~ ^[A-Za-z0-9_]+$ ]] || die "invalid capture id"
[[ "$S3P" != *"/simulation/phase1/"* ]] || die "refusing phase1 prefix"
# Fail closed: stderr is captured too, so an AccessDenied/network error counts as "not empty".
if [ -n "$(aws s3 ls "$S3P/" --recursive 2>&1 | head -1)" ]; then
    die "S3 prefix already populated or not listable: $S3P"
fi
[ -e "$WORK" ] && die "evidence dir exists: $WORK"
mkdir -p "$WORK" || die "cannot create $WORK"

exec > >(tee -a "$LOG") 2>&1

MOVED_ASIDE=0
REPRO_RAN=0
finish() {
    local rc=$?
    # Reproduction output becomes evidence (move, never delete); then restore original state.
    if [ "$REPRO_RAN" = "1" ] && [ -d "$RUNDIR" ]; then
        mv "$RUNDIR" "$WORK/repro_rundir" && echo "REPRO_RUNDIR_SAVED=$WORK/repro_rundir" \
            || echo "REPRO_RUNDIR_MOVE=FAILED"
    fi
    if [ "$MOVED_ASIDE" = "1" ]; then
        if [ ! -e "$RUNDIR" ]; then
            mv "$ASIDE" "$RUNDIR" && echo "RUNDIR_RESTORED=true"
        else
            echo "RUNDIR_RESTORE=SKIPPED_TARGET_EXISTS original_kept_at=$ASIDE"
        fi
    fi
    sync; sleep 1
    aws s3 cp "$WORK" "$S3P/" --recursive --only-show-errors \
        && echo "S3_CAPTURE_PREFIX=$S3P/" || echo "S3_CAPTURE_UPLOAD=FAILED"
    exit $rc
}
trap finish EXIT

echo "============================================================"
echo "AD-P24 PHASE 2 STEP 1 - CAPTURE + REPRODUCE"
echo "CAPTURE_ID=$CAPTURE_ID"
echo "TIME_UTC=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo "HOST=$(hostname)"
echo "============================================================"

echo "=== ENVIRONMENT ==="
ISAAC_VERSION="$(cat "$ISAAC/VERSION" 2>/dev/null | head -1 || true)"
echo "ISAAC_VERSION_FILE=${ISAAC_VERSION:-UNKNOWN}"
NOROS=""
if grep -q -- '--no-ros-env' "$ISAAC/python.sh" "$ISAAC/setup_python_env.sh" 2>/dev/null; then
    NOROS="--no-ros-env"
fi
echo "NOROS_FLAG_SUPPORTED=$([ -n "$NOROS" ] && echo true || echo false)"
PY() { "$ISAAC/python.sh" $NOROS "$@"; }
echo "ISAAC_PYTHON=$(PY -c 'import sys; print(sys.version.split()[0])' 2>/dev/null | tail -1)"
nvidia-smi --query-gpu=name,driver_version,memory.total,memory.used --format=csv,noheader 2>/dev/null || echo "GPU_QUERY=UNAVAILABLE"
df -h "$CACHE" 2>/dev/null | tail -1

echo "=== SCRIPTS (sha256) ==="
ls -la "$SCRIPTS" 2>&1
( cd "$SCRIPTS" 2>/dev/null && sha256sum -- *.py *.py.* 2>/dev/null ) | tee "$WORK/scripts.sha256"
[ -f "$STEP1" ] || die "Step 1 script missing: $STEP1"
STEP1_SHA="$(sha256sum "$STEP1" | cut -d' ' -f1)"
echo "STEP1_SHA256=$STEP1_SHA"

echo "=== REMOTE MCP SCRIPTS PRESENT? ==="
for s in run_simulation.sh generate_synthetic.sh train_smoke.sh evaluate.sh; do
    [ -f "$ROOT/remote/$s" ] && echo "MCP_REMOTE_$s=PRESENT" || echo "MCP_REMOTE_$s=MISSING"
done

echo "=== EXISTING RUN DIRECTORY ==="
if [ -d "$RUNDIR" ]; then
    find "$RUNDIR" -maxdepth 3 -printf '%TY-%Tm-%Td %TH:%TM %10s %p\n' | sort | head -200 | tee "$WORK/rundir_listing_before.txt"
    [ -f "$RUNDIR/failure.json" ] && { echo "--- failure.json ---"; head -c 4000 "$RUNDIR/failure.json"; echo; }
else
    echo "RUNDIR_ABSENT=$RUNDIR"
fi

echo "=== EVIDENCE SNAPSHOT ==="
mkdir -p "$WORK/scripts"
cp -p "$SCRIPTS"/*.py "$WORK/scripts/" 2>/dev/null
cp -p "$SCRIPTS"/*.py.* "$WORK/scripts/" 2>/dev/null
TAR_EXCL=()
if [ -d "$RUNDIR" ]; then
    SZ=$(du -sb "$RUNDIR" | cut -f1)
    echo "RUNDIR_BYTES=$SZ"
    if [ "$SZ" -gt 2147483648 ]; then
        TAR_EXCL=(--exclude='*.npy' --exclude='*.npz' --exclude='*.png' --exclude='*.exr' --exclude='*.ply' --exclude='*.pcd')
        echo "EVIDENCE_TAR=METADATA_ONLY (run dir > 2 GiB)"
    fi
    tar czf "$WORK/pre_capture_rundir.tgz" "${TAR_EXCL[@]}" -C "$(dirname "$RUNDIR")" "$(basename "$RUNDIR")" \
        && echo "EVIDENCE_TAR=OK"
fi
KITLOGS="$ISAAC/kit/logs/Kit/Isaac-Sim Python/6.1"
mkdir -p "$WORK/kit_logs"
ls -t "$KITLOGS"/kit_*.log 2>/dev/null | head -3 | while read -r f; do cp -p "$f" "$WORK/kit_logs/"; done
echo "KIT_LOGS_COPIED=$(ls "$WORK/kit_logs" | wc -l)"

echo "=== STAGE TOOLS ==="
aws s3 cp "$TOOLS_S3" "$WORK/tools/" --recursive --only-show-errors || die "tool staging failed"
sed -i 's/\r$//' "$WORK/tools/"*.sh 2>/dev/null

echo "=== STATIC SCAN: CreateAttribute call sites (read-only) ==="
PY "$WORK/tools/patch_createattribute.py" --check --file "$STEP1" \
    --report "$WORK/createattr_scan.json" --diff "$WORK/createattr_proposed.diff"
echo "SCAN_RC=$?"
echo "--- proposed diff ---"
cat "$WORK/createattr_proposed.diff" 2>/dev/null

echo "=== REPRODUCE (unmodified script) ==="
if [ -d "$RUNDIR" ]; then
    mv "$RUNDIR" "$ASIDE" && MOVED_ASIDE=1 && echo "RUNDIR_MOVED_ASIDE=$ASIDE"
fi
REPRO_START=$(date +%s)
REPRO_RAN=1
( cd "$ROOT" && timeout "$REPRO_TIMEOUT" "$ISAAC/python.sh" $NOROS "$STEP1" $STEP1_ARGS ) > "$WORK/repro.log" 2>&1
REPRO_RC=$?
echo "REPRO_RC=$REPRO_RC (NOTE: Kit may return 0 after a Python traceback; RC is not evidence)"
echo "REPRO_SECONDS=$(( $(date +%s) - REPRO_START ))"

if grep -qF 'Prim.CreateAttribute(Prim, str, str)' "$WORK/repro.log"; then
    SIG="CREATEATTRIBUTE_STR_TYPE"
elif grep -q 'ArgumentError' "$WORK/repro.log"; then
    SIG="OTHER_ARGUMENTERROR"
elif grep -q 'Traceback (most recent call last)' "$WORK/repro.log"; then
    SIG="OTHER_TRACEBACK"
elif [ "$REPRO_RC" = "124" ]; then
    SIG="TIMEOUT"
else
    SIG="NO_TRACEBACK"
fi
echo "REPRO_SIGNATURE=$SIG"
grep -n -A45 'Traceback (most recent call last)' "$WORK/repro.log" | head -120 > "$WORK/repro_traceback.txt"
echo "--- traceback ---"; cat "$WORK/repro_traceback.txt"
echo "--- sensor sentinels ---"
grep -oE '\b[A-Z0-9_]+_SENSOR=[A-Z_]+\b' "$WORK/repro.log" | sort -u | tee "$WORK/repro_sentinels.txt"

python3 - "$WORK" <<PY
import json, sys
from pathlib import Path
w = Path(sys.argv[1])
scan = {}
try:
    scan = json.loads((w / "createattr_scan.json").read_text())
except Exception as e:
    scan = {"error": str(e)}
status = {
    "capture_id": "$CAPTURE_ID",
    "isaac_version_file": "${ISAAC_VERSION:-UNKNOWN}",
    "noros_supported": bool("$NOROS"),
    "step1_path": "$STEP1",
    "step1_sha256": "$STEP1_SHA",
    "repro_rc": $REPRO_RC,
    "repro_signature": "$SIG",
    "sentinels": [l.strip() for l in (w / "repro_sentinels.txt").read_text().splitlines() if l.strip()],
    "scan_status": scan.get("status"),
    "scan_sites": scan.get("sites", []),
    "rundir": "$RUNDIR",
    "s3_capture_prefix": "$S3P/",
}
(w / "capture_status.json").write_text(json.dumps(status, indent=2))
print("CAPTURE_STATUS_JSON=written")
PY
echo "ADP24_CAPTURE_STATUS=COMPLETE"
