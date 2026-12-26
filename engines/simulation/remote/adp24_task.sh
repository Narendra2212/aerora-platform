#!/usr/bin/env bash
# =============================================================================
# Aerora AD-P24 - worker task runner (runs ON the GPU worker via SSM, from a code release dir)
#
#   adp24_task.sh <TASK> <RUN_ID> [KEY=VALUE ...]
#
# Launched by tools/adp24ctl.py (local control plane / MCP). Never edits the Phase 2 Step 1
# working script, never writes simulation/phase1/, never deletes anything (moves aside only).
#
# Every task:
#   * logs to $RUNS/<RUN_ID>/task.log, mirrored to s3://$BUCKET/automation/tasks/<RUN_ID>/task.log
#     (every 60 s while running, and on exit with the final ADP24_TASK_STATUS line)
#   * refuses to write to any S3 prefix that already holds objects or cannot be listed (fail-closed)
#   * publishes "validated" outputs ONLY if the Phase 2 Step 1 gate is satisfied
#     (s3://$BUCKET/simulation/phase2/step1/*/_VALIDATED.json exists) - SMOKE=1 writes to
#     experiments/smoke/ instead and is never consumed as training data.
#
# Tasks: worker_inventory backup_worker restore_isaac persist_isaac step1 step2 pipeline setup_training_env
#        train evaluate export gazebo_planning install_autostop keepalive
# =============================================================================
set -uo pipefail

TASK="${1:?task}"; RUN_ID="${2:?run id}"; shift 2
for kv in "$@"; do
    [[ "$kv" =~ ^[A-Z][A-Z0-9_]*=[A-Za-z0-9_./:,+-]*$ ]] || { echo "ADP24_TASK_STATUS=ABORTED_BAD_ARG"; exit 2; }
    [[ "$kv" == ADP24_* ]] && { echo "ADP24_TASK_STATUS=ABORTED_BAD_ARG (ADP24_* is reserved for the worker environment)"; exit 2; }
    export "$kv"
done
[[ "$RUN_ID" =~ ^adp24_[a-z0-9_]+_[0-9]{8}_[0-9]{6}$ ]] || { echo "ADP24_TASK_STATUS=ABORTED_BAD_RUN_ID"; exit 2; }

BUCKET="${ADP24_BUCKET:-aerora-adp24-273709947018-us-east-1}"
S3="s3://$BUCKET"
RELEASE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ISAAC="${ADP24_ISAAC:-/opt/dlami/nvme/adp24/isaac-sim}"
BASE="${ADP24_BASE:-/opt/dlami/nvme/adp24}"
RUNS="${ADP24_RUNS:-$BASE/runs}"
# venv on the ROOT EBS disk (survives instance stop); /opt/dlami/nvme is instance store (erased on stop - F15)
VENV="${ADP24_VENV:-/opt/adp24/venvs/adp24-tf}"
SMOKE="${SMOKE:-0}"
# persisted copies of the NVMe state on the root EBS disk (task persist_isaac; see remote/adp24_relink.sh)
PERSIST="${ADP24_PERSIST:-/opt/adp24/persist}"
export ADP24_PERSIST="$PERSIST" ADP24_BASE="$BASE"
AUTOSTOP_DIR="${ADP24_AUTOSTOP_DIR:-/opt/adp24/autostop}"
P1_ID="adp24_phase1_20260930_095714"
P1_DIR="$BASE/isaac-cache/runs/$P1_ID"
# Step 1 uses the corrected scene shipped in this release (F31); the S3 baseline above stays untouched
SCENE_ID="adp24_phase1_r2"
SCENE_REL="simulation/isaac/scenes/$SCENE_ID/adp24_phase1.usda"
PERSIST_ITEMS="isaac-sim workspace isaac-cache evidence"
RUN="$RUNS/$RUN_ID"
LOG="$RUN/task.log"
LOG_S3="$S3/automation/tasks/$RUN_ID"
export ADP24_ISAAC="$ISAAC" ADP24_GIT_COMMIT="$(cat "$RELEASE/RELEASE_ID" 2>/dev/null || echo UNKNOWN)"
export PYTHONPATH="$RELEASE${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONUNBUFFERED=1

[ -e "$RUN" ] && { echo "ADP24_TASK_STATUS=ABORTED_RUN_DIR_EXISTS"; exit 2; }
mkdir -p "$RUN" || { echo "ADP24_TASK_STATUS=ABORTED_MKDIR"; exit 2; }
exec > >(tee -a "$LOG") 2>&1

STATUS="ABORTED"
s3_empty() { [ -z "$(aws s3 ls "$1/" --recursive 2>&1 | head -1)" ]; }
need_empty() { s3_empty "$1" || { STATUS="ABORTED_S3_PREFIX_NOT_EMPTY_OR_UNLISTABLE"; echo "PREFIX=$1"; exit 3; }; }
# Step 1 gate: a _VALIDATED.json marker is NOT enough (2026-10-09: a FAILED run published one because Kit's
# app.close() forced exit code 0). Require validation/validation_report.json with "status": "PASS" in the same
# run prefix, and ignore anything under a quarantine prefix.
step1_validated() {
    local k pre
    for k in $(aws s3 ls "$S3/simulation/phase2/step1/" --recursive 2>/dev/null | awk '{print $4}' | grep '/_VALIDATED.json$'); do
        case "$k" in *quarantine*) continue ;; esac
        pre="${k%/_VALIDATED.json}"; pre="${pre#*simulation/phase2/step1/}"
        if aws s3 cp "$S3/simulation/phase2/step1/$pre/validation/validation_report.json" - 2>/dev/null \
            | python3 -c 'import json,sys; sys.exit(0 if json.load(sys.stdin).get("status")=="PASS" else 1)' 2>/dev/null; then
            echo "STEP1_GATE=PASS ($pre)" >&2; return 0
        fi
        echo "STEP1_GATE_REJECTED_MARKER=$pre (validation_report status is not PASS)" >&2
    done
    return 1
}
publish_root() {   # $1 = validated prefix ; echoes the prefix to use (smoke or validated) or aborts
    if [ "$SMOKE" = "1" ]; then echo "$S3/experiments/smoke/$TASK/$RUN_ID"; return 0; fi
    if step1_validated; then echo "$1"; return 0; fi
    echo "GATE=STEP1_NOT_VALIDATED" >&2; return 1
}
py_isaac() { local nr=""; grep -q -- '--no-ros-env' "$ISAAC/python.sh" "$ISAAC/setup_python_env.sh" 2>/dev/null && nr="--no-ros-env"; "$ISAAC/python.sh" $nr "$@"; }
fetch_ds() {   # DATASET_ID [+ SMOKE_PREFIX=experiments/smoke/pipeline/<pipeline run id> for smoke datasets]
    local mp="synthetic/manifests/$DATASET_ID" rp="synthetic/validated"
    if [ -n "${SMOKE_PREFIX:-}" ]; then mp="$SMOKE_PREFIX/manifests"; rp="$(dirname "$SMOKE_PREFIX")"; fi
    py_tf -m adp24.cloud.fetch_dataset --bucket "$BUCKET" --manifest-prefix "$mp" --runs-prefix "$rp" --dest "$DS"
}
# ---- restore helpers: each piece ONLY if missing; follow persist links so restores land on EBS when persisted
restore_isaac_install() {
    if [ -x "$ISAAC/python.sh" ]; then
        echo "ISAAC=present ($ISAAC$([ -L "$ISAAC" ] && echo " -> $(readlink "$ISAAC")"))"; return 0
    fi
    local KEY="${ISAAC_BACKUP_KEY:-}" REAL
    if [ -z "$KEY" ]; then
        KEY="$(aws s3 ls "$S3/automation/worker_backup/isaac/" | awk '{print $4}' | sed 's|.*/||' | grep '\.tar$' | sort | tail -1)"
        [ -n "$KEY" ] && KEY="$S3/automation/worker_backup/isaac/$KEY"
    else
        KEY="$S3/$KEY"
    fi
    [ -n "$KEY" ] || { STATUS="FAIL_NO_ISAAC_BACKUP"; return 5; }
    mkdir -p "$(dirname "$ISAAC")"
    REAL="$(readlink -f "$ISAAC" 2>/dev/null)"; REAL="${REAL:-$ISAAC}"
    [ -e "$REAL" ] && mv "$REAL" "$REAL.incomplete_$RUN_ID"
    mkdir -p "$(dirname "$REAL")"
    echo "Restoring $KEY -> $(dirname "$REAL")"
    aws s3 cp "$KEY" - | tar -xf - -C "$(dirname "$REAL")" || { STATUS="FAIL_RESTORE"; return 5; }
    [ -x "$ISAAC/python.sh" ] || { STATUS="FAIL_RESTORE_NO_LAUNCHER"; return 5; }
    echo "ISAAC=restored ($REAL)"
}
restore_workspace() {
    if [ -d "$BASE/workspace" ]; then echo "WORKSPACE=present (not overwritten)"; return 0; fi
    if [ -z "${WORKSPACE_BACKUP:-}" ]; then
        echo "WORKSPACE=MISSING (pass WORKSPACE_BACKUP=automation/worker_backup/<run>/workspace.tgz)"
        STATUS="FAIL_WORKSPACE_MISSING"; return 5
    fi
    local REAL; REAL="$(readlink -f "$BASE/workspace" 2>/dev/null)"; REAL="${REAL:-$BASE/workspace}"
    mkdir -p "$(dirname "$REAL")"
    aws s3 cp "$S3/$WORKSPACE_BACKUP" - | tar -xzf - -C "$(dirname "$REAL")" || { STATUS="FAIL_WORKSPACE_RESTORE"; return 5; }
    echo "WORKSPACE=restored from $WORKSPACE_BACKUP"
}
restore_phase1() {
    mkdir -p "$BASE/isaac-cache/kit-cache"
    if [ -f "$P1_DIR/adp24_phase1.usda" ]; then echo "PHASE1_BASELINE=present ($P1_DIR)"; return 0; fi
    mkdir -p "$P1_DIR"
    aws s3 cp "$S3/simulation/phase1/$P1_ID/adp24_phase1.usda" "$P1_DIR/adp24_phase1.usda" --only-show-errors || { STATUS="FAIL_PHASE1_RESTORE"; return 5; }
    aws s3 cp "$S3/simulation/phase1/$P1_ID/manifest.json" "$P1_DIR/manifest.json" --only-show-errors || { STATUS="FAIL_PHASE1_RESTORE"; return 5; }
    local WANT GOT
    WANT="$(python3 -c "import json,sys;print(json.load(open(sys.argv[1])).get('artifact_size_bytes',''))" "$P1_DIR/manifest.json")"
    GOT="$(stat -c %s "$P1_DIR/adp24_phase1.usda")"
    [ -z "$WANT" ] || [ "$WANT" = "$GOT" ] || { STATUS="FAIL_PHASE1_SIZE_MISMATCH"; echo "want $WANT got $GOT"; return 5; }
    chmod a-w "$P1_DIR/adp24_phase1.usda"
    echo "PHASE1_BASELINE=restored ($GOT bytes; read-only copy of the immutable S3 checkpoint)"
}
is_ebs() {   # $1 = path; 0 if its backing device chain is EBS and not instance store
    [ "${ADP24_ASSUME_EBS:-0}" = "1" ] && return 0
    local ch; ch="$(lsblk -s -o NAME,MODEL -n "$(findmnt -no SOURCE -T "$1" 2>/dev/null)" 2>/dev/null | tr '\n' ';')"
    echo "BACKING_CHAIN($1)=$ch" >&2
    echo "$ch" | grep -q "Elastic Block Store" && ! echo "$ch" | grep -q "Instance Storage"
}
persist_state() {   # PERSISTED if every NVMe item is a link into $PERSIST
    local it
    for it in $PERSIST_ITEMS; do
        [ -L "$BASE/$it" ] && [ "$(readlink "$BASE/$it")" = "$PERSIST/$it" ] && [ -d "$PERSIST/$it" ] || { echo NOT_PERSISTED; return; }
    done
    echo PERSISTED
}
py_tf() { [ -x "$VENV/bin/python" ] || { STATUS="ABORTED_NO_TF_VENV"; echo "run task setup_training_env first"; exit 4; }; "$VENV/bin/python" "$@"; }

# periodic log mirror; detached from the task's stdout so SSM / callers are not held open by it
( exec >/dev/null 2>&1 </dev/null; while sleep 60; do aws s3 cp "$LOG" "$LOG_S3/task.log" --only-show-errors; done ) &
SYNC_PID=$!
finish() {
    local rc=$?
    kill "$SYNC_PID" 2>/dev/null
    echo "ADP24_TASK_STATUS=$STATUS"
    echo "ADP24_TASK_END_UTC=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    sync; sleep 1
    aws s3 cp "$LOG" "$LOG_S3/task.log" --only-show-errors || echo "LOG_UPLOAD=FAILED"
    exit $rc
}
trap finish EXIT

# JSON mirrors of YAML configs for runtimes without pyyaml (e.g. Isaac Sim's Python); harmless if present
for P in "$VENV/bin/python" python3; do
    "$P" - "$RELEASE" <<'PYEOF' 2>/dev/null && break
import json, pathlib, sys, yaml
for f in pathlib.Path(sys.argv[1], "configs").rglob("*.yaml"):
    m = f.with_name(f.name + ".json")
    if not m.exists():
        m.write_text(json.dumps(yaml.safe_load(f.read_text(encoding="utf-8-sig")) or {}, indent=1))
PYEOF
done

echo "============================================================"
echo "AD-P24 TASK=$TASK RUN_ID=$RUN_ID RELEASE=$ADP24_GIT_COMMIT SMOKE=$SMOKE"
echo "START_UTC=$(date -u +%Y-%m-%dT%H:%M:%SZ) HOST=$(hostname)"
echo "============================================================"
bash "$RELEASE/remote/adp24_relink.sh"      # no-op unless persist_isaac has run; repairs links after a start
echo "WORKER_PERSISTENCE=$(persist_state)"

case "$TASK" in

# ----------------------------------------------------------------------------- inventory (read-only)
worker_inventory)
    {
        echo "== GPU";      nvidia-smi --query-gpu=name,driver_version,memory.total,memory.used --format=csv,noheader 2>&1
        echo "== DISK";     df -h / "$BASE" 2>&1
        echo "== MOUNT";    findmnt -T "$BASE" 2>&1
        echo "== BLOCK";    lsblk -o NAME,TYPE,SIZE,MOUNTPOINT,MODEL 2>&1
        echo "== ISAAC";    cat "$ISAAC/VERSION" 2>&1; ls -la "$ISAAC/python.sh" 2>&1
        echo "== ROS";      ls /opt/ros 2>&1
        echo "== GAZEBO";   (ign gazebo --version 2>&1 | head -3)
        echo "== TF_VENV";  ls "$VENV/bin/python" 2>&1
        echo "== AGE";      uptime -s 2>&1
        echo "== PERSIST";  for it in $PERSIST_ITEMS; do ls -ld "$BASE/$it" 2>&1; done
                            systemctl is-enabled adp24-relink.service 2>&1
        echo "== AUTOSTOP"; cat "$AUTOSTOP_DIR/autostop.conf" 2>&1; systemctl is-active adp24-autostop.timer 2>&1
                            tail -n 5 "$AUTOSTOP_DIR/autostop.log" 2>&1
    } | tee "$RUN/inventory.txt"
    # Instance-store NVMe is erased on stop; EBS survives. Decide from the block-device model(s) under $BASE.
    DEVS="$(lsblk -no PKNAME,NAME "$(findmnt -no SOURCE -T "$BASE" 2>/dev/null)" 2>/dev/null; findmnt -no SOURCE -T "$BASE" 2>/dev/null)"
    MODELS="$(lsblk -o MODEL -dn 2>/dev/null | sort -u | tr '\n' ';')"
    UNDER="$(lsblk -s -o NAME,MODEL -n "$(findmnt -no SOURCE -T "$BASE" 2>/dev/null)" 2>/dev/null | tr '\n' ';')"
    PERSIST_NV="UNKNOWN"
    echo "$UNDER" | grep -q "Instance Storage" && PERSIST_NV="EPHEMERAL_INSTANCE_STORE"
    echo "$UNDER" | grep -q "Elastic Block Store" && [ "$PERSIST_NV" = "UNKNOWN" ] && PERSIST_NV="EBS_PERSISTENT"
    echo "NVME_BACKING_CHAIN=$UNDER"
    echo "NVME_PERSISTENCE=$PERSIST_NV"
    echo "WORKER_PERSISTENCE=$(persist_state) (PERSISTED = Isaac/workspace/cache kept on EBS by persist_isaac)"
    printf '{"run_id":"%s","nvme_persistence":"%s","backing_chain":"%s","all_models":"%s","worker_persistence":"%s"}\n' \
        "$RUN_ID" "$PERSIST_NV" "$UNDER" "$MODELS" "$(persist_state)" > "$RUN/inventory.json"
    aws s3 cp "$RUN/inventory.json" "$S3/reports/worker/$RUN_ID/inventory.json" --only-show-errors
    aws s3 cp "$RUN/inventory.txt" "$S3/reports/worker/$RUN_ID/inventory.txt" --only-show-errors
    STATUS="PASS"
    ;;

# ----------------------------------------------------------------------------- backup (copy only)
backup_worker)
    DEST="$S3/automation/worker_backup/$RUN_ID"; need_empty "$DEST"
    WS="$BASE/workspace"
    # whole workspace (incl. the Phase 2 Step 1 working script + backups), minus bulky scene outputs
    tar -czf "$RUN/workspace.tgz" -C "$BASE" --exclude='*.usd' --exclude='*.usdc' workspace 2>"$RUN/tar_ws.err"
    echo "WORKSPACE_TAR_RC=$? BYTES=$(stat -c %s "$RUN/workspace.tgz" 2>/dev/null)"
    tar -czf "$RUN/evidence.tgz" -C "$BASE" evidence 2>/dev/null
    tar -tzf "$RUN/workspace.tgz" > "$RUN/workspace_listing.txt" || { STATUS="FAIL_TAR"; exit 5; }
    aws s3 cp "$RUN/workspace.tgz" "$DEST/workspace.tgz" --only-show-errors || exit 5
    aws s3 cp "$RUN/workspace_listing.txt" "$DEST/workspace_listing.txt" --only-show-errors
    [ -s "$RUN/evidence.tgz" ] && aws s3 cp "$RUN/evidence.tgz" "$DEST/evidence.tgz" --only-show-errors
    if [ "${ISAAC_INSTALL:-0}" = "1" ]; then
        # tar stream keeps executable bits + symlinks (aws s3 sync would drop both -> unusable restore)
        V="$(cut -d' ' -f1 "$ISAAC/VERSION" 2>/dev/null | tr -c 'A-Za-z0-9._\n-' '_' || echo unknown)"
        KEY="$S3/automation/worker_backup/isaac/isaac-sim-$V.tar"
        if aws s3 ls "$KEY" >/dev/null 2>&1; then
            echo "ISAAC_BACKUP_EXISTS=$KEY (immutable; not overwritten)"
        else
            SZ=$(du -sb "$ISAAC" | cut -f1)
            echo "Streaming Isaac Sim $V ($((SZ/1024/1024)) MiB) -> $KEY"
            tar -C "$(dirname "$ISAAC")" -cf - "$(basename "$ISAAC")" \
                | aws s3 cp - "$KEY" --expected-size $((SZ + SZ/20)) --only-show-errors || { STATUS="FAIL_ISAAC_UPLOAD"; exit 5; }
            printf '{"version":"%s","bytes_on_disk":%s,"source":"%s","created_utc":"%s"}\n' "$V" "$SZ" "$ISAAC" \
                "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$RUN/isaac_backup.json"
            aws s3 cp "$RUN/isaac_backup.json" "$KEY.json" --only-show-errors
        fi
        echo "ISAAC_BACKUP=$KEY"
    fi
    echo "BACKUP_PREFIX=$DEST/"
    STATUS="PASS"
    ;;

# ----------------------------------------------------------------------------- restore Isaac after a stop
restore_isaac)
    # Each piece is restored independently and ONLY if missing (never overwrites live files):
    #   1. Isaac Sim install (tar from automation/worker_backup/isaac/)
    #   2. workspace (WORKSPACE_BACKUP=automation/worker_backup/<run>/workspace.tgz) if $BASE/workspace is absent
    #   3. Phase 1 baseline the Step 1 script reads: isaac-cache/runs/adp24_phase1_20260930_095714/
    # After persist_isaac all three are already present (links to EBS) and this finishes in seconds.
    restore_isaac_install || exit 5
    restore_workspace || exit 5
    restore_phase1 || exit 5
    cat "$ISAAC/VERSION" 2>/dev/null
    STATUS="PASS"
    ;;

# ----------------------------------------------------------------------------- keep Isaac etc. on EBS (one-time)
persist_isaac)
    # Copies Isaac Sim, workspace, isaac-cache (Phase 1 baseline + Kit cache) and evidence from the
    # instance-store NVMe to $PERSIST on the root EBS disk, links the NVMe paths to them and installs a
    # boot unit that re-creates the links after every start. Copy only; nothing is deleted (the NVMe
    # originals are moved aside and vanish with the instance store at the next stop).
    [ "$ISAAC" = "$BASE/isaac-sim" ] || { STATUS="ABORTED_ISAAC_NOT_UNDER_BASE"; echo "ISAAC=$ISAAC"; exit 4; }
    if pgrep -f "isaac-sim/kit/" >/dev/null 2>&1; then STATUS="ABORTED_ISAAC_RUNNING"; exit 4; fi
    mkdir -p "$PERSIST" || { STATUS="ABORTED_MKDIR_PERSIST"; exit 4; }
    is_ebs "$PERSIST" || { STATUS="ABORTED_PERSIST_TARGET_NOT_EBS"; exit 4; }
    NEED=0
    for it in $PERSIST_ITEMS; do
        s="$BASE/$it"; d="$PERSIST/$it"
        [ -d "$d" ] && continue
        if [ -d "$s" ] && [ ! -L "$s" ]; then
            NEED=$((NEED + $(du -sb "$s" | cut -f1)))
        elif [ "$it" = "isaac-sim" ]; then
            T="$(aws s3 ls "$S3/automation/worker_backup/isaac/" | grep '\.tar$' | sort -k4 | tail -1 | awk '{print $3}')"
            NEED=$((NEED + ${T:-0} + ${T:-0} / 20))
        fi
    done
    FREE=$(df -B1 --output=avail "$PERSIST" | tail -1 | tr -d ' ')
    MARGIN=$(( ${ADP24_PERSIST_MARGIN_GB:-15} * 1024 * 1024 * 1024 ))
    echo "PERSIST_TARGET=$PERSIST PERSIST_NEED_GB=$((NEED / 1024**3)) EBS_FREE_GB=$((FREE / 1024**3)) MARGIN_GB=$((MARGIN / 1024**3))"
    if [ "$FREE" -lt $((NEED + MARGIN)) ]; then
        STATUS="ABORTED_INSUFFICIENT_EBS_SPACE"
        echo "Not enough space on the root EBS disk. Growing the volume is a cost change (human approval)."; exit 4
    fi
    for it in $PERSIST_ITEMS; do
        s="$BASE/$it"; d="$PERSIST/$it"; v="${it//-/_}"
        if [ -d "$d" ]; then echo "PERSIST_$v=already_on_ebs"; continue; fi
        if [ -L "$s" ]; then STATUS="ABORTED_UNEXPECTED_LINK_$v"; echo "$s -> $(readlink "$s")"; exit 4; fi
        if [ -d "$s" ]; then
            echo "Copying $s -> $d ($(du -sh "$s" | cut -f1)) ..."
            cp -a "$s" "$d.partial_$RUN_ID" && mv "$d.partial_$RUN_ID" "$d" || { STATUS="FAIL_PERSIST_COPY_$v"; exit 5; }
            echo "PERSIST_$v=copied"
        elif [ "$it" = "isaac-cache" ] || [ "$it" = "evidence" ]; then
            mkdir -p "$d"; echo "PERSIST_$v=created_empty"
        else
            ln -s "$d" "$s"; echo "PERSIST_$v=will_restore_from_s3"     # restore below follows the link onto EBS
        fi
    done
    bash "$RELEASE/remote/adp24_relink.sh" || { STATUS="FAIL_RELINK"; exit 5; }
    restore_isaac_install || exit 5
    restore_workspace || exit 5
    restore_phase1 || exit 5
    is_ebs "$(readlink -f "$ISAAC")" || { STATUS="FAIL_ISAAC_NOT_ON_EBS"; exit 5; }
    if [ "${ADP24_SKIP_SYSTEMD:-0}" = "1" ] || ! command -v systemctl >/dev/null 2>&1; then
        echo "BOOT_RELINK=skipped (no systemd); every task still relinks at start"
    else
        install -D -m 0755 "$RELEASE/remote/adp24_relink.sh" /opt/adp24/bin/adp24_relink.sh || { STATUS="FAIL_BOOT_UNIT"; exit 5; }
        cat > /etc/systemd/system/adp24-relink.service <<UNIT
[Unit]
Description=AD-P24: link persisted Isaac Sim / workspace (root EBS) into the instance-store NVMe paths
After=local-fs.target

[Service]
Type=simple
Environment=ADP24_RELINK_WAIT_S=900
Environment=ADP24_PERSIST=$PERSIST
Environment=ADP24_BASE=$BASE
ExecStart=/opt/adp24/bin/adp24_relink.sh

[Install]
WantedBy=multi-user.target
UNIT
        systemctl daemon-reload && systemctl enable adp24-relink.service >/dev/null 2>&1 \
            && echo "BOOT_RELINK=enabled (adp24-relink.service; disable with: systemctl disable adp24-relink.service)" \
            || { STATUS="FAIL_BOOT_UNIT"; exit 5; }
    fi
    P="$(persist_state)"; echo "WORKER_PERSISTENCE=$P"
    [ "$P" = "PERSISTED" ] || { STATUS="FAIL_NOT_PERSISTED"; exit 5; }
    echo "EBS_FREE_GB_AFTER=$(( $(df -B1 --output=avail "$PERSIST" | tail -1 | tr -d ' ') / 1024**3 ))"
    STATUS="PASS"
    ;;

# ----------------------------------------------------------------------------- Phase 2 Step 1 (v2)
step1)
    # Clean Step 1 implementation from this release (the patched worker script is left untouched).
    # Publishes to simulation/phase2/step1/<RUN_ID>/ ONLY if the validator exit code, its stdout and its
    # validation_report.json all say PASS AND the RGB/depth came from Isaac RTX (not the test pattern).
    SCRIPT="$RELEASE/simulation/isaac/scripts/phase2_step1_sensorized_v2.py"
    P1="$RELEASE/$SCENE_REL"
    if [ ! -x "$ISAAC/python.sh" ]; then
        STATUS="ABORTED_NEEDS_RESTORE"; echo "Isaac Sim is missing: run restore_isaac first"; exit 4
    fi
    WANT="$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['sha256'])" "$(dirname "$P1")/manifest.json" 2>/dev/null)"
    GOT="$(sha256sum "$P1" 2>/dev/null | cut -d' ' -f1)"
    if [ -z "$WANT" ] || [ "$WANT" != "$GOT" ]; then
        STATUS="ABORTED_SCENE_CHECKSUM"; echo "scene $SCENE_ID: want ${WANT:-MISSING} got ${GOT:-MISSING}"; exit 4
    fi
    echo "SCENE=$SCENE_ID SHA256=$GOT"
    BACKEND="${RGB_BACKEND:-isaac}"
    case "$BACKEND" in isaac|test_pattern) ;; *) STATUS="ABORTED_BAD_ARG"; exit 2 ;; esac
    PASS_S3="$S3/simulation/phase2/step1/$RUN_ID"; FAIL_S3="$S3/reports/phase2_step1/$RUN_ID"
    need_empty "$PASS_S3"; need_empty "$FAIL_S3"
    OUT="$RUN/step1"; RLOG="$RUN/step1_run.log"; VAL="$RUN/validation"
    NR=""; grep -q -- '--no-ros-env' "$ISAAC/python.sh" "$ISAAC/setup_python_env.sh" 2>/dev/null && NR="--no-ros-env"
    RUN_START=$(date +%s)
    ( cd "$RELEASE" && timeout "${STEP1_TIMEOUT_S:-2400}" "$ISAAC/python.sh" $NR "$SCRIPT" --phase1 "$P1" --phase1-run-id "$SCENE_ID" --out "$OUT" \
        --run-id "$RUN_ID" --frames "${FRAMES:-3}" --rgb-backend "$BACKEND" ) > "$RLOG" 2>&1
    echo "STEP1_RC=$? (informational only)"
    echo "STEP1_SECONDS=$(( $(date +%s) - RUN_START ))"
    echo "--- step1 run log tail ---"; tail -n 40 "$RLOG"
    py_isaac "$RELEASE/tools/phase2/validate_phase2_step1.py" --run-dir "$OUT" --usd "$OUT/phase2_step1_sensorized.usda" \
        --log "$RLOG" --out-dir "$VAL" --run-id "$RUN_ID" --script "$SCRIPT" --git-commit "$ADP24_GIT_COMMIT" \
        --isaac-root "$ISAAC" --run-start "$RUN_START" --config "$RELEASE/configs/phase2/sensors.yaml" \
        --config "$RELEASE/configs/phase2/environment.yaml" --phase1-run-id "$SCENE_ID" \
        --phase1-s3 "release:$ADP24_GIT_COMMIT/$SCENE_REL#sha256=$GOT" > "$RUN/validator_stdout.txt" 2>&1
    VRC=$?
    grep -E '^(VALIDATION_|CHECK )' "$RUN/validator_stdout.txt"
    V_OUT="$(grep -m1 '^VALIDATION_STATUS=' "$RUN/validator_stdout.txt" | cut -d= -f2)"
    V_JSON="$(python3 -c "import json,sys;print(json.load(open(sys.argv[1])).get('status',''))" "$VAL/validation_report.json" 2>/dev/null)"
    BK="$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['sensors']['rgb']['backend'])" "$OUT/manifest.json" 2>/dev/null)"
    echo "VALIDATION_RC=$VRC VALIDATION_STATUS_STDOUT=${V_OUT:-MISSING} VALIDATION_STATUS_REPORT=${V_JSON:-MISSING} RGB_BACKEND=${BK:-MISSING}"
    if [ "$VRC" = "0" ] && [ "$V_OUT" = "PASS" ] && [ "$V_JSON" = "PASS" ] && [ "$BK" = "isaac_rtx" ]; then
        aws s3 cp "$OUT" "$PASS_S3/artifact/" --recursive --only-show-errors || exit 5
        aws s3 cp "$VAL" "$PASS_S3/validation/" --recursive --only-show-errors || exit 5
        aws s3 cp "$VAL/run_manifest.json" "$PASS_S3/manifest.json" --only-show-errors || exit 5
        aws s3 cp "$SCRIPT" "$PASS_S3/source/phase2_step1_sensorized_v2.py" --only-show-errors || exit 5
        aws s3 cp "$P1" "$PASS_S3/source/$SCENE_ID.usda" --only-show-errors || exit 5
        aws s3 cp "$RLOG" "$PASS_S3/logs/run.log" --only-show-errors || exit 5
        N_LOCAL=$(find "$OUT" -type f | wc -l); N_S3=$(aws s3 ls "$PASS_S3/artifact/" --recursive | wc -l)
        echo "ARTIFACT_FILES_LOCAL=$N_LOCAL ARTIFACT_FILES_S3=$N_S3"
        [ "$N_LOCAL" = "$N_S3" ] || { STATUS="FAIL_UPLOAD_INCOMPLETE"; exit 7; }
        printf '{"run_id":"%s","manifest_sha256":"%s","validated_utc":"%s","implementation":"phase2_step1_sensorized_v2.py","release_status":"simulation_artifact_only"}\n' \
            "$RUN_ID" "$(sha256sum "$VAL/run_manifest.json" | cut -d' ' -f1)" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$RUN/_VALIDATED.json"
        aws s3 cp "$RUN/_VALIDATED.json" "$PASS_S3/_VALIDATED.json" --only-show-errors || exit 5   # written last
        echo "S3_RESULT_PREFIX=$PASS_S3/"
        STATUS="PASS"
    else
        [ "$VRC" = "0" ] && [ "$V_OUT" != "PASS" ] && echo "VALIDATION_EXIT_CODE_DISAGREES=1 - treated as FAIL"
        [ -d "$VAL" ] && aws s3 cp "$VAL" "$FAIL_S3/validation/" --recursive --only-show-errors
        aws s3 cp "$RLOG" "$FAIL_S3/logs/run.log" --only-show-errors
        aws s3 cp "$RUN/validator_stdout.txt" "$FAIL_S3/logs/validator_stdout.txt" --only-show-errors
        [ -d "$OUT" ] && aws s3 cp "$OUT" "$FAIL_S3/rundir_small/" --recursive --exclude "*" --include "*.json" \
            --include "*.usda" --include "rgb/rgb_0000.png" --only-show-errors
        echo "S3_RESULT_PREFIX=$FAIL_S3/"
        if [ "$V_OUT" = "PASS" ] && [ "$V_JSON" = "PASS" ] && [ "$BK" != "isaac_rtx" ]; then
            STATUS="FAIL_NOT_PUBLISHABLE_BACKEND"
        else
            STATUS="FAIL_VALIDATION"
        fi
    fi
    ;;

# ----------------------------------------------------------------------------- Phase 2 Step 2
step2)
    COUNT="${COUNT:-20}"; SEED="${SEED:-1}"
    OUT="$RUN/step2"
    PH1="$BASE/baselines/phase1/adp24_phase1.usda"
    if [ ! -f "$PH1" ]; then
        mkdir -p "$(dirname "$PH1")"
        aws s3 cp "$S3/simulation/phase1/adp24_phase1_20260930_095714/adp24_phase1.usda" "$PH1" --only-show-errors && chmod a-w "$PH1"
    fi
    BL=(); [ -f "$PH1" ] && BL=(--phase1-baseline "$PH1")
    py_isaac "$RELEASE/simulation/isaac/scripts/phase2_step2_environment.py" --count "$COUNT" --seed "$SEED" \
        --out "$OUT" --run-id "$RUN_ID" "${BL[@]}"
    RC=$?
    grep -q '"validated": true' "$OUT/run_manifest.json" 2>/dev/null && OK=1 || OK=0
    if [ "$RC" = "0" ] && [ "$OK" = "1" ]; then
        DEST="$(publish_root "$S3/simulation/phase2/step2/$RUN_ID")" || { STATUS="GATED_STEP1_NOT_VALIDATED"; DEST="$S3/reports/phase2_step2/$RUN_ID"; }
        need_empty "$DEST"
        aws s3 cp "$OUT" "$DEST/" --recursive --only-show-errors || exit 5
        [ "$STATUS" = "ABORTED" ] && STATUS="PASS"
    else
        DEST="$S3/reports/phase2_step2/$RUN_ID"; need_empty "$DEST"
        aws s3 cp "$OUT" "$DEST/" --recursive --only-show-errors
        STATUS="FAIL_VALIDATION"
    fi
    echo "S3_RESULT_PREFIX=$DEST/"
    ;;

# ----------------------------------------------------------------------------- Phase 2 Steps 3-5
pipeline)
    SCENES="${SCENES:-10}"; SEED="${SEED:-1}"; BACKEND="${BACKEND:-isaac}"; WORKERS="${WORKERS:-2}"
    EXTRA=()
    [ -n "${RENDER_SCALE:-}" ] && EXTRA+=(--render-scale "$RENDER_SCALE")
    [ -n "${FRAMES:-}" ] && EXTRA+=(--frames-per-scene "$FRAMES")
    if [ -n "${ENV_OVERRIDE_S3:-}" ]; then
        aws s3 cp "$S3/$ENV_OVERRIDE_S3" "$RUN/env_override.yaml" --only-show-errors || exit 5
        EXTRA+=(--env-override "$RUN/env_override.yaml")
    fi
    # orchestrator + geometric shards run in the tools venv (numpy, pyyaml, pillow);
    # Isaac shards are launched by the orchestrator through isaac-sim/python.sh
    export ADP24_NOROS="$(grep -q -- '--no-ros-env' "$ISAAC/python.sh" 2>/dev/null && echo 1 || echo 0)"
    py_tf -m adp24.pipeline.run all --run-id "$RUN_ID" --runs-root "$RUN/runs" --scenes "$SCENES" --seed "$SEED" \
        --backend "$BACKEND" --workers "$WORKERS" "${EXTRA[@]}"
    RC=$?
    D="$RUN/runs/$RUN_ID"
    PS="$(python3 -c "import json;print(json.load(open('$D/pipeline_summary.json'))['status'])" 2>/dev/null || echo MISSING)"
    echo "PIPELINE_SUMMARY_STATUS=$PS"
    VAL="$S3/validation/synthetic/$RUN_ID"; need_empty "$VAL"
    for f in pipeline_summary.json qa_report.json qa_report.md accepted_index.jsonl; do
        [ -f "$D/$f" ] && aws s3 cp "$D/$f" "$VAL/$f" --only-show-errors
    done
    [ -d "$D/previews" ] && aws s3 cp "$D/previews" "$S3/synthetic/previews/$RUN_ID/" --recursive --only-show-errors
    [ -d "$D/rejected" ] && aws s3 cp "$D/rejected" "$S3/synthetic/rejected/$RUN_ID/" --recursive --only-show-errors
    if [ "$RC" = "0" ] && [ "$PS" = "PASS" ]; then
        DEST="$(publish_root "$S3/synthetic/validated/$RUN_ID")" || { STATUS="GATED_STEP1_NOT_VALIDATED"; }
        if [ "$STATUS" = "GATED_STEP1_NOT_VALIDATED" ]; then
            echo "Accepted samples kept on worker only: $D/samples (Step 1 gate not satisfied; rerun with SMOKE=1 to stage under experiments/smoke/)"
        else
            need_empty "$DEST"
            aws s3 cp "$D/samples" "$DEST/samples/" --recursive --only-show-errors || exit 5
            aws s3 cp "$D/scenes" "$DEST/scenes/" --recursive --only-show-errors || exit 5
            aws s3 cp "$D/accepted_index.jsonl" "$DEST/accepted_index.jsonl" --only-show-errors
            DSID="$(python3 -c "import json;print(json.load(open('$D/dataset/dataset_manifest.json'))['dataset_id'])")"
            MAN="$S3/synthetic/manifests/$DSID"; [ "$SMOKE" = "1" ] && MAN="$DEST/manifests"
            need_empty "$MAN"
            aws s3 cp "$D/dataset" "$MAN/" --recursive --only-show-errors || exit 5
            N_LOCAL=$(find "$D/samples" -type f | wc -l); N_S3=$(aws s3 ls "$DEST/samples/" --recursive | wc -l)
            echo "SAMPLE_FILES_LOCAL=$N_LOCAL SAMPLE_FILES_S3=$N_S3"
            [ "$N_LOCAL" = "$N_S3" ] || { STATUS="FAIL_UPLOAD_INCOMPLETE"; exit 7; }
            printf '{"run_id":"%s","dataset_id":"%s","validated_utc":"%s","smoke":%s}\n' "$RUN_ID" "$DSID" \
                "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$([ "$SMOKE" = 1 ] && echo true || echo false)" > "$D/_VALIDATED.json"
            aws s3 cp "$D/_VALIDATED.json" "$DEST/_VALIDATED.json" --only-show-errors
            echo "DATASET_ID=$DSID"; echo "S3_RESULT_PREFIX=$DEST/"; echo "S3_MANIFEST_PREFIX=$MAN/"
            STATUS="PASS"
        fi
    else
        STATUS="FAIL_$PS"
    fi
    ;;

# ----------------------------------------------------------------------------- training env
setup_training_env)
    [ -x "$VENV/bin/python" ] && { echo "VENV_EXISTS=$VENV"; } || python3 -m venv "$VENV" || exit 5
    # Ubuntu's system python3 ships without ensurepip unless python3.X-venv is installed (run
    # adp24_setup_training_env_20261103_082754 aborted on this). Install it once; it lives on the root EBS.
    if ! python3 -c 'import ensurepip' 2>/dev/null; then
        PYV="$(python3 -c 'import sys;print("%d.%d" % sys.version_info[:2])')"
        echo "ENSUREPIP_MISSING=python$PYV -> apt-get install python$PYV-venv"
        DEBIAN_FRONTEND=noninteractive apt-get install -y -q "python$PYV-venv" || { STATUS="FAIL_APT_VENV"; exit 5; }
    fi
    # a venv is usable only if pip exists; a failed `python3 -m venv` leaves bin/python but no pip
    if [ -x "$VENV/bin/python" ] && [ ! -x "$VENV/bin/pip" ]; then
        echo "VENV_BROKEN=$VENV (no pip) -> recreating"; rm -rf "$VENV"
    fi
    [ -x "$VENV/bin/pip" ] && { echo "VENV_EXISTS=$VENV"; } || python3 -m venv "$VENV" || { STATUS="FAIL_VENV"; exit 5; }
    "$VENV/bin/pip" install --upgrade pip -q
    "$VENV/bin/pip" install -q -r "$RELEASE/training/requirements-worker.txt" || { STATUS="FAIL_PIP"; exit 5; }
    py_tf "$RELEASE/training/adp24_perception/gpu_smoke.py" --out "$RUN/gpu_smoke.json"
    RC=$?
    aws s3 cp "$RUN/gpu_smoke.json" "$S3/reports/training/$RUN_ID/gpu_smoke.json" --only-show-errors
    [ "$RC" = "0" ] && STATUS="PASS" || STATUS="FAIL_GPU_SMOKE"
    ;;

# ----------------------------------------------------------------------------- training
train)
    : "${DATASET_ID:?DATASET_ID=... required}"
    CFG="${TRAIN_CONFIG:-configs/training/perception_multitask.yaml}"
    DS="$BASE/datasets/$DATASET_ID"
    fetch_ds || { STATUS="FAIL_FETCH"; exit 5; }
    DEST="$S3/models/development/$RUN_ID"; need_empty "$DEST"
    py_tf -m training.adp24_perception.train --config "$RELEASE/$CFG" --dataset "$DS/manifest" --data-root "$DS" --out "$RUN/model" \
        --run-id "$RUN_ID" ${EPOCHS:+--epochs "$EPOCHS"} ${MAX_STEPS:+--max-steps "$MAX_STEPS"}
    RC=$?
    aws s3 cp "$RUN/model" "$DEST/" --recursive --only-show-errors || exit 5
    [ "$RC" = "0" ] && STATUS="PASS" || STATUS="FAIL_TRAIN"
    echo "S3_RESULT_PREFIX=$DEST/"
    ;;

# ----------------------------------------------------------------------------- evaluation + failure mining
evaluate)
    : "${MODEL_RUN:?MODEL_RUN=<training run id> required}"; : "${DATASET_ID:?DATASET_ID required}"
    DS="$BASE/datasets/$DATASET_ID"
    fetch_ds || { STATUS="FAIL_FETCH"; exit 5; }
    aws s3 cp "$S3/models/development/$MODEL_RUN/" "$RUN/model/" --recursive --only-show-errors || exit 5
    DEST="$S3/models/development/$MODEL_RUN/evaluation/$RUN_ID"; need_empty "$DEST"
    py_tf -m evaluation.evaluate --model "$RUN/model" --dataset "$DS/manifest" --data-root "$DS" --split "${SPLIT:-test}" --out "$RUN/eval" --run-id "$RUN_ID"
    RC=$?
    aws s3 cp "$RUN/eval" "$DEST/" --recursive --only-show-errors || exit 5
    [ -f "$RUN/eval/targeted_env_override.yaml" ] && aws s3 cp "$RUN/eval/targeted_env_override.yaml" \
        "$S3/experiments/failure_mining/$RUN_ID/targeted_env_override.yaml" --only-show-errors && \
        echo "TARGETED_OVERRIDE_S3=experiments/failure_mining/$RUN_ID/targeted_env_override.yaml"
    [ "$RC" = "0" ] && STATUS="PASS" || STATUS="FAIL_EVAL"
    echo "S3_RESULT_PREFIX=$DEST/"
    ;;

# ----------------------------------------------------------------------------- edge export
export)
    : "${MODEL_RUN:?MODEL_RUN required}"; : "${DATASET_ID:?DATASET_ID required (int8 calibration)}"
    DS="$BASE/datasets/$DATASET_ID"
    fetch_ds || { STATUS="FAIL_FETCH"; exit 5; }
    aws s3 cp "$S3/models/development/$MODEL_RUN/" "$RUN/model/" --recursive --only-show-errors || exit 5
    DEST="$S3/models/development/$MODEL_RUN/export/$RUN_ID"; need_empty "$DEST"
    py_tf -m deployment.export_tflite --model "$RUN/model" --dataset "$DS/manifest" --data-root "$DS" --out "$RUN/export"
    RC=$?
    aws s3 cp "$RUN/export" "$DEST/" --recursive --only-show-errors || exit 5
    [ "$RC" = "0" ] && STATUS="PASS" || STATUS="FAIL_EXPORT"
    echo "S3_RESULT_PREFIX=$DEST/"
    ;;

# ----------------------------------------------------------------------------- Gazebo + ROS 2 planning
gazebo_planning)
    DEST="$S3/experiments/gazebo/$RUN_ID"; need_empty "$DEST"
    bash "$RELEASE/simulation/gazebo/run_planning_mission.sh" "$RUN/gazebo" "${SEED:-1}" "${DURATION:-240}"
    RC=$?
    aws s3 cp "$RUN/gazebo" "$DEST/" --recursive --only-show-errors
    MS="$(python3 -c "import json;print(json.load(open('$RUN/gazebo/mission_report.json'))['status'])" 2>/dev/null || echo MISSING)"
    echo "MISSION_STATUS=$MS"
    [ "$RC" = "0" ] && [ "$MS" = "PASS" ] && STATUS="PASS" || STATUS="FAIL_MISSION_$MS"
    echo "S3_RESULT_PREFIX=$DEST/"
    ;;

# ----------------------------------------------------------------------------- cost control: idle auto-stop
install_autostop)
    # The watchdog ends with `shutdown -h`; EC2 turns that into STOP only if the instance's
    # InstanceInitiatedShutdownBehavior is "stop" (if it were "terminate" the worker would be DELETED).
    # adp24ctl verifies the attribute and passes CONFIRMED_STOP_BEHAVIOR=stop; never set it by hand
    # without checking:  aws ec2 describe-instance-attribute --instance-id <id> --attribute instanceInitiatedShutdownBehavior
    [ "${CONFIRMED_STOP_BEHAVIOR:-}" = "stop" ] || { STATUS="ABORTED_SHUTDOWN_BEHAVIOR_NOT_VERIFIED"; exit 4; }
    IDLE="${IDLE_MIN:-30}"; CAP="${MAX_UPTIME_H:-24}"; GPU="${GPU_BUSY_PCT:-10}"
    [[ "$IDLE" =~ ^[0-9]+$ ]] && [ "$IDLE" -ge 10 ] && [ "$IDLE" -le 240 ] || { STATUS="ABORTED_BAD_ARG (IDLE_MIN 10-240)"; exit 2; }
    [[ "$CAP" =~ ^[0-9]+$ ]] && [ "$CAP" -ge 2 ] && [ "$CAP" -le 72 ] || { STATUS="ABORTED_BAD_ARG (MAX_UPTIME_H 2-72)"; exit 2; }
    [[ "$GPU" =~ ^[0-9]+$ ]] && [ "$GPU" -le 100 ] || { STATUS="ABORTED_BAD_ARG (GPU_BUSY_PCT 0-100)"; exit 2; }
    mkdir -p "$AUTOSTOP_DIR" || exit 5
    cp "$RELEASE/remote/adp24_idle_watchdog.sh" "$AUTOSTOP_DIR/adp24_idle_watchdog.sh" && chmod 0755 "$AUTOSTOP_DIR/adp24_idle_watchdog.sh" || exit 5
    printf 'ENABLED=1\nIDLE_MIN=%s\nMAX_UPTIME_H=%s\nGPU_BUSY_PCT=%s\nBUCKET=%s\nDRY_RUN=0\n' "$IDLE" "$CAP" "$GPU" "$BUCKET" > "$AUTOSTOP_DIR/autostop.conf"
    echo "AUTOSTOP_CONFIG: IDLE_MIN=$IDLE MAX_UPTIME_H=$CAP GPU_BUSY_PCT=$GPU"
    # self-test without shutting down (this task itself counts as busy, so it must report nothing to do)
    ADP24_AUTOSTOP_DIR="$AUTOSTOP_DIR" ADP24_AUTOSTOP_STATE="$RUN/autostop_selftest" ADP24_AUTOSTOP_DRY_RUN=1 \
        bash "$AUTOSTOP_DIR/adp24_idle_watchdog.sh" > "$RUN/autostop_selftest.txt" 2>&1
    grep -q WOULD_STOP "$RUN/autostop_selftest.txt" && { STATUS="FAIL_AUTOSTOP_SELFTEST (would stop while busy)"; cat "$RUN/autostop_selftest.txt"; exit 5; }
    echo "AUTOSTOP_SELFTEST=PASS (busy task detected, no stop)"
    if [ "${ADP24_SKIP_SYSTEMD:-0}" = "1" ] || ! command -v systemctl >/dev/null 2>&1; then
        echo "AUTOSTOP_TIMER=skipped (no systemd)"
    else
        cat > /etc/systemd/system/adp24-autostop.service <<UNIT
[Unit]
Description=AD-P24 idle auto-stop check (cost control)

[Service]
Type=oneshot
Environment=ADP24_AUTOSTOP_DIR=$AUTOSTOP_DIR
ExecStart=$AUTOSTOP_DIR/adp24_idle_watchdog.sh
UNIT
        cat > /etc/systemd/system/adp24-autostop.timer <<UNIT
[Unit]
Description=AD-P24 idle auto-stop check every 5 minutes

[Timer]
OnBootSec=5min
OnUnitActiveSec=5min
AccuracySec=30s

[Install]
WantedBy=timers.target
UNIT
        systemctl daemon-reload && systemctl enable --now adp24-autostop.timer >/dev/null 2>&1 \
            && echo "AUTOSTOP_TIMER=enabled (disable: systemctl disable --now adp24-autostop.timer)" \
            || { STATUS="FAIL_AUTOSTOP_TIMER"; exit 5; }
    fi
    STATUS="PASS"
    ;;

keepalive)
    # Hold off the idle / uptime auto-stop for HOURS (1-72) - for long training or generation runs. HOURS=0 clears.
    H="${HOURS:-}"
    [[ "$H" =~ ^[0-9]+$ ]] && [ "$H" -le 72 ] || { STATUS="ABORTED_BAD_ARG (HOURS 0-72)"; exit 2; }
    mkdir -p "$AUTOSTOP_DIR"
    if [ "$H" = "0" ]; then
        echo 0 > "$AUTOSTOP_DIR/keepalive_until"; echo "KEEPALIVE=cleared"
    else
        UNTIL=$(( $(date +%s) + H * 3600 )); echo "$UNTIL" > "$AUTOSTOP_DIR/keepalive_until"
        echo "KEEPALIVE_UNTIL_UTC=$(date -u -d "@$UNTIL" +%Y-%m-%dT%H:%M:%SZ) (auto-stop paused; it resumes automatically)"
    fi
    STATUS="PASS"
    ;;

*)
    STATUS="ABORTED_UNKNOWN_TASK"; exit 2 ;;
esac
