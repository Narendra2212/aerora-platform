#!/usr/bin/env bash
set -euo pipefail
ROOT="/opt/dlami/nvme/adp24/workspace/adp24-sim"
ISAAC="/opt/dlami/nvme/adp24/isaac-sim"
CACHE="/opt/dlami/nvme/adp24/isaac-cache"
N="${ADP24_SAMPLES:-10}"
SCENARIO="${ADP24_SCENARIO:-industrial_wall}"
RUN_ID="sdg_$(date +%Y%m%d_%H%M%S)"
OUT="$CACHE/synthetic/$RUN_ID"
mkdir -p "$OUT"

"$ISAAC/kit/python/bin/python3" - "$OUT" "$N" "$SCENARIO" <<'PY'
import json, os, sys, time
from pathlib import Path
out=Path(sys.argv[1]); n=int(sys.argv[2]); scenario=sys.argv[3]
# This is an orchestration/manifest smoke path. Full Replicator graph is added
# after the AD-P24 camera/material schema is locked; no fake sensor frames are emitted.
manifest={"run_id":out.name,"scenario":scenario,"requested_samples":n,
          "generated_samples":0,"status":"SCHEMA_READY","timestamp":time.time(),
          "note":"Replicator generation hook; no fabricated frames."}
(out/"manifest.json").write_text(json.dumps(manifest,indent=2))
print(json.dumps(manifest))
PY

aws s3 cp "$OUT/manifest.json" "s3://aerora-adp24-273709947018-us-east-1/manifests/synthetic/$RUN_ID.json"
echo "SYNTHETIC_RUN=$RUN_ID"
