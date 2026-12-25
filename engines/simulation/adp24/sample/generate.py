"""Phase 2 Step 3: synthetic-data generator.

For each randomized scene (Step 2 randomizer, deterministic seed) and each frame of a short
trajectory it writes RGB, depth, semantic, instance, normals, paintable/coated masks, LiDAR,
vehicle state, surface relationship and full lineage metadata (schema v1.1).

Backends:
  geometric  labels + shaded RGB from the analytic raycaster (CPU, runs anywhere; smoke/fallback)
  isaac      labels from the raycaster + photoreal RGB (and a depth cross-check) from Isaac Sim RTX

Sharding: scene i belongs to shard (i % shard_count). Resumable: a sample whose meta.json exists
is skipped (meta.json is written last, atomically).
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np

from .. import __version__
from ..classes import LABEL_SCHEMA_VERSION
from ..config import REPO_ROOT, config_hash, git_commit, load_config, make_run_id, utc_iso, write_json
from ..render.geometric import render_labels, shade_rgb
from ..scene.catalog import scene_seed
from ..scene.randomize import sample_scene
from ..scene.spec import SceneSpec, quat_from_matrix
from ..sensors.models import PinholeCamera, SpinningLidar, camera_optical_pose
from ..surface import surface_relationship
from .writer import write_sample

PHASE1_RUN_ID = "adp24_phase1_20260930_095714"


def advance(spec: SceneSpec, dt: float) -> SceneSpec:
    """Constant-velocity motion of the vehicle for dt seconds (new spec; input unchanged)."""
    s = copy.deepcopy(spec)
    v = np.asarray(s.vehicle.linear_velocity)
    s.vehicle.position = tuple(float(x) for x in np.asarray(s.vehicle.position) + v * dt)
    w = np.asarray(s.vehicle.angular_velocity)
    s.vehicle.yaw_deg = float(s.vehicle.yaw_deg + math.degrees(w[2] * dt))
    return s


def _pose_dict(R, t) -> Dict:
    return {"position_m": [float(v) for v in t], "orientation_wxyz": list(quat_from_matrix(R)),
            "rotation_matrix": np.asarray(R).tolist()}


def build_meta(spec: SceneSpec, frame: int, t_s: float, cam: PinholeCamera, lidar: SpinningLidar, labels: Dict,
               cfgs: Dict, run_id: str, backend: str, simulator_version: str, extra_lineage: Dict) -> Dict:
    Rv = spec.vehicle.R()
    Rc, tc = camera_optical_pose(spec)
    Rl, tl = spec.sensor_pose_world(spec.lidar_mount)
    surf = surface_relationship(spec, labels, cfgs["planning"]["standoff"]["band_m"],
                                cfgs["planning"]["safety"]["max_incidence_deg"])
    sample_id = "%s_f%03d" % (spec.scene_id, frame)
    return {
        "schema_version": "1.1",
        "scenario_id": spec.scene_id,
        "frame_id": int(frame),
        "simulator": "isaac_sim" if backend == "isaac" else "adp24_geometric",
        "timestamp_s": float(t_s),
        "sample_id": sample_id,
        "run_id": run_id,
        "scene_id": spec.scene_id,
        "seed": int(spec.seed),
        "simulator_version": simulator_version,
        "rgb_source": "isaac_rtx" if backend == "isaac" else "geometric_shading",
        "label_source": "adp24_analytic_raycast",
        "code_version": git_commit(),
        "library_version": __version__,
        "label_schema_version": LABEL_SCHEMA_VERSION,
        "product": "AD-P24",
        "sensors": {
            "camera": {"intrinsics": cam.intrinsics_dict(), "T_world_camera_optical": _pose_dict(Rc, tc),
                       "mount_body": spec.camera_mount.__dict__, "rate_hz": cfgs["sensors"]["camera"]["rate_hz"],
                       "timestamp_s": float(t_s)},
            "lidar": dict(lidar.config_dict(), T_world_lidar=_pose_dict(Rl, tl), mount_body=spec.lidar_mount.__dict__,
                          timestamp_s=float(round(t_s * lidar.rate_hz) / lidar.rate_hz)),
        },
        "vehicle_state": dict(_pose_dict(Rv, spec.vehicle.position), yaw_deg=spec.vehicle.yaw_deg,
                              pitch_deg=spec.vehicle.pitch_deg, roll_deg=spec.vehicle.roll_deg,
                              linear_velocity_mps=list(spec.vehicle.linear_velocity),
                              angular_velocity_rps=list(spec.vehicle.angular_velocity),
                              paint_system={"spraying": False, "tank_level_l": None,
                                            "note": "paint actuation is never simulated as autonomous"},
                              source="simulation_ground_truth"),
        "surface_relationship": surf,
        "scene_params": spec.params,
        "lineage": dict({"phase1_baseline_run_id": PHASE1_RUN_ID,
                         "environment_config_sha256": config_hash(cfgs["environment"]),
                         "sensors_config_sha256": config_hash(cfgs["sensors"]),
                         "generation_config_sha256": config_hash(cfgs["generation"]),
                         "planning_config_sha256": config_hash(cfgs["planning"])}, **extra_lineage),
        "physical_verification": {"sensor_calibration": False, "materials": False, "lighting": False,
                                  "vehicle_dynamics": False},
        "created_utc": utc_iso(),
    }


def load_cfgs(env_path=None, sensors_path=None, planning_path=None, generation_path=None, env_override=None) -> Dict:
    c = REPO_ROOT / "configs" / "phase2"
    env = load_config(env_path or c / "environment.yaml", overrides=env_override)
    return {"environment": env, "sensors": load_config(sensors_path or c / "sensors.yaml"),
            "planning": load_config(planning_path or c / "planning.yaml"),
            "generation": load_config(generation_path or c / "generation.yaml")}


def generate(run_dir, cfgs: Dict, scenes: int, base_seed: int, run_id: str, backend: str = "geometric",
             shard_index: int = 0, shard_count: int = 1, renderer=None, scene_offset: int = 0,
             extra_lineage: Optional[Dict] = None, log=print) -> List[Dict]:
    run_dir = Path(run_dir)
    gen = cfgs["generation"]
    cam = PinholeCamera.from_config(cfgs["sensors"]["camera"], scale=float(gen.get("render_scale", 1.0)))
    lidar = SpinningLidar.from_config(cfgs["sensors"]["lidar"])
    sim_version = renderer.version if renderer is not None else "adp24_geometric-%s" % __version__
    if backend == "isaac" and renderer is None:
        raise ValueError("isaac backend requires a renderer")
    metas = []
    index_path = run_dir / ("shard_%03d_of_%03d.jsonl" % (shard_index, shard_count))
    run_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    for i in range(scene_offset, scene_offset + scenes):
        if i % shard_count != shard_index:
            continue
        seed = scene_seed(base_seed, i)
        spec0 = sample_scene(cfgs["environment"], seed, scene_id="%s_s%06d" % (run_id, i))
        sdir = run_dir / "scenes" / spec0.scene_id
        write_json(sdir / "scene_spec.json", spec0.to_dict())
        if renderer is not None:
            from ..scene.usd_writer import write_scene_usd
            write_scene_usd(spec0, sdir / "scene.usda", cfgs["sensors"])
            renderer.load(sdir / "scene.usda")
        for f in range(int(gen["frames_per_scene"])):
            t_s = f * float(gen["frame_stride_s"])
            spec = advance(spec0, t_s)
            sample_id = "%s_f%03d" % (spec.scene_id, f)
            out = run_dir / "samples" / sample_id
            if (out / "meta.json").is_file():
                metas.append(json.loads((out / "meta.json").read_text()))
                continue
            labels = render_labels(spec, cam)
            rng = np.random.default_rng(seed * 1000 + f)
            scan = lidar.scan(spec, rng)
            if renderer is not None:
                rgb, isaac_depth = renderer.render(spec, cam)
                labels["isaac_depth"] = isaac_depth
            else:
                rgb = shade_rgb(spec, cam, labels, shadows=bool(gen.get("shadows", True)), rng=rng)
            meta = build_meta(spec, f, t_s, cam, lidar, labels, cfgs, run_id, backend, sim_version,
                              dict(extra_lineage or {}, shard=[shard_index, shard_count], scene_index=i))
            meta = write_sample(out, rgb, labels, scan, meta)
            metas.append(meta)
            with open(index_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"sample_id": sample_id, "path": "samples/%s" % sample_id,
                                     "scene_id": spec.scene_id}) + "\n")
        log("GEN scene=%d/%d samples=%d elapsed=%.1fs" % (i - scene_offset + 1, scenes, len(metas), time.time() - t0))
    return metas


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    ap.add_argument("--scenes", type=int, default=10)
    ap.add_argument("--scene-offset", type=int, default=0)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--run-id", default=None)
    ap.add_argument("--shard", default="0/1", help="i/K")
    ap.add_argument("--backend", choices=["geometric"], default="geometric",
                    help="isaac backend: use simulation/isaac/scripts/phase2_step3_generate.py")
    ap.add_argument("--render-scale", type=float, default=None)
    ap.add_argument("--frames-per-scene", type=int, default=None)
    ap.add_argument("--env-override", default=None, help="YAML with environment overrides (targeted generation)")
    a = ap.parse_args(argv)
    si, sk = (int(x) for x in a.shard.split("/"))
    cfgs = load_cfgs(env_override=load_config(a.env_override) if a.env_override else None)
    if a.render_scale:
        cfgs["generation"]["render_scale"] = a.render_scale
    if a.frames_per_scene:
        cfgs["generation"]["frames_per_scene"] = a.frames_per_scene
    run_id = a.run_id or make_run_id("synthetic")
    metas = generate(a.out, cfgs, a.scenes, a.seed, run_id, "geometric", si, sk, scene_offset=a.scene_offset,
                     extra_lineage={"env_override": a.env_override})
    print("GEN_RUN_ID=%s GEN_SAMPLES=%d" % (run_id, len(metas)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
