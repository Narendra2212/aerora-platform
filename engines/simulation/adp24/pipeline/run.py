"""Phase 2 Step 5: one-command synthetic pipeline (runs ON the worker, inside a code release).

    python -m adp24.pipeline.run all --run-id <id> --runs-root <dir> --scenes 100 --seed 11 \
        --backend geometric|isaac --workers 8 [--dataset-id <id>] [--env-override targeted.yaml]

Stages: generate (sharded, parallel) -> QA (reject, never delete) -> previews -> dataset version
(scene-seed splits, leakage checks, card) -> pipeline_summary.json (PASS/FAIL + counts).
S3 publication is done by remote/adp24_task.sh, gated on this summary and on the Step 1 gate.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from ..config import REPO_ROOT, load_config, make_run_id, utc_iso, write_json


def _generate(a, run_dir: Path) -> int:
    procs = []
    isaac_py = os.environ.get("ADP24_ISAAC", "/opt/dlami/nvme/adp24/isaac-sim") + "/python.sh"
    for i in range(a.workers):
        if a.backend == "geometric":
            cmd = [sys.executable, "-m", "adp24.sample.generate", "--out", str(run_dir), "--scenes", str(a.scenes),
                   "--seed", str(a.seed), "--run-id", a.run_id, "--shard", "%d/%d" % (i, a.workers)]
        else:
            cmd = [isaac_py] + (["--no-ros-env"] if os.environ.get("ADP24_NOROS") == "1" else []) + [
                str(REPO_ROOT / "simulation/isaac/scripts/phase2_step3_generate.py"), "--out", str(run_dir),
                "--scenes", str(a.scenes), "--seed", str(a.seed), "--run-id", a.run_id,
                "--shard", "%d/%d" % (i, a.workers)]
        if a.env_override:
            cmd += ["--env-override", a.env_override]
        if a.render_scale:
            cmd += ["--render-scale", str(a.render_scale)]
        if a.frames_per_scene:
            cmd += ["--frames-per-scene", str(a.frames_per_scene)]
        log = open(run_dir / ("gen_shard_%02d.log" % i), "w")
        env = dict(os.environ, PYTHONPATH=str(REPO_ROOT) + os.pathsep + os.environ.get("PYTHONPATH", ""),
                   OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
        procs.append((i, subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=str(REPO_ROOT), env=env), log))
        if a.backend == "isaac":
            time.sleep(20)   # stagger Kit start-up
    rc = 0
    for i, p, log in procs:
        r = p.wait()
        log.close()
        print("GEN_SHARD=%d RC=%d" % (i, r), flush=True)
        rc = rc or r
    return rc


def cmd_all(a) -> int:
    from ..dataset.build import build_dataset
    from ..qa.preview import write_preview
    from ..qa.qa import run_qa
    run_dir = Path(a.runs_root) / a.run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    qa_cfg = load_config(REPO_ROOT / "configs/phase2/qa.yaml")
    t0 = time.time()
    summary = {"run_id": a.run_id, "started_utc": utc_iso(), "backend": a.backend, "scenes": a.scenes,
               "seed": a.seed, "workers": a.workers, "env_override": a.env_override, "stages": {}}
    rc = _generate(a, run_dir)
    n_gen = len(list((run_dir / "samples").glob("*/meta.json"))) if (run_dir / "samples").is_dir() else 0
    summary["stages"]["generate"] = {"rc": rc, "samples": n_gen, "seconds": round(time.time() - t0, 1)}
    if rc != 0 or n_gen == 0:
        summary["status"] = "FAIL_GENERATE"
        write_json(run_dir / "pipeline_summary.json", summary)
        print("PIPELINE_STATUS=%s" % summary["status"])
        return 2
    rep = run_qa(run_dir, qa_cfg)
    summary["stages"]["qa"] = {k: rep[k] for k in ("total", "accepted", "rejected", "rejection_reasons", "status")}
    acc_frac = rep["accepted"] / max(1, rep["total"])
    samples = sorted(p for p in (run_dir / "samples").iterdir() if p.is_dir())[:8]
    if samples:
        (run_dir / "previews").mkdir(exist_ok=True)
        write_preview(samples, run_dir / "previews" / "contact_sheet.png")
    if rep["accepted"] == 0:
        summary["status"] = "FAIL_QA"
    else:
        ds_id = a.dataset_id or ("adp24_ds_" + a.run_id.split("adp24_", 1)[-1])
        prev = json.loads(Path(a.previous_manifest).read_text()) if a.previous_manifest else None
        m = build_dataset(a.runs_root, [a.run_id], run_dir / "dataset", ds_id, qa_cfg["splits"], prev)
        summary["stages"]["dataset"] = {"dataset_id": ds_id, "counts": m["counts"], "scenes": m["scenes"]}
        summary["status"] = "PASS" if acc_frac >= a.min_accept_fraction else "FAIL_ACCEPT_RATE"
    summary["accept_fraction"] = round(acc_frac, 4)
    summary["finished_utc"] = utc_iso()
    summary["seconds"] = round(time.time() - t0, 1)
    write_json(run_dir / "pipeline_summary.json", summary)
    print("PIPELINE_ACCEPTED=%d PIPELINE_REJECTED=%d" % (rep["accepted"], rep["rejected"]))
    print("PIPELINE_STATUS=%s" % summary["status"], flush=True)
    return 0 if summary["status"] == "PASS" else 3


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("all")
    p.add_argument("--run-id", default=None)
    p.add_argument("--runs-root", required=True)
    p.add_argument("--scenes", type=int, default=10)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--backend", choices=["geometric", "isaac"], default="geometric")
    p.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    p.add_argument("--dataset-id", default=None)
    p.add_argument("--previous-manifest", default=None)
    p.add_argument("--env-override", default=None)
    p.add_argument("--render-scale", type=float, default=None)
    p.add_argument("--frames-per-scene", type=int, default=None)
    p.add_argument("--min-accept-fraction", type=float, default=0.9)
    a = ap.parse_args(argv)
    a.run_id = a.run_id or make_run_id("synthetic")
    return cmd_all(a)


if __name__ == "__main__":
    sys.exit(main())
