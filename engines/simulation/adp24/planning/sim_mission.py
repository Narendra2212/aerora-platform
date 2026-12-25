"""Offline kinematic painting-mission simulator (no Gazebo / ROS needed).

Closes the loop: simulated OS1-32-like LiDAR (analytic raycaster on a randomized scene) -> RANSAC wall
estimate -> coverage plan -> safety monitor -> SIM-ONLY follower -> ideal kinematic vehicle.
Used for CI-style regression of the planning stack and as the reference the Gazebo run is compared to.
Person detections are taken from LiDAR ground-truth classes ("oracle perception") - this tests the
safety LOGIC, not a perception model.

    python -m adp24.planning.sim_mission --seed 3 --out /tmp/mission
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import sys
from pathlib import Path
from typing import Dict

import numpy as np

from ..classes import CLASS_IDS
from ..config import REPO_ROOT, load_config, utc_iso, write_json
from ..scene.randomize import sample_scene
from ..sensors.models import SpinningLidar
from ..surface import wall_front_plane
from .core import MissionManager, find_clear_start


def lidar_world(spec, lidar: SpinningLidar, rng):
    scan = lidar.scan(spec, rng)
    R, t = spec.sensor_pose_world(spec.lidar_mount)
    pts = scan["points"]
    pw = pts[:, :3] @ R.T + t
    return pw, pts[:, 5].astype(int)


def run_mission(seed: int, env_cfg: Dict, sensors_cfg: Dict, plan_cfg: Dict, dt: float = 0.1,
                max_time_s: float = 1200.0, log=None) -> Dict:
    spec = copy.deepcopy(sample_scene(env_cfg, seed))
    p0, n_true = wall_front_plane(spec)
    W = spec.params["wall_width_m"]
    lidar = SpinningLidar.from_config(sensors_cfg["lidar"])
    rng = np.random.default_rng(seed)
    # pick a clear take-off spot from a high survey scan (test harness only)
    spec.vehicle.position = (0.0, -5.0, 3.0)
    spec.vehicle.yaw_deg, spec.vehicle.pitch_deg, spec.vehicle.roll_deg = 90.0, 0.0, 0.0
    pw0, _ = lidar_world(spec, lidar, rng)
    pos, start_clear = find_clear_start(pw0, x_range=(-W / 2 + 1, W / 2 - 1))
    yaw = math.pi / 2
    mm = MissionManager(plan_cfg, lidar_vfov_max_deg=sensors_cfg["lidar"]["vertical_fov_deg"][1], rng=rng)
    t = 0.0
    standoffs, in_band, paint_samples, painted_len = [], 0, 0, 0.0
    min_true_clear = float("inf")
    band = plan_cfg["standoff"]["band_m"]
    while t < max_time_s and mm.state not in ("DONE", "ABORTED"):
        spec.vehicle.position = tuple(pos)
        spec.vehicle.yaw_deg = math.degrees(yaw)
        pw, cls = lidar_world(spec, lidar, rng)
        persons = pw[cls == CLASS_IDS["person"]]
        vb, yr = mm.step(t, pos, yaw, pw, person_points=persons)
        nonwall = pw[(cls != CLASS_IDS["ground"]) & (np.abs((pw - p0) @ n_true) > 0.10)]
        if len(nonwall):
            min_true_clear = min(min_true_clear, float(np.min(np.linalg.norm(nonwall - pos, axis=1))))
        c, s = math.cos(yaw), math.sin(yaw)
        vw = np.array([c * vb[0] - s * vb[1], s * vb[0] + c * vb[1], vb[2]])
        newpos = pos + vw * dt
        wp, prev = mm.current_waypoints()
        if wp is not None and prev is not None and wp.painting and prev.painting:
            so = float(np.dot(pos - p0, n_true))            # TRUE stand-off (not the estimate)
            paint_samples += 1
            standoffs.append(so)
            yaw_err = abs(math.degrees((wp.yaw - yaw + math.pi) % (2 * math.pi) - math.pi))
            if band[0] <= so <= band[1] and yaw_err < 10:
                in_band += 1
                painted_len += float(np.linalg.norm((newpos - pos)[:2]))
        pos = newpos
        yaw += yr * dt
        t += dt
    plan = mm.plan
    spacing = plan.pass_spacing_m if plan else 0.0
    wall_true_area = W * spec.params["wall_height_m"]
    so = np.array(standoffs) if standoffs else None
    tgt = plan_cfg["standoff"]["target_m"]
    report = {
        "seed": seed, "scene_params": spec.params,
        "start_clearance_m": round(float(start_clear), 2), "time_s": round(t, 1), "final_state": mm.state,
        "events": mm.events, "completed": mm.state == "DONE", "safe_abort": mm.state == "ABORTED",
        "path_waypoints_reached": (mm.follower.i if mm.follower else 0),
        "path_waypoints_total": (len(mm.follower.wps) if mm.follower else 0),
        "planned_coverage_fraction_of_estimated_wall": round(plan.coverage_fraction, 4) if plan else 0.0,
        "achieved_coverage_fraction_of_true_wall": round(painted_len * spacing / wall_true_area, 4) if plan else 0.0,
        "wall_normal_error_deg": round(math.degrees(math.acos(min(1.0, abs(float(np.dot(mm.wall.normal, n_true)))))), 3) if mm.wall else None,
        "standoff_mean_abs_error_m": float(np.mean(np.abs(so - tgt))) if so is not None else None,
        "standoff_in_band_fraction": in_band / max(1, paint_samples),
        "min_clearance_m": min_true_clear,
        "collision": bool(min_true_clear < 0.35),
        "person_detection_source": "lidar_ground_truth_oracle",
        "paint_enabled_ever": False,
    }
    if report["collision"] or mm.state not in ("DONE", "ABORTED"):
        report["status"] = "FAIL"            # collision or timeout
    elif mm.state == "DONE":
        report["status"] = "PASS"
    else:
        report["status"] = "SAFE_ABORT"      # monitor stopped the mission without collision (correct behaviour)
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--count", type=int, default=1)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    c = REPO_ROOT / "configs" / "phase2"
    env, sen, pl = (load_config(c / f) for f in ("environment.yaml", "sensors.yaml", "planning.yaml"))
    reports = [run_mission(a.seed + i, env, sen, pl) for i in range(a.count)]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    summary = {"created_utc": utc_iso(), "missions": reports, "total": len(reports),
               "pass": sum(r["status"] == "PASS" for r in reports),
               "safe_abort": sum(r["status"] == "SAFE_ABORT" for r in reports),
               "fail": sum(r["status"] == "FAIL" for r in reports)}
    write_json(out / "kinematic_missions.json", summary)
    for r in reports:
        print("MISSION seed=%d status=%s state=%s planned=%.2f achieved_true=%.2f standoff_err=%s clear=%.2f events=%s" % (
            r["seed"], r["status"], r["final_state"], r["planned_coverage_fraction_of_estimated_wall"],
            r["achieved_coverage_fraction_of_true_wall"], r["standoff_mean_abs_error_m"], r["min_clearance_m"],
            [e["event"] + (":" + ",".join(e.get("reasons", [])) if e.get("reasons") else "") for e in r["events"]]))
    print("MISSIONS pass=%d safe_abort=%d fail=%d" % (summary["pass"], summary["safe_abort"], summary["fail"]))
    return 0 if summary["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
