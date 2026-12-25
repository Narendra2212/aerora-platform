"""World generation and ground-truth scoring for Gazebo planning missions.

    python -m adp24.planning.gazebo_eval make-world --seed S --out DIR
    python -m adp24.planning.gazebo_eval score --scene DIR/scene_spec.json --report DIR/mission_node_report.json \
        --out DIR/mission_report.json

Scoring uses analytic signed distances to the TRUE scene primitives (not the vehicle's own estimates):
clearance, collision, true stand-off during facing passes, achieved coverage of the true wall.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import sys
from pathlib import Path

import numpy as np

from ..classes import CLASS_IDS
from ..config import REPO_ROOT, load_config, write_json
from ..scene.randomize import sample_scene
from ..scene.sdf_writer import write_world_sdf
from ..scene.spec import SceneSpec
from ..sensors.models import SpinningLidar
from ..surface import wall_front_plane
from .core import find_clear_start


def signed_distance(p: np.ndarray, prim) -> np.ndarray:
    p = np.atleast_2d(np.asarray(p, float))
    if prim.kind == "plane":
        return p[:, 2] - float(prim.center[2])
    q = (p - np.asarray(prim.center, float)) @ prim.R()
    if prim.kind == "sphere":
        return np.linalg.norm(q, axis=1) - prim.radius
    if prim.kind == "box":
        d = np.abs(q) - np.asarray(prim.half_extents, float)
    else:   # capped cylinder along local z
        d = np.stack([np.linalg.norm(q[:, :2], axis=1) - prim.radius, np.abs(q[:, 2]) - prim.half_length], 1)
    return np.linalg.norm(np.maximum(d, 0), axis=1) + np.minimum(d.max(1), 0)


def make_world(seed: int, out_dir) -> dict:
    c = REPO_ROOT / "configs" / "phase2"
    env, sen = load_config(c / "environment.yaml"), load_config(c / "sensors.yaml")
    spec = sample_scene(env, seed)
    probe = copy.deepcopy(spec)
    probe.vehicle.position, probe.vehicle.yaw_deg = (0.0, -5.0, 3.0), 90.0
    probe.vehicle.pitch_deg = probe.vehicle.roll_deg = 0.0
    lid = SpinningLidar.from_config(sen["lidar"])
    scan = lid.scan(probe, np.random.default_rng(seed))
    R, t = probe.sensor_pose_world(probe.lidar_mount)
    W = spec.params["wall_width_m"]
    start, clear = find_clear_start(scan["points"][:, :3] @ R.T + t, x_range=(-W / 2 + 1, W / 2 - 1))
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "scene_spec.json", spec.to_dict())
    write_world_sdf(spec, out / "world.sdf", vehicle_start=(float(start[0]), float(start[1]), 0.45, math.pi / 2))
    info = {"seed": seed, "start": [float(v) for v in start], "start_clearance_m": float(clear), "params": spec.params}
    write_json(out / "world_info.json", info)
    return info


def score(scene_path, report_path, out_path, plan_cfg=None) -> dict:
    spec = SceneSpec.from_dict(json.loads(Path(scene_path).read_text()))
    plan_cfg = plan_cfg or load_config(REPO_ROOT / "configs/phase2/planning.yaml")
    res = {"scene_id": spec.scene_id, "seed": spec.seed, "simulation_only": True}
    rp = Path(report_path)
    if not rp.is_file():
        res.update(status="FAIL_NO_REPORT")
        write_json(out_path, res)
        return res
    rep = json.loads(rp.read_text())
    track = np.array(rep.get("track") or [], float)
    res.update(final_state=rep.get("state"), events=rep.get("events"), replans=rep.get("replans"),
               plan=rep.get("plan"), samples=len(track))
    if len(track) < 2:
        res.update(status="FAIL_NO_TRACK")
        write_json(out_path, res)
        return res
    P = track[:, 1:4]
    yaw = track[:, 4]
    solids = [p for p in spec.primitives if p.class_id != CLASS_IDS["ground"]]
    dmin = np.min(np.stack([signed_distance(P, p) for p in solids], 1), axis=1)
    airborne = P[:, 2] > 0.8
    p0, n = wall_front_plane(spec)
    so = (P - p0) @ n
    face_yaw = math.atan2(-n[1], -n[0])
    yaw_err = np.degrees(np.abs((yaw - face_yaw + math.pi) % (2 * math.pi) - math.pi))
    band = plan_cfg["standoff"]["band_m"]
    painting = airborne & (yaw_err < 10) & (so >= band[0]) & (so <= band[1])
    seg = np.linalg.norm(np.diff(P[:, :2], axis=0), axis=1)
    vz = np.abs(np.diff(P[:, 2]))
    painted_len = float(seg[painting[1:] & painting[:-1] & (vz < 0.05)].sum())
    spacing = (rep.get("plan") or {}).get("pass_spacing_m") or 0.0
    wall_area = spec.params["wall_width_m"] * spec.params["wall_height_m"]
    res.update(
        min_clearance_airborne_m=float(dmin[airborne].min()) if airborne.any() else None,
        collision=bool(airborne.any() and dmin[airborne].min() < 0.40),
        max_altitude_m=float(P[:, 2].max()),
        standoff_mean_abs_error_m=float(np.mean(np.abs(so[painting] - plan_cfg["standoff"]["target_m"]))) if painting.any() else None,
        achieved_coverage_fraction_of_true_wall=round(painted_len * spacing / wall_area, 4),
        paint_enabled_ever=bool(rep.get("paint_enabled_ever", False)),
    )
    if res["collision"]:
        res["status"] = "FAIL_COLLISION"
    elif rep.get("state") == "DONE":
        res["status"] = "PASS"
    elif rep.get("state") == "ABORTED":
        res["status"] = "SAFE_ABORT"
    else:
        res["status"] = "FAIL_TIMEOUT"
    write_json(out_path, res)
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make-world")
    m.add_argument("--seed", type=int, required=True)
    m.add_argument("--out", required=True)
    s = sub.add_parser("score")
    s.add_argument("--scene", required=True)
    s.add_argument("--report", required=True)
    s.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "make-world":
        print(json.dumps(make_world(a.seed, a.out)))
        return 0
    r = score(a.scene, a.report, a.out)
    print("MISSION_SCORE=%s" % r["status"])
    return 0 if r["status"] in ("PASS", "SAFE_ABORT") else 1


if __name__ == "__main__":
    sys.exit(main())
