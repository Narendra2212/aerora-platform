#!/usr/bin/env bash
# =============================================================================
# Aerora AD-P24 - worker idle auto-stop (cost control). Runs every 5 min (systemd timer).
#
# The worker shuts itself down (EC2 then STOPS it - verified shutdown behaviour "stop" before install;
# the instance is never terminated) when EITHER
#   * it has been idle for IDLE_MIN minutes, or
#   * it has been up for MAX_UPTIME_H hours (hard cap; extend with the `keepalive` task),
# unless a keep-alive is active (/opt/adp24/autostop/keepalive_until, epoch seconds).
#
# "Busy" = any of: an adp24 task / Phase 2 Step 1 tool running, Isaac Sim (Kit) running, an
# SSM interactive session open, GPU utilisation >= GPU_BUSY_PCT.
# Config: /opt/adp24/autostop/autostop.conf   Disable: systemctl disable --now adp24-autostop.timer
# =============================================================================
set -u
DIR="${ADP24_AUTOSTOP_DIR:-/opt/adp24/autostop}"
CONF="$DIR/autostop.conf"
STATE="${ADP24_AUTOSTOP_STATE:-/run/adp24-autostop}"       # tmpfs: resets at every boot
IDLE_MIN=30; MAX_UPTIME_H=24; GPU_BUSY_PCT=10; ENABLED=1; BUCKET=""; DRY_RUN=0
[ -f "$CONF" ] && . "$CONF"
[ "${ADP24_AUTOSTOP_DRY_RUN:-0}" = "1" ] && DRY_RUN=1        # self-test: never shuts down
[ "$ENABLED" = "1" ] || exit 0
mkdir -p "$STATE" "$DIR"
NOW=$(date +%s)
UP=$(cut -d. -f1 /proc/uptime)
LOG="$DIR/autostop.log"
log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $*" >> "$LOG"; }

busy_reason() {
    pgrep -f "adp24_task.sh" >/dev/null 2>&1 && { echo "adp24_task"; return; }
    pgrep -f "remote_fix.sh|remote_capture.sh" >/dev/null 2>&1 && { echo "phase2_step1_tool"; return; }
    pgrep -f "isaac-sim/kit/" >/dev/null 2>&1 && { echo "isaac_sim"; return; }
    pgrep -f "ssm-session-worker" >/dev/null 2>&1 && { echo "ssm_session"; return; }
    if command -v nvidia-smi >/dev/null 2>&1; then
        local u; u=$(nvidia-smi --query-gpu=utilization.gpu --format=csv,noheader,nounits 2>/dev/null | sort -n | tail -1 | tr -d ' ')
        [ -n "$u" ] && [ "$u" -ge "$GPU_BUSY_PCT" ] 2>/dev/null && { echo "gpu_${u}pct"; return; }
    fi
    echo ""
}

KEEP=0; [ -f "$DIR/keepalive_until" ] && KEEP=$(cat "$DIR/keepalive_until" 2>/dev/null || echo 0)
[ "$KEEP" -gt "$NOW" ] 2>/dev/null && { echo "$NOW" > "$STATE/last_busy"; exit 0; }

REASON="$(busy_reason)"
[ -f "$STATE/last_busy" ] || echo "$NOW" > "$STATE/last_busy"          # boot counts as activity
[ -n "$REASON" ] && echo "$NOW" > "$STATE/last_busy"
IDLE_S=$(( NOW - $(cat "$STATE/last_busy") ))

WHY=""
if [ -z "$REASON" ] && [ "$IDLE_S" -ge $(( IDLE_MIN * 60 )) ]; then
    WHY="idle for $((IDLE_S / 60)) min (limit $IDLE_MIN)"
elif [ "$UP" -ge $(( MAX_UPTIME_H * 3600 )) ]; then
    WHY="uptime $((UP / 3600)) h reached MAX_UPTIME_H=$MAX_UPTIME_H (busy: ${REASON:-no}); use the keepalive task for longer jobs"
fi
[ -n "$WHY" ] || exit 0

MSG="AD-P24 auto-stop: $WHY"
[ "$DRY_RUN" = "1" ] && { log "DRY_RUN would stop: $WHY"; echo "WOULD_STOP: $WHY"; exit 0; }
log "$MSG"
if [ -n "$BUCKET" ]; then
    printf '{"utc":"%s","reason":"%s","uptime_s":%s,"idle_s":%s}\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$WHY" "$UP" "$IDLE_S" \
        | aws s3 cp - "s3://$BUCKET/reports/worker/autostop/$(date -u +%Y%m%d_%H%M%S).json" --only-show-errors 2>/dev/null
fi
sync
shutdown -h +1 "$MSG" >/dev/null 2>&1 || /sbin/shutdown -h +1 "$MSG"
