#!/usr/bin/env python3
"""AD-P24 Phase 2 Step 2 - industrial environment + domain randomization.

Run on the worker (pxr from Isaac Sim 6.1):
    /opt/dlami/nvme/adp24/isaac-sim/python.sh --no-ros-env \
        simulation/isaac/scripts/phase2_step2_environment.py --count 50 --seed 1 --out <run_dir>
Offline (pip install usd-core==25.11 numpy pyyaml):
    python simulation/isaac/scripts/phase2_step2_environment.py --count 5 --out /tmp/step2

Exit 0 only if every scene re-opens and validates. Writes nothing outside --out.
"""
import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))

from adp24.pxr_env import ensure_pxr  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--count", type=int, default=20)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", required=True)
    ap.add_argument("--run-id", default=None)
    ap.add_argument("--env-config", default=str(REPO / "configs/phase2/environment.yaml"))
    ap.add_argument("--sensors-config", default=str(REPO / "configs/phase2/sensors.yaml"))
    ap.add_argument("--phase1-baseline", default=None,
                    help="path to the Phase 1 adp24_phase1.usda (referenced read-only as a sublayer)")
    ap.add_argument("--no-sdf", action="store_true")
    a = ap.parse_args(argv)

    app = ensure_pxr(start_app=True)
    try:
        from adp24.config import load_config, make_run_id
        from adp24.scene.catalog import build_environments
        run_id = a.run_id or make_run_id("phase2_step2")
        m = build_environments(load_config(a.env_config), load_config(a.sensors_config), a.out, a.count,
                               a.seed, run_id, phase1_baseline=a.phase1_baseline, write_sdf=not a.no_sdf)
        print("STEP2_RUN_ID=%s" % run_id)
        print("STEP2_SCENES=%d STEP2_VALID=%d" % (m["scene_count"], m["valid_scenes"]))
        print("STEP2_STATUS=%s" % ("PASS" if m["validated"] else "FAIL"))
        return 0 if m["validated"] else 1
    finally:
        if app is not None:
            # Kit's close() would end the process with exit code 0 and hide failures: exit with the real code.
            import os
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(0 if (locals().get("m") or {}).get("validated") else 1)


if __name__ == "__main__":
    sys.exit(main())
