"""
TEST DOUBLE - NOT SIMULATION. Never upload outputs of this file as data.

Emulates the observable behaviour of the AD-P24 Phase 2 Step 1 script on the
worker so the patcher, validator and remote orchestration can be exercised
without Isaac Sim:

* authors the Phase 1 baseline prims under /World/AD_P24
* adds an RGB camera, a depth camera, and an OmniLidar-typed prim
* authors UsdSemantics-style labels (semantics:labels:class)
* prints RGB_CAMERA_SENSOR=CREATED / DEPTH_SENSOR=CREATED / LIDAR_SENSOR=CREATED
* calls a metadata helper that passes a Python str as the USD type with two
  positional args -> Boost.Python.ArgumentError: Prim.CreateAttribute(Prim, str, str)
* writes synthetic arrays standing in for annotator output (rgb/depth/lidar)
* emulates Kit: an uncaught exception is logged as
  "[Error] [omni.kit.app._impl] [py stderr]: Traceback ..." and the process
  still exits 0

Output directory: $ADP24_CACHE/runs/adp24_phase2_step1_sensorized
"""
import json
import os
import sys
import traceback
from pathlib import Path

import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics

OUT = Path(os.environ.get("ADP24_CACHE", "/tmp/adp24-cache")) / "runs" / "adp24_phase2_step1_sensorized"


def _usd_type_for(value):
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "double"
    if isinstance(value, (tuple, list)) and len(value) == 3:
        return "double3"
    return "string"


def set_metadata(prim, key, value):
    attr = prim.CreateAttribute("aerora:" + key, _usd_type_for(value))
    attr.Set(value)
    return attr


def label(prim, cls):
    a = prim.CreateAttribute("semantics:labels:class", Sdf.ValueTypeNames.TokenArray)
    a.Set([cls])


def box(stage, path, cls=None):
    p = UsdGeom.Cube.Define(stage, path).GetPrim()
    if cls:
        label(p, cls)
    return p


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    usd = OUT / "phase2_step1_sensorized.usda"
    stage = Usd.Stage.CreateNew(str(usd))
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    UsdGeom.Xform.Define(stage, "/World")
    UsdPhysics.Scene.Define(stage, "/World/PhysicsScene")
    box(stage, "/World/Ground", "ground")
    box(stage, "/World/IndustrialWall", "concrete_wall")
    root = UsdGeom.Xform.Define(stage, "/World/AD_P24").GetPrim()
    label(root, "ad_p24_vehicle")
    for i in range(1, 7):
        UsdGeom.Cylinder.Define(stage, "/World/AD_P24/Motor_%d" % i)
    for p in ("PaintTank", "PaintChannel_1", "PaintChannel_2"):
        box(stage, "/World/AD_P24/" + p)
    UsdGeom.Cylinder.Define(stage, "/World/AD_P24/Nozzle")   # F29: bare, matches the real Phase 1 baseline

    rgb = UsdGeom.Camera.Define(stage, "/World/AD_P24/Sensors/RGBCamera")
    rgb.CreateHorizontalApertureAttr(20.955)
    rgb.CreateVerticalApertureAttr(20.955 * 9 / 16)
    rgb.CreateClippingRangeAttr(Gf.Vec2f(0.1, 100.0))
    print("RGB_CAMERA_SENSOR=CREATED")
    UsdGeom.Camera.Define(stage, "/World/AD_P24/Sensors/DepthCamera")
    print("DEPTH_SENSOR=CREATED")
    lidar = stage.DefinePrim("/World/AD_P24/Sensors/OS1_Lidar", "OmniLidar")
    lidar.CreateAttribute("omni:sensor:Core:numberOfChannels",
                          Sdf.ValueTypeNames.Int).Set(32)
    print("LIDAR_SENSOR=CREATED")

    # Metadata path - the field failure point.
    set_metadata(root, "aircraft_id", "AD-P24")
    set_metadata(root, "rotor_count", 6)
    set_metadata(root, "position_m", (0.0, -2.0, 3.0))
    set_metadata(root, "wall_standoff_m", 2.0)
    set_metadata(root, "physical_validation", False)

    stage.SetDefaultPrim(root)
    stage.GetRootLayer().Save()

    rng = np.random.default_rng(1234)
    frames = OUT / "frames"
    frames.mkdir(exist_ok=True)
    for f in range(3):
        img = rng.integers(0, 255, size=(720, 1280, 3), dtype=np.uint8)
        np.save(frames / ("rgb_%04d.npy" % f), img)
        depth = np.full((720, 1280), 2.0, dtype=np.float32)
        depth[:40] = np.inf  # sky band
        np.save(frames / ("depth_%04d.npy" % f), depth)
        pts = np.column_stack([rng.uniform(-4, 4, 16384), np.zeros(16384), rng.uniform(0, 5, 16384)])
        np.save(frames / ("lidar_%04d.npy" % f), pts.astype(np.float32))
    (OUT / "manifest.json").write_text(json.dumps({"run": "fixture", "frames": 3}), encoding="utf-8")
    print("PHASE2_STEP1_SENSORIZED_COMPLETE")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        for ln in traceback.format_exc().splitlines():
            print("[Error] [omni.kit.app._impl] [py stderr]: " + ln, file=sys.stderr)
        print("[Warning] [simulation_app.simulation_app] SimulationApp.close() was not called explicitly.",
              file=sys.stderr)
    sys.exit(0)  # Kit-like: exit 0 regardless
