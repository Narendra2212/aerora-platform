#!/usr/bin/env bash
# =============================================================================
# Aerora AD-P24 - re-link persisted worker state after an instance start.
#
# /opt/dlami/nvme is instance store: it comes back EMPTY after every stop (F15). `persist_isaac`
# keeps the Isaac Sim install, workspace, isaac-cache (Phase 1 baseline, Kit shader cache, run
# outputs) and evidence on the ROOT EBS disk under $PERSIST, and this script points the usual
# NVMe paths at them. Idempotent; never deletes (an unexpected real directory is moved aside).
#
# Runs at boot (systemd unit adp24-relink.service, waits for the NVMe mount) and at the start of
# every adp24_task.sh task.
# =============================================================================
set -u
BASE="${ADP24_BASE:-/opt/dlami/nvme/adp24}"
PERSIST="${ADP24_PERSIST:-/opt/adp24/persist}"
NVME_MNT="${ADP24_NVME_MOUNT:-/opt/dlami/nvme}"
WAIT="${ADP24_RELINK_WAIT_S:-0}"
ITEMS="isaac-sim workspace isaac-cache evidence"

[ -d "$PERSIST" ] || { echo "RELINK=SKIPPED (not persisted: $PERSIST missing)"; exit 0; }
i=0
while [ "$i" -lt "$WAIT" ] && ! mountpoint -q "$NVME_MNT" 2>/dev/null; do sleep 5; i=$((i + 5)); done
mkdir -p "$BASE" || { echo "RELINK=FAIL (cannot create $BASE)"; exit 1; }
STAMP="$(date -u +%Y%m%d_%H%M%S)"
for it in $ITEMS; do
    src="$BASE/$it"; dst="$PERSIST/$it"
    [ -d "$dst" ] || continue
    if [ -L "$src" ]; then
        [ "$(readlink "$src")" = "$dst" ] && { echo "RELINK_${it//-/_}=ok"; continue; }
        mv "$src" "$src.otherlink_$STAMP"
    elif [ -e "$src" ]; then
        mv "$src" "$src.nvme_$STAMP"                  # not deleted; instance store is erased at the next stop
        echo "RELINK_${it//-/_}_WARNING=real directory on NVMe moved aside to $src.nvme_$STAMP"
    fi
    ln -s "$dst" "$src" && echo "RELINK_${it//-/_}=linked"
done
exit 0
