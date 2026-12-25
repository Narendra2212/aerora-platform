#!/usr/bin/env bash
set -euo pipefail
ROOT="/opt/dlami/nvme/adp24/workspace/adp24-sim"
ISAAC="/opt/dlami/nvme/adp24/isaac-sim"
CACHE="/opt/dlami/nvme/adp24/isaac-cache"
LOG="$CACHE/adp24_mcp_sim_$(date +%Y%m%d_%H%M%S).log"
DURATION="${ADP24_DURATION_S:-10}"
SCENARIO="${ADP24_SCENARIO:-smoke}"

mkdir -p "$CACHE/runs"
export PYTHONUNBUFFERED=1

if [[ "$SCENARIO" == "smoke" || "$SCENARIO" == "digital_twin" ]]; then
  "$ISAAC/kit/python/bin/python3" "$ROOT/simulation/isaac/scripts/adp24_scene.py" \
    --headless --duration "$DURATION" >"$LOG" 2>&1
else
  echo "Unknown scenario: $SCENARIO" >&2
  exit 2
fi

RUN_ID="mcp_$(date +%Y%m%d_%H%M%S)"
MANIFEST="$CACHE/runs/${RUN_ID}.json"
cat >"$MANIFEST" <<EOF
{"run_id":"$RUN_ID","scenario":"$SCENARIO","duration_s":$DURATION,"status":"completed","log":"$LOG"}
EOF

aws s3 cp "$LOG" "s3://aerora-adp24-273709947018-us-east-1/logs/simulation/$RUN_ID.log"
aws s3 cp "$MANIFEST" "s3://aerora-adp24-273709947018-us-east-1/manifests/simulation/$RUN_ID.json"
echo "RUN_ID=$RUN_ID"
