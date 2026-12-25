"""
Aerora AD-P24 Isaac Sim Phase-1 digital-twin skeleton.

Purpose:
- Create a deterministic, headless USD scene.
- Represent the AD-P24 body, six arms/motor pods, paint tank, landing gear,
  industrial wall, and a basic camera.
- This is NOT yet the validated flight-dynamics model.
- Propulsion and control remain separate engineering layers.

Run on the AWS Isaac Sim worker with:
    ./python.sh simulation/isaac/scripts/adp24_scene.py --headless

The script intentionally uses core USD/PhysX authoring so it remains easy
to inspect and extend.
"""

import math
import os
import argparse

from isaacsim import SimulationApp

parser = argparse.ArgumentParser()
parser.add_argument("--headless", action="store_true")
parser.add_argument("--output", default="/opt/dlami/nvme/adp24/isaac-cache/adp24_phase1.usda")
args, _ = parser.parse_known_args()

simulation_app = SimulationApp({
    "headless": True,
    "active_cuda_gpus": [0],
    "multi_gpu": False,
    "fast_shutdown": True,
})

from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics, PhysxSchema


def add_box(stage, path, size, position, color=None, rigid=False):
    cube = UsdGeom.Cube.Define(stage, path)
    cube.CreateSize(1.0)
    cube.AddTranslateOp().Set(Gf.Vec3d(*position))
    cube.AddScaleOp().Set(Gf.Vec3f(*size))

    if color:
        cube.CreateDisplayColorAttr().Set([Gf.Vec3f(*color)])

    if rigid:
        UsdPhysics.CollisionAPI.Apply(cube.GetPrim())
    return cube


def add_cylinder(stage, path, radius, height, position, color=None):
    cyl = UsdGeom.Cylinder.Define(stage, path)
    cyl.CreateRadiusAttr(radius)
    cyl.CreateHeightAttr(height)
    cyl.AddTranslateOp().Set(Gf.Vec3d(*position))
    if color:
        cyl.CreateDisplayColorAttr().Set([Gf.Vec3f(*color)])
    return cyl


stage = Usd.Stage.CreateNew(args.output)

# World / physics.
UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
UsdGeom.SetStageMetersPerUnit(stage, 1.0)

physics = UsdPhysics.Scene.Define(stage, "/World/PhysicsScene")
physics.CreateGravityDirectionAttr().Set(Gf.Vec3f(0.0, 0.0, -1.0))
physics.CreateGravityMagnitudeAttr().Set(9.80665)

# Ground.
ground = add_box(
    stage, "/World/Ground",
    (30.0, 30.0, 0.10),
    (0.0, 0.0, -0.05),
    color=(0.18, 0.18, 0.18),
    rigid=True,
)

# Industrial concrete wall at x=0; vehicle starts at y=-2.
wall = add_box(
    stage, "/World/IndustrialWall",
    (0.20, 8.0, 5.0),
    (0.0, 0.0, 2.5),
    color=(0.55, 0.55, 0.55),
    rigid=True,
)

# AD-P24 root.
root = UsdGeom.Xform.Define(stage, "/World/AD-P24")
root.AddTranslateOp().Set(Gf.Vec3d(0.0, -2.0, 3.0))

# Main body.
body = add_box(
    stage, "/World/AD-P24/Body",
    (0.70, 0.70, 0.22),
    (0.0, 0.0, 0.0),
    color=(0.12, 0.12, 0.14),
)
UsdPhysics.RigidBodyAPI.Apply(body.GetPrim())
mass_api = UsdPhysics.MassAPI.Apply(body.GetPrim())
mass_api.CreateMassAttr(24.0)

# Six radial arms and motor pods.
arm_radius = 0.72
arm_angles_deg = [0, 60, 120, 180, 240, 300]

for i, deg in enumerate(arm_angles_deg, start=1):
    a = math.radians(deg)
    x = math.cos(a) * arm_radius
    y = math.sin(a) * arm_radius

    arm = add_box(
        stage, f"/World/AD-P24/Arm_{i}",
        (arm_radius * 2.0, 0.055, 0.055),
        (x / 2.0, y / 2.0, 0.0),
        color=(0.08, 0.08, 0.09),
    )
    arm.AddRotateZOp().Set(deg)

    motor = add_cylinder(
        stage, f"/World/AD-P24/Motor_{i}",
        0.055, 0.08,
        (x, y, 0.0),
        color=(0.25, 0.25, 0.28),
    )

    rotor = add_cylinder(
        stage, f"/World/AD-P24/Propeller_{i}",
        0.25, 0.012,
        (x, y, 0.06),
        color=(0.04, 0.04, 0.04),
    )

# Paint tank.
tank = add_box(
    stage, "/World/AD-P24/PaintTank",
    (0.36, 0.24, 0.24),
    (0.0, 0.0, -0.22),
    color=(0.20, 0.35, 0.75),
)

# Simple two-channel payload representation.
add_box(
    stage, "/World/AD-P24/PaintSystem/ChannelA",
    (0.12, 0.18, 0.18),
    (-0.12, 0.0, -0.22),
    color=(0.75, 0.75, 0.75),
)
add_box(
    stage, "/World/AD-P24/PaintSystem/ChannelB",
    (0.12, 0.18, 0.18),
    (0.12, 0.0, -0.22),
    color=(0.75, 0.75, 0.75),
)

# Nozzle / gimbal placeholder.
add_cylinder(
    stage, "/World/AD-P24/PaintSystem/Nozzle",
    0.018, 0.12,
    (0.0, 0.0, -0.48),
    color=(0.65, 0.65, 0.65),
)

# Landing gear.
for i, (x, y) in enumerate(
    [(-0.28, -0.28), (0.28, -0.28), (-0.28, 0.28), (0.28, 0.28)], start=1
):
    add_cylinder(
        stage, f"/World/AD-P24/LandingGear_{i}",
        0.025, 0.45,
        (x, y, -0.34),
        color=(0.10, 0.10, 0.10),
    )

# Basic camera, aimed approximately at the wall.
camera = UsdGeom.Camera.Define(stage, "/World/AD-P24/Sensors/RGB_Camera")
camera.AddTranslateOp().Set(Gf.Vec3d(0.0, -1.60, 3.0))
camera.CreateFocalLengthAttr(24.0)

# Metadata documenting the engineering status.
root_prim = root.GetPrim()
root_prim.SetCustomDataByKey("aircraft_id", "AD-P24")
root_prim.SetCustomDataByKey("mtow_kg", 24.0)
root_prim.SetCustomDataByKey("rotor_count", 6)
root_prim.SetCustomDataByKey("static_thrust_target_kgf", 60.0)
root_prim.SetCustomDataByKey("paint_tank_l", 6.0)
root_prim.SetCustomDataByKey("model_status", "phase1_geometry_skeleton")
root_prim.SetCustomDataByKey("physical_validation", False)

stage.SetDefaultPrim(root.GetPrim())
stage.GetRootLayer().Save()

print(f"AD-P24 Phase-1 USD written: {args.output}")

# Give Kit enough frames to flush the stage and renderer.
for _ in range(10):
    simulation_app.update()

simulation_app.close(exit_code=0)
