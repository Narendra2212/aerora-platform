#!/usr/bin/env bash
set -euo pipefail
ROOT="/opt/dlami/nvme/adp24/workspace/adp24-sim"
CACHE="/opt/dlami/nvme/adp24/isaac-cache"
RUN_ID="train_$(date +%Y%m%d_%H%M%S)"
OUT="$CACHE/runs/$RUN_ID"
mkdir -p "$OUT"
python3 - <<'PY' "$OUT"
import json, os, sys
out=sys.argv[1]
try:
    import tensorflow as tf
    gpus=tf.config.list_physical_devices("GPU")
    payload={"tensorflow":tf.__version__,"gpus":[g.name for g in gpus],"status":"GPU_VISIBLE" if gpus else "CPU_ONLY"}
except Exception as e:
    payload={"status":"ERROR","error":repr(e)}
open(os.path.join(out,"training_smoke.json"),"w").write(json.dumps(payload,indent=2))
print(json.dumps(payload))
PY
aws s3 cp "$OUT/training_smoke.json" "s3://aerora-adp24-273709947018-us-east-1/reports/training/$RUN_ID.json"
