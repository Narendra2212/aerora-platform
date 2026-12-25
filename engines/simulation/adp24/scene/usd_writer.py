"""SceneSpec -> USD stage (Isaac Sim 6.1 / pxr 0.25.11 compatible, pxr-only APIs).

Design rules (lessons from Phase 2 Step 1):
  * every custom attribute is created with an explicit Sdf.ValueTypeNames type (never a str);
  * prim names are USD-safe (product "AD-P24" -> prim "AD_P24");
  * the Phase 1 baseline is REFERENCED READ-ONLY as a sublayer (never modified, never copied);
    its reference wall / ground are deactivated with 'over' opinions in the stronger layer.

Semantic labels are authored twice for compatibility across Isaac Sim releases:
  * legacy Semantics schema attributes  semantic:Semantics:params:semanticType/Data
  * UsdSemantics LabelsAPI attribute    semantics:labels:class
plus explicit adp24:* attributes (classId, instanceId, paintable, condition) used by QA.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Dict, Optional

import numpy as np

from ..classes import CLASS_NAMES
from .spec import Primitive, SceneSpec, SensorMount

# body frame (x fwd, y left, z up) -> USD camera frame (looks down -Z, +Y up): columns = USD axes in body
BODY_TO_USD_CAMERA = np.array([[0.0, 0.0, -1.0],
                               [-1.0, 0.0, 0.0],
                               [0.0, 1.0, 0.0]])

DEFAULT_LIGHT_SCALE = {"distant": 2500.0, "dome": 600.0, "point": 250000.0}   # ASSUMED; tune on worker


def _pxr():
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade  # noqa: F401
    return Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade


def _matrix(R: np.ndarray, t) -> "Gf.Matrix4d":
    Gf = _pxr()[0]
    R = np.asarray(R, float)
    t = np.asarray(t, float)
    # Gf uses row vectors (p' = p * M): upper-left block is R^T, translation in the last row.
    return Gf.Matrix4d(R[0, 0], R[1, 0], R[2, 0], 0.0,
                       R[0, 1], R[1, 1], R[2, 1], 0.0,
                       R[0, 2], R[1, 2], R[2, 2], 0.0,
                       t[0], t[1], t[2], 1.0)


def _set_xform(prim_xformable, R, t, scale=None):
    Gf = _pxr()[0]
    prim_xformable.ClearXformOpOrder()
    prim_xformable.AddTransformOp().Set(_matrix(R, t))
    if scale is not None:
        prim_xformable.AddScaleOp().Set(Gf.Vec3f(*[float(s) for s in scale]))


def _attr(prim, name, vtype, value):
    a = prim.CreateAttribute(name, vtype)   # vtype is ALWAYS an Sdf.ValueTypeName
    a.Set(value)
    return a


def _label(prim, p: Primitive):
    Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade = _pxr()
    name = CLASS_NAMES[p.class_id]
    _attr(prim, "semantic:Semantics:params:semanticType", Sdf.ValueTypeNames.String, "class")
    _attr(prim, "semantic:Semantics:params:semanticData", Sdf.ValueTypeNames.String, name)
    _attr(prim, "semantics:labels:class", Sdf.ValueTypeNames.TokenArray, [name])
    _attr(prim, "adp24:classId", Sdf.ValueTypeNames.Int, int(p.class_id))
    _attr(prim, "adp24:instanceId", Sdf.ValueTypeNames.Int, int(p.instance_id))
    _attr(prim, "adp24:paintable", Sdf.ValueTypeNames.Bool, bool(p.is_paintable))
    _attr(prim, "adp24:condition", Sdf.ValueTypeNames.String, p.material.condition)
    schemas = prim.GetMetadata("apiSchemas") or Sdf.TokenListOp()
    items = list(schemas.prependedItems)
    for s in ("SemanticsAPI:Semantics", "SemanticsLabelsAPI:class"):
        if s not in items:
            items.append(s)
    schemas.prependedItems = items
    prim.SetMetadata("apiSchemas", schemas)


def _material(stage, path: str, albedo, roughness, metallic):
    Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade = _pxr()
    mat = UsdShade.Material.Define(stage, path)
    sh = UsdShade.Shader.Define(stage, path + "/Shader")
    sh.CreateIdAttr("UsdPreviewSurface")
    sh.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*[float(c) for c in albedo]))
    sh.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(float(roughness))
    sh.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(float(metallic))
    mat.CreateSurfaceOutput().ConnectToSource(sh.ConnectableAPI(), "surface")
    return mat


def _bind(prim, mat):
    UsdShade = _pxr()[5]
    UsdShade.MaterialBindingAPI.Apply(prim).Bind(mat)


def _safe(name: str) -> str:
    out = "".join(c if (c.isalnum() or c == "_") else "_" for c in name)
    return out if out and not out[0].isdigit() else "P_" + out


def camera_world_pose(spec: SceneSpec):
    R_body, t = spec.sensor_pose_world(spec.camera_mount)
    return R_body @ BODY_TO_USD_CAMERA, t


def write_scene_usd(spec: SceneSpec, out_path, sensors_cfg: Dict, phase1_baseline: Optional[str] = None,
                    light_scale: Optional[Dict] = None, hide_vehicle: bool = True) -> Dict:
    """Author the environment stage. Returns a summary dict (prim paths, counts).

    hide_vehicle=True (default for data generation): the AD-P24 body is not rendered, so the
    RGB image and the analytic labels see exactly the same geometry (the camera sits ahead of
    the body, but rotor discs could enter the 69 deg FOV). Use False for digital-twin previews.
    """
    Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade = _pxr()
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists():
        out_path.unlink()
    stage = Usd.Stage.CreateNew(str(out_path))
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    world = UsdGeom.Xform.Define(stage, "/World")
    stage.SetDefaultPrim(world.GetPrim())
    root = stage.GetRootLayer()
    root.customLayerData = {"adp24_scene_id": spec.scene_id, "adp24_seed": int(spec.seed),
                            "adp24_spec_version": spec.spec_version, "product": "AD-P24"}

    if phase1_baseline:
        root.subLayerPaths.append(str(phase1_baseline))
        for p in ("/World/IndustrialWall", "/World/Ground"):
            stage.OverridePrim(p).SetActive(False)

    UsdGeom.Scope.Define(stage, "/World/Looks")
    env = UsdGeom.Xform.Define(stage, "/World/Environment")
    _attr(env.GetPrim(), "adp24:sceneId", Sdf.ValueTypeNames.String, spec.scene_id)
    _attr(env.GetPrim(), "adp24:seed", Sdf.ValueTypeNames.Int64, int(spec.seed))

    paths = {}
    for i, p in enumerate(spec.primitives):
        path = "/World/Environment/%s" % _safe(p.name)
        mat = _material(stage, "/World/Looks/M_%03d_%s" % (i, _safe(p.name)), p.material.albedo,
                        p.material.roughness, p.material.metallic)
        R, c = p.R(), np.asarray(p.center, float)
        if p.kind == "box":
            g = UsdGeom.Cube.Define(stage, path)
            g.CreateSizeAttr(2.0)
            _set_xform(g, R, c, scale=p.half_extents)
        elif p.kind == "cylinder":
            g = UsdGeom.Cylinder.Define(stage, path)
            g.CreateRadiusAttr(float(p.radius))
            g.CreateHeightAttr(float(2 * p.half_length))
            g.CreateAxisAttr(UsdGeom.Tokens.z)
            _set_xform(g, R, c)
        elif p.kind == "sphere":
            g = UsdGeom.Sphere.Define(stage, path)
            g.CreateRadiusAttr(float(p.radius))
            _set_xform(g, np.eye(3), c)
        elif p.kind == "plane":
            g = UsdGeom.Cube.Define(stage, path)
            g.CreateSizeAttr(2.0)
            _set_xform(g, R, c + R @ np.array([0, 0, -0.005]), scale=(100.0, 100.0, 0.005))
        else:
            raise ValueError("unsupported primitive kind %r" % p.kind)
        g.CreateDisplayColorAttr([Gf.Vec3f(*[float(v) for v in p.material.albedo])])
        _label(g.GetPrim(), p)
        _bind(g.GetPrim(), mat)
        paths[p.name] = path
        # fresh-coat overlays (partially painted walls) - visual only; labels come from the spec
        if p.coated_rects:
            coat = _material(stage, "/World/Looks/M_%03d_Coat" % i, (0.92, 0.92, 0.90), 0.5, 0.0)
            hy = p.half_extents[1]
            for k, (x0, x1, z0, z1) in enumerate(p.coated_rects):
                cp = UsdGeom.Cube.Define(stage, path + "_Coat_%d" % k)
                cp.CreateSizeAttr(2.0)
                local = np.array([(x0 + x1) / 2, -hy - 0.001, (z0 + z1) / 2])
                _set_xform(cp, R, c + R @ local, scale=((x1 - x0) / 2, 0.001, (z1 - z0) / 2))
                _label(cp.GetPrim(), p)
                _attr(cp.GetPrim(), "adp24:coated", Sdf.ValueTypeNames.Bool, True)
                _bind(cp.GetPrim(), coat)

    # --- lights ----------------------------------------------------------------------------
    scale = dict(DEFAULT_LIGHT_SCALE, **(light_scale or {}))
    UsdGeom.Scope.Define(stage, "/World/Lights")
    for i, L in enumerate(spec.lights):
        lp = "/World/Lights/%s_%d" % (L.kind.capitalize(), i)
        if L.kind == "distant":
            lt = UsdLux.DistantLight.Define(stage, lp)
            d = np.asarray(L.direction, float)
            d /= np.linalg.norm(d)
            z = -d                                    # light travels along its local -Z
            up = np.array([0, 0, 1.0]) if abs(z[2]) < 0.99 else np.array([1.0, 0, 0])
            x = np.cross(up, z); x /= np.linalg.norm(x)
            y = np.cross(z, x)
            _set_xform(lt, np.stack([x, y, z], axis=1), (0, 0, 0))
        elif L.kind == "dome":
            lt = UsdLux.DomeLight.Define(stage, lp)
        elif L.kind == "point":
            lt = UsdLux.SphereLight.Define(stage, lp)
            lt.CreateRadiusAttr(0.1)
            _set_xform(lt, np.eye(3), L.position)
        else:
            raise ValueError("unsupported light %r" % L.kind)
        lt.CreateIntensityAttr(float(L.intensity * scale[L.kind]))
        lt.CreateColorAttr(Gf.Vec3f(*[float(v) for v in L.color]))

    # --- vehicle pose + data camera ----------------------------------------------------------
    if phase1_baseline:
        veh = stage.OverridePrim("/World/AD_P24")
        # stronger-layer xformOpOrder replaces the baseline's ops -> vehicle moves to the sampled pose
        UsdGeom.Xformable(veh).MakeMatrixXform().Set(_matrix(spec.vehicle.R(), spec.vehicle.position))
    else:
        veh = UsdGeom.Xform.Define(stage, "/World/AD_P24").GetPrim()
        _set_xform(UsdGeom.Xformable(veh), spec.vehicle.R(), spec.vehicle.position)
    _attr(veh, "adp24:product", Sdf.ValueTypeNames.String, "AD-P24")
    _attr(veh, "adp24:poseWorld", Sdf.ValueTypeNames.Matrix4d, _matrix(spec.vehicle.R(), spec.vehicle.position))
    if hide_vehicle:
        veh.SetActive(False)

    cam_cfg = sensors_cfg["camera"]
    UsdGeom.Scope.Define(stage, "/World/DataSensors")
    cam = UsdGeom.Camera.Define(stage, "/World/DataSensors/DataCamera")
    ha = float(cam_cfg.get("usd_horizontal_aperture_mm", 20.955))
    hfov = math.radians(float(cam_cfg["hfov_deg"]))
    cam.CreateHorizontalApertureAttr(ha)
    cam.CreateVerticalApertureAttr(ha * cam_cfg["height"] / cam_cfg["width"])
    cam.CreateFocalLengthAttr(ha / (2.0 * math.tan(hfov / 2.0)))
    cam.CreateClippingRangeAttr(Gf.Vec2f(float(cam_cfg["depth_min_m"]), float(cam_cfg["depth_max_m"])))
    Rc, tc = camera_world_pose(spec)
    _set_xform(cam, Rc, tc)
    _attr(cam.GetPrim(), "adp24:resolution", Sdf.ValueTypeNames.Int2, Gf.Vec2i(int(cam_cfg["width"]), int(cam_cfg["height"])))
    _attr(cam.GetPrim(), "adp24:rateHz", Sdf.ValueTypeNames.Float, float(cam_cfg["rate_hz"]))

    lid = UsdGeom.Xform.Define(stage, "/World/DataSensors/LidarFrame")
    Rl, tl = spec.sensor_pose_world(spec.lidar_mount)
    _set_xform(lid, Rl, tl)
    lc = sensors_cfg["lidar"]
    _attr(lid.GetPrim(), "adp24:lidarModel", Sdf.ValueTypeNames.String, str(lc["model"]))
    _attr(lid.GetPrim(), "adp24:channels", Sdf.ValueTypeNames.Int, int(lc["channels"]))
    _attr(lid.GetPrim(), "adp24:horizontalResolution", Sdf.ValueTypeNames.Int, int(lc["horizontal_resolution"]))
    _attr(lid.GetPrim(), "adp24:rateHz", Sdf.ValueTypeNames.Float, float(lc["rate_hz"]))

    root.Save()
    return {"usd": str(out_path), "prims": paths, "camera": "/World/DataSensors/DataCamera",
            "lidar_frame": "/World/DataSensors/LidarFrame", "baseline_sublayer": phase1_baseline}


def validate_scene_usd(path, spec: SceneSpec) -> Dict:
    """Re-open the stage and check structure. Returns {'ok': bool, 'errors': [...], ...}."""
    Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade = _pxr()
    errors = []
    stage = Usd.Stage.Open(str(path))
    if stage is None:
        return {"ok": False, "errors": ["stage did not open"]}
    if UsdGeom.GetStageUpAxis(stage) != UsdGeom.Tokens.z:
        errors.append("up axis is not Z")
    if abs(UsdGeom.GetStageMetersPerUnit(stage) - 1.0) > 1e-9:
        errors.append("metersPerUnit != 1")
    dp = stage.GetDefaultPrim()
    if not dp or dp.GetPath() != Sdf.Path("/World"):
        errors.append("default prim is not /World")
    labelled = 0
    instances = set()
    for prim in stage.Traverse():
        a = prim.GetAttribute("adp24:classId")
        if a and a.HasAuthoredValue():
            labelled += 1
            instances.add(prim.GetAttribute("adp24:instanceId").Get())
            if not prim.GetAttribute("semantic:Semantics:params:semanticData").Get():
                errors.append("missing semantic label on %s" % prim.GetPath())
    expected = {p.instance_id for p in spec.primitives}
    if instances != expected:
        errors.append("instance ids mismatch: missing %s" % sorted(expected - instances))
    cam = stage.GetPrimAtPath("/World/DataSensors/DataCamera")
    if not cam or not cam.IsA(UsdGeom.Camera):
        errors.append("data camera missing")
    if not stage.GetPrimAtPath("/World/DataSensors/LidarFrame"):
        errors.append("lidar frame missing")
    if not stage.GetPrimAtPath("/World/AD_P24"):
        errors.append("/World/AD_P24 missing")
    n_lights = len([p for p in stage.Traverse() if p.GetPath().HasPrefix(Sdf.Path("/World/Lights")) and p.GetPath() != Sdf.Path("/World/Lights")])
    if n_lights != len(spec.lights):
        errors.append("light count %d != %d" % (n_lights, len(spec.lights)))
    return {"ok": not errors, "errors": errors, "labelled_prims": labelled, "instances": len(instances),
            "lights": n_lights}
