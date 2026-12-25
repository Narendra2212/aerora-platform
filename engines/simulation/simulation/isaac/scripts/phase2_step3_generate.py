#!/usr/bin/env python3
"""AD-P24 Phase 2 Step 3 - synthetic-data generation with Isaac Sim RTX RGB.

Labels (depth, segmentation, instance, normals, paintable/coated, LiDAR, state, surface) come from
the analytic raycaster; Isaac Sim renders photoreal RGB for the identical scene and a depth image
for the QA cross-check.

    /opt/dlami/nvme/adp24/isaac-sim/python.sh --no-ros-env \
        simulation/isaac/scripts/phase2_step3_generate.py --out <run_dir> --scenes 10 --seed 1 --shard 0/1

STATUS: UNVERIFIED until the first worker run passes QA (adp24.qa) with the depth cross-check.
"""
import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    ap.add_argument("--scenes", type=int, default=10)
    ap.add_argument("--scene-offset", type=int, default=0)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--shard", default="0/1")
    ap.add_argument("--render-scale", type=float, default=None)
    ap.add_argument("--frames-per-scene", type=int, default=None)
    ap.add_argument("--env-override", default=None)
    a = ap.parse_args(argv)

    from adp24.config import load_config
    from adp24.sample.generate import generate, load_cfgs
    from adp24.sensors.models import PinholeCamera

    cfgs = load_cfgs(env_override=load_config(a.env_override) if a.env_override else None)
    if a.render_scale:
        cfgs["generation"]["render_scale"] = a.render_scale
    if a.frames_per_scene:
        cfgs["generation"]["frames_per_scene"] = a.frames_per_scene
    cam = PinholeCamera.from_config(cfgs["sensors"]["camera"], scale=float(cfgs["generation"]["render_scale"]))
    ic = cfgs["generation"]["isaac"]

    from adp24.render.isaac_rgb import IsaacRenderer   # starts SimulationApp
    renderer = IsaacRenderer(cam.width, cam.height, ic["renderer"], ic["rt_subframes"], ic["warmup_frames"])
    try:
        si, sk = (int(x) for x in a.shard.split("/"))
        metas = generate(a.out, cfgs, a.scenes, a.seed, a.run_id, "isaac", si, sk, renderer=renderer,
                         scene_offset=a.scene_offset, extra_lineage={"env_override": a.env_override})
        print("GEN_RUN_ID=%s GEN_SAMPLES=%d GEN_BACKEND=isaac" % (a.run_id, len(metas)), flush=True)
        return 0
    finally:
        # Kit's close() would end the process with exit code 0 and hide failures: exit with the real code.
        import os
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(0 if "metas" in locals() else 1)


if __name__ == "__main__":
    sys.exit(main())
