#!/usr/bin/env python3
"""Generate the corrected Phase 1 scene (r2) from the immutable baseline. The baseline is only read.

    python tools/phase1/make_scene_r2.py            # write scene + manifest
    python tools/phase1/make_scene_r2.py --check    # exit 1 if the committed files differ

Faults in the baseline (finding F31) and what r2 does about them:
  * Ground was a 30 m cube reaching z = +14.95 m, so the drone was inside it    -> 30 x 30 x 0.1 m slab
  * Cubes had position and scale in the wrong order, which also scaled
    their positions (wall centre at 12.5 m instead of 2.5 m)                    -> translate, then scale
  * The drone stood on the wall's own line                                      -> 3 m from the wall face
  * The camera looked straight down and had no focal length                     -> mount and view angle from configs
  * Nothing in view had any contrast                                            -> colours and a painted wall area
All geometry is a SIMULATION value. The 3 m distance and the painted area are assumptions.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
SCENES = REPO / "simulation" / "isaac" / "scenes"
BASE_ID, SCENE_ID = "adp24_phase1_20260930_095714", "adp24_phase1_r2"
BASELINE = SCENES / BASE_ID / "adp24_phase1.usda"
BASELINE_SHA256 = "4a21661167715d25a14cbd60ca4cc7ed82fc59ad755d68907bc45bf7ef903dc3"
OUT = SCENES / SCENE_ID
DISTANCE_M = 3.0                                    # vehicle origin to wall face; ASSUMED
WALL_HALF_THICKNESS_M = 0.1
COLOURS = {"/World/Ground": (0.18, 0.18, 0.18), "/World/IndustrialWall": (0.55, 0.55, 0.55),
           "/World/AD_P24/Body": (0.12, 0.12, 0.14)}
PAINTED = "/World/IndustrialWall_PaintedArea"


def lf_bytes(path: Path) -> bytes:
    return Path(path).read_bytes().replace(b"\r\n", b"\n")


def build(out: Path) -> None:
    from pxr import Gf, Usd, UsdGeom

    from adp24.config import load_config

    if hashlib.sha256(lf_bytes(BASELINE)).hexdigest() != BASELINE_SHA256:
        raise SystemExit("the Phase 1 baseline has changed; it must stay exactly as published")
    camera_cfg = load_config(REPO / "configs/phase2/sensors.yaml")["camera"]
    mount = load_config(REPO / "configs/phase2/environment.yaml")["mounts"]["camera"]
    if any(mount.get(k, 0) for k in ("yaw_deg", "pitch_deg", "roll_deg")):
        raise SystemExit("r2 supports only a forward-facing camera mount")

    stage = Usd.Stage.CreateInMemory()
    stage.GetRootLayer().ImportFromString(lf_bytes(BASELINE).decode())
    for prim in stage.Traverse():                   # translate first in the order = scale applied first
        x = UsdGeom.Xformable(prim)
        if x and [o.GetOpName() for o in x.GetOrderedXformOps()] == ["xformOp:scale", "xformOp:translate"]:
            ops = x.GetOrderedXformOps()
            x.SetXformOpOrder([ops[1], ops[0]])

    ground = UsdGeom.Cube(stage.GetPrimAtPath("/World/Ground"))
    ground.GetSizeAttr().Set(1.0)
    ground.AddScaleOp().Set(Gf.Vec3f(30, 30, 0.1))
    stage.GetPrimAtPath("/World/AD_P24").GetAttribute("xformOp:translate").Set(
        Gf.Vec3d(-(DISTANCE_M + WALL_HALF_THICKNESS_M), 0, 3))
    for path, rgb in COLOURS.items():
        UsdGeom.Gprim(stage.GetPrimAtPath(path)).CreateDisplayColorAttr([Gf.Vec3f(*rgb)])

    # A painted part on the drone's left, 5 mm proud of the wall: gives the camera something to see.
    area = UsdGeom.Cube.Define(stage, PAINTED)
    area.CreateSizeAttr(1.0)
    area.AddTranslateOp().Set(Gf.Vec3d(-WALL_HALF_THICKNESS_M, 1.95, 2.45))
    area.AddScaleOp().Set(Gf.Vec3f(0.01, 3.9, 4.9))
    area.CreateDisplayColorAttr([Gf.Vec3f(0.10, 0.30, 0.55)])

    UsdGeom.Xform.Define(stage, "/World/AD_P24/Sensors")
    cam = UsdGeom.Camera(stage.GetPrimAtPath("/World/AD_P24/Sensors/RGBCamera"))
    cam.GetPrim().GetAttribute("xformOp:translate").Set(Gf.Vec3d(*mount["translation"]))
    cam.AddRotateXYZOp().Set(Gf.Vec3f(90, 0, -90))  # USD cameras look along -Z; turn to +X, up = +Z
    aperture = float(camera_cfg["usd_horizontal_aperture_mm"])
    cam.CreateHorizontalApertureAttr(aperture)
    cam.CreateFocalLengthAttr(round(aperture / 2 / math.tan(math.radians(camera_cfg["hfov_deg"]) / 2), 4))

    stage.GetRootLayer().customLayerData = {"adp24_scene_id": SCENE_ID, "adp24_derived_from": BASE_ID}
    out.mkdir(parents=True, exist_ok=True)
    data = stage.GetRootLayer().ExportToString().encode()
    (out / "adp24_phase1.usda").write_bytes(data)
    (out / "manifest.json").write_bytes((json.dumps({
        "scene_id": SCENE_ID, "sha256": hashlib.sha256(data).hexdigest(), "artifact_size_bytes": len(data),
        "derived_from": {"run_id": BASE_ID, "sha256": BASELINE_SHA256},
        "generator": "tools/phase1/make_scene_r2.py", "finding": "F31",
        "assumptions": {"distance_to_wall_m": DISTANCE_M, "camera_mount": mount["translation"],
                        "camera_hfov_deg": camera_cfg["hfov_deg"], "painted_area": "illustrative"},
        "gpu_verified": False, "release_status": "simulation_artifact_only"}, indent=2) + "\n").encode())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true")
    if not ap.parse_args(argv).check:
        build(OUT)
        print("wrote", OUT)
        return 0
    with tempfile.TemporaryDirectory() as t:
        build(Path(t))
        bad = [f.name for f in Path(t).iterdir() if not (OUT / f.name).is_file() or lf_bytes(OUT / f.name) != f.read_bytes()]
    print("DIFFERENT: %s" % bad if bad else "up to date")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
