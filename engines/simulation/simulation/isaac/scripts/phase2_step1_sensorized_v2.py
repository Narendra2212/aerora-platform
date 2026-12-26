#!/usr/bin/env python3
"""AD-P24 Phase 2 Step 1 (v2) - sensorized vehicle + RGB / depth / LiDAR + semantic / state / surface metadata.

Clean re-implementation (replaces the patched worker script phase2_step1_sensorized.py, which is
left untouched on the worker). Built from the Phase 1 scene (r2), read-only.

    isaac-sim/python.sh --no-ros-env simulation/isaac/scripts/phase2_step1_sensorized_v2.py \
        --phase1 simulation/isaac/scenes/adp24_phase1_r2/adp24_phase1.usda \
        --out <run_dir> --run-id <id> [--frames 3]

Writes into --out:
    phase2_step1_sensorized.usda       flattened Phase 1 + sensors + labels + typed metadata
    rgb/rgb_NNNN.png (+ .npy)          Isaac RTX RGB (1280x720 simulation target)
    depth/depth_NNNN.npy               Isaac distance_to_image_plane, float32 metres, 0 = invalid
    lidar/lidar_NNNN.npy               (N,5) float32 x,y,z [m, LiDAR frame], intensity, ring
    segmentation/semantic_NNNN.npy     Isaac semantic ids (+ labels json)            (optional)
    crosscheck/analytic_z_NNNN.npy     analytic z-depth for the Isaac-vs-geometry cross-check
    camera_info.json, manifest.json

The external validator (tools/phase2/validate_phase2_step1.py) decides PASS/FAIL; this script's
own STEP1_STATUS line is informational. Exit code is the real one (no Kit close(), see F21).
"""
import argparse
import json
import os
import sys
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))

PHASE1_RUN_ID = "adp24_phase1_r2"     # corrected scene shipped in the release (F31)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--phase1", required=True)
    ap.add_argument("--phase1-run-id", default=PHASE1_RUN_ID, help="scene id recorded in the metadata")
    ap.add_argument("--out", required=True)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--frames", type=int, default=3)
    ap.add_argument("--rgb-backend", choices=("isaac", "test_pattern"), default="isaac")
    ap.add_argument("--renderer", default="RaytracedLighting")
    ap.add_argument("--rt-subframes", type=int, default=8)
    ap.add_argument("--warmup", type=int, default=30)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args(argv)
    rc = 1
    try:
        rc = run(a)
    except Exception:
        traceback.print_exc()
        print("STEP1_STATUS=FAIL")
        rc = 1
    sys.stdout.flush()
    sys.stderr.flush()
    return rc


def run(a) -> int:
    t0 = time.time()
    out = Path(a.out)
    if out.exists() and any(out.iterdir()):
        raise RuntimeError("output dir not empty: %s" % out)
    out.mkdir(parents=True, exist_ok=True)
    from adp24.config import load_config
    sensors = load_config(REPO / "configs/phase2/sensors.yaml")
    mounts = load_config(REPO / "configs/phase2/environment.yaml")["mounts"]
    W, H = int(sensors["camera"]["width"]), int(sensors["camera"]["height"])

    # Isaac must start before omni / replicator imports; pxr authoring below works in either runtime
    if a.rgb_backend == "isaac":
        from adp24.step1.capture import IsaacCapture
        cap = IsaacCapture(W, H, a.renderer, a.rt_subframes, a.warmup)
    else:
        from adp24.step1.capture import TestPatternCapture
        cap = TestPatternCapture(W, H)
        print("STEP1_WARNING=test_pattern backend: output is NOT publishable")

    import numpy as np
    from adp24.sample import png
    from adp24.step1 import build

    usd = out / "phase2_step1_sensorized.usda"
    b = build.build(a.phase1, str(usd), sensors, mounts, a.run_id, a.phase1_run_id, W, H)
    stage, rec = b["stage"], b["record"]
    cam = build.camera_model(stage, W, H)
    print("STEP1_USD=%s PRIMS=%d LABELS=%d" % (usd, rec["prim_count"], len(rec["semantic_labels"])))

    z_ref, exact, _, _ = build.analytic_camera_depth(stage, cam)
    rng = np.random.default_rng(a.seed)
    cap.open(str(usd), build.CAMERA)

    for d in ("rgb", "depth", "lidar", "segmentation", "crosscheck"):
        (out / d).mkdir()
    frames, xcheck = [], []
    for i in range(int(a.frames)):
        f = cap.frame()
        rgb, depth = f["rgb"], f["depth"]
        dmin, dmax = float(sensors["camera"]["depth_min_m"]), float(sensors["camera"]["depth_max_m"])
        depth = np.where(np.isfinite(depth) & (depth >= dmin) & (depth <= dmax), depth, 0.0).astype(np.float32)
        png.write(out / "rgb" / ("rgb_%04d.png" % i), rgb)
        np.save(out / "rgb" / ("rgb_%04d.npy" % i), rgb)       # lossless, decodable without Pillow
        np.save(out / "depth" / ("depth_%04d.npy" % i), depth)
        np.save(out / "crosscheck" / ("analytic_z_%04d.npy" % i), z_ref)
        scan = build.lidar_scan(stage, sensors["lidar"], rng)
        np.save(out / "lidar" / ("lidar_%04d.npy" % i), scan["points"])
        if "semantic" in f:
            np.save(out / "segmentation" / ("semantic_%04d.npy" % i), f["semantic"].astype(np.uint32))
            (out / "segmentation" / ("semantic_labels_%04d.json" % i)).write_text(
                json.dumps(f.get("semantic_info", {}), indent=1, default=str))
        both = (depth > 0) & (z_ref > 0) & exact
        med = float(np.median(np.abs(depth[both] - z_ref[both]))) if both.any() else None
        xcheck.append({"frame": i, "pixels_compared": int(both.sum()), "median_abs_diff_m": med})
        frames.append({"frame": i, "rgb_std": float(rgb.std()), "depth_valid_fraction": float((depth > 0).mean()),
                       "lidar_returns": scan["returns"]})
        print("FRAME %d rgb_std=%.2f depth_valid=%.3f lidar_returns=%d xcheck_median_m=%s" % (
            i, frames[-1]["rgb_std"], frames[-1]["depth_valid_fraction"], scan["returns"], med))
    cap.close()

    ok_rgb = all(f["rgb_std"] > 1.0 for f in frames)
    ok_depth = all(f["depth_valid_fraction"] >= 0.01 for f in frames)
    ok_lidar = all(f["lidar_returns"] > 0 for f in frames)
    print("RGB_SENSOR=%s" % ("OK" if ok_rgb else "FAIL"))
    print("DEPTH_SENSOR=%s" % ("OK" if ok_depth else "FAIL"))
    print("LIDAR_SENSOR=%s" % ("OK" if ok_lidar else "FAIL"))

    (out / "camera_info.json").write_text(json.dumps(cam, indent=1))
    manifest = {
        "project": "aerora-adp24-ai", "aircraft": "AD-P24", "usd_vehicle_prim": build.VEHICLE,
        "phase": "phase2_step1_sensorized", "implementation": "phase2_step1_sensorized_v2.py",
        "run_id": a.run_id, "created_epoch": t0, "seconds": round(time.time() - t0, 1),
        "lineage": {"phase1_run_id": a.phase1_run_id, "phase1_usda": rec["phase1_usda"],
                    "phase1_sha256": rec["phase1_sha256"], "phase1_prim_count": rec["phase1_prim_count"],
                    "method": "flattened read-only copy; baseline file not modified"},
        "changes_vs_phase1": rec["changes"], "camera_adjustment": rec["camera_adjustment"],
        "sensors": {
            "rgb": {"backend": cap.backend, "prim": build.CAMERA, "width": W, "height": H,
                    "renderer": a.renderer if a.rgb_backend == "isaac" else None},
            "depth": {"backend": cap.backend, "annotator": "distance_to_image_plane", "units": "m",
                      "invalid_value": 0.0, "range_m": [sensors["camera"]["depth_min_m"], sensors["camera"]["depth_max_m"]]},
            "lidar": {"prim": build.LIDAR, "backend": "analytic_usd_raycast", "config": sensors["lidar"],
                      "point_fields": ["x", "y", "z", "intensity", "ring"], "frame": "lidar (x fwd, y left, z up)",
                      "pose_world": {"R": scan["R_world_lidar"], "t": scan["t_world"]},
                      "hit_prims": scan["hit_prims"], "approximate_geometry_prims": scan["approximate_geometry_prims"],
                      "note": "NOT an RTX LiDAR; exact only for Cube prims"},
            "semantic_segmentation": {"backend": cap.backend, "present": any((out / "segmentation").iterdir())},
        },
        "semantic_labels": rec["semantic_labels"], "semantic_method": rec["semantic_method"],
        "vehicle_state": rec["vehicle_state"], "surface": rec["surface"],
        "frames": frames, "depth_crosscheck": {"vs": "analytic z-depth on exact (Cube) pixels", "frames": xcheck},
        "sensor_targets_note": "1280x720 RGB, depth 0.10-100 m, OS1-32 20 Hz 512 are SIMULATION TARGETS, "
                               "not physical sensor specifications; nothing is calibrated.",
        "verification": {"physical_geometry_verified": False, "sensor_calibration_verified": False,
                         "flight_dynamics_verified": False},
        "safety": {"ai_direct_motor_control": False, "autonomous_paint_activation": False,
                   "physical_flight_release": False},
        "release_status": "simulation_artifact_only",
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str))
    good = ok_rgb and ok_depth and ok_lidar
    print("STEP1_BACKEND=%s" % cap.backend)
    print("STEP1_STATUS=%s (informational; the validator decides)" % ("PASS" if good else "FAIL"))
    return 0 if good else 1


if __name__ == "__main__":
    code = main()
    os._exit(code)          # never let Kit's shutdown replace the real exit code (F21)
