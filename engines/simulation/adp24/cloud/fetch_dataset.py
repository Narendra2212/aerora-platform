"""Fetch a published dataset version from S3 to a local directory (worker-side).

    python -m adp24.cloud.fetch_dataset --bucket B --manifest-prefix synthetic/manifests/<id> \
        --runs-prefix synthetic/validated --dest /opt/dlami/nvme/adp24/datasets/<id>

Result layout:  <dest>/manifest/{dataset_manifest.json, splits/*.jsonl, dataset_card.md}
                <dest>/<run_id>/samples/<sample_id>/...
Only runs listed in the manifest are synced; aws s3 sync makes re-fetches incremental.
Read-only on S3.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


def _aws(*args) -> None:
    r = subprocess.run(["aws", *args, "--only-show-errors"], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("aws %s failed: %s" % (" ".join(args[:3]), (r.stderr or r.stdout).strip()))


def fetch(bucket: str, manifest_prefix: str, runs_prefix: str, dest) -> dict:
    dest = Path(dest)
    _aws("s3", "sync", "s3://%s/%s/" % (bucket, manifest_prefix.strip("/")), str(dest / "manifest") + "/")
    m = json.loads((dest / "manifest" / "dataset_manifest.json").read_text())
    for rid in m["runs"]:
        _aws("s3", "sync", "s3://%s/%s/%s/samples/" % (bucket, runs_prefix.strip("/"), rid),
             str(dest / rid / "samples") + "/")
    missing = 0
    for sp in ("train", "val", "test"):
        f = dest / "manifest" / "splits" / ("%s.jsonl" % sp)
        if f.is_file():
            for line in f.read_text().splitlines():
                if line.strip() and not (dest / json.loads(line)["path"] / "meta.json").is_file():
                    missing += 1
    if missing:
        raise RuntimeError("%d samples referenced by the splits are missing after sync" % missing)
    print("FETCHED_DATASET=%s RUNS=%d DEST=%s" % (m["dataset_id"], len(m["runs"]), dest))
    return m


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bucket", required=True)
    ap.add_argument("--manifest-prefix", required=True)
    ap.add_argument("--runs-prefix", default="synthetic/validated")
    ap.add_argument("--dest", required=True)
    a = ap.parse_args(argv)
    fetch(a.bucket, a.manifest_prefix, a.runs_prefix, a.dest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
