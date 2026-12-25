"""Phase 2 Step 2 build: N randomized environments -> spec JSON + USD + Gazebo SDF + validation.

Output layout (run_dir):
  scenes/<scene_id>/scene_spec.json   analytic spec (single source of truth)
  scenes/<scene_id>/scene.usda        Isaac Sim stage (environment + data sensors)
  scenes/<scene_id>/world.sdf         Gazebo Sim 6 world
  scenes/<scene_id>/validation.json   USD re-open + structural checks
  catalog.json                        scene index with sampled parameters
  run_manifest.json                   lineage (configs, hashes, code version, status)
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Dict, Optional

from ..config import config_hash, git_commit, sha256_file, utc_iso, write_json
from .randomize import sample_scene
from .sdf_writer import write_world_sdf
from .usd_writer import validate_scene_usd, write_scene_usd


def scene_seed(base_seed: int, index: int) -> int:
    """Deterministic, well-spread per-scene seed (stable across machines and Python versions)."""
    return (int(base_seed) * 1_000_003 + int(index) * 7_919 + 17) % (2 ** 31 - 1)


def build_environments(env_cfg: Dict, sensors_cfg: Dict, run_dir, count: int, base_seed: int,
                       run_id: str, phase1_baseline: Optional[str] = None, write_sdf: bool = True) -> Dict:
    run_dir = Path(run_dir)
    (run_dir / "scenes").mkdir(parents=True, exist_ok=True)
    catalog, failures = [], []
    stats = Counter()
    for i in range(count):
        seed = scene_seed(base_seed, i)
        spec = sample_scene(env_cfg, seed, scene_id="%s_s%05d" % (run_id, i))
        sdir = run_dir / "scenes" / spec.scene_id
        sdir.mkdir(parents=True, exist_ok=True)
        write_json(sdir / "scene_spec.json", spec.to_dict())
        write_scene_usd(spec, sdir / "scene.usda", sensors_cfg, phase1_baseline=phase1_baseline)
        v = validate_scene_usd(sdir / "scene.usda", spec)
        if write_sdf:
            write_world_sdf(spec, sdir / "world.sdf")
        write_json(sdir / "validation.json", v)
        entry = {"scene_id": spec.scene_id, "index": i, "seed": seed, "params": spec.params,
                 "valid": v["ok"], "usd_sha256": sha256_file(sdir / "scene.usda")}
        catalog.append(entry)
        if not v["ok"]:
            failures.append({"scene_id": spec.scene_id, "errors": v["errors"]})
        stats["wall:" + spec.params["wall_type"]] += 1
        stats["condition:" + spec.params["wall_condition"]] += 1
        stats["lighting:" + spec.params["lighting"]] += 1
        stats["with_person"] += int(spec.params["n_persons"] > 0)
    write_json(run_dir / "catalog.json", {"run_id": run_id, "scenes": catalog})
    manifest = {
        "project": "aerora-adp24-ai", "aircraft": "AD-P24", "phase": "phase2_step2_environment",
        "run_id": run_id, "created_utc": utc_iso(), "code_version": git_commit(),
        "scene_count": count, "valid_scenes": count - len(failures), "failures": failures,
        "base_seed": int(base_seed), "environment_config_sha256": config_hash(env_cfg),
        "sensors_config_sha256": config_hash(sensors_cfg), "environment_config": env_cfg,
        "phase1_baseline_sublayer": phase1_baseline, "coverage_stats": dict(sorted(stats.items())),
        "validated": not failures, "release_status": "simulation_artifact_only",
        "physical_verification": {"geometry": False, "materials": False, "lighting": False},
    }
    write_json(run_dir / "run_manifest.json", manifest)
    return manifest
