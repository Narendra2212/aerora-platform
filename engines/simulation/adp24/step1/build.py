"""Author the Phase 2 Step 1 sensorized stage from the immutable Phase 1 baseline (pxr only).

The Phase 1 file is opened read-only and FLATTENED into a new layer, so every Phase 1 prim is
preserved and the published artifact has no dangling reference to a worker path. On top of it:

  * the Phase 1 RGB camera keeps its pose and focal length; clipping range is set to the depth
    target [0.10, 100] m and the aperture to 16:9 (1280x720 render product)        - recorded
  * LiDAR prim  /World/AD_P24/Sensors/Lidar_OS1_32  at the ASSUMED mount from environment.yaml
  * semantic labels (UsdSemantics LabelsAPI, instance "class")
  * typed vehicle-state / surface-relationship / sensor metadata (explicit Sdf.ValueTypeNames;
    the original Step 1 failure was CreateAttribute called with string type names)
  * lights, only if the baseline has none (otherwise the RTX render is black)

All sensor values are SIMULATION TARGETS, uncalibrated. Nothing here is physical evidence.
"""
from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path
from typing import Dict, List

import numpy as np

from . import usd_raycast as rc

VEHICLE = "/World/AD_P24"
SENSORS = VEHICLE + "/Sensors"
CAMERA = SENSORS + "/RGBCamera"
LIDAR = SENSORS + "/Lidar_OS1_32"
WALL = "/World/IndustrialWall"
NOZZLE = VEHICLE + "/Nozzle"       # F29: the real Phase 1 baseline has no PaintSystem Xform - bare Nozzle
LIGHTS = "/World/Step1Lighting"
ASPECT = 16.0 / 9.0

# (regex on prim path, class label). Names follow adp24.classes where a class exists.
LABEL_RULES = [
    (r"^/World/AD_P24/Nozzle$", "adp24_nozzle"),
    (r"^/World/AD_P24/PaintTank$", "adp24_paint_tank"),
    (r"^/World/AD_P24/Motor_\d+$", "adp24_motor"),
    (r"^/World/AD_P24$", "adp24_vehicle"),
    (r"^/World/IndustrialWall$", "wall_concrete"),
    (r"^/World/IndustrialWall_PaintedArea$", "wall_painted"),        # scene r2 (F31)
    (r"^/World/Ground$", "ground"),
]
FALLBACK_LABEL = "structure"     # any other visible Gprim outside the vehicle


def sha256(p) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _set(prim, name, vtype, value):
    a = prim.CreateAttribute(name, vtype, True)       # custom=True
    a.Set(value)
    return a


def _label(prim, name: str) -> str:
    from pxr import Sdf, Vt
    try:
        from pxr import UsdSemantics
        UsdSemantics.LabelsAPI.Apply(prim, "class").CreateLabelsAttr().Set(Vt.TokenArray([name]))
        return "UsdSemantics.LabelsAPI"
    except (ImportError, AttributeError):
        prim.CreateAttribute("semantics:labels:class", Sdf.ValueTypeNames.TokenArray, False).Set(Vt.TokenArray([name]))
        prim.AddAppliedSchema("SemanticsLabelsAPI:class")
        return "raw semantics:labels:class attribute"


def _quat_wxyz(R: np.ndarray):
    tr = R[0, 0] + R[1, 1] + R[2, 2]
    if tr > 0:
        s = math.sqrt(tr + 1.0) * 2
        return ((0.25 * s), (R[2, 1] - R[1, 2]) / s, (R[0, 2] - R[2, 0]) / s, (R[1, 0] - R[0, 1]) / s)
    i = int(np.argmax([R[0, 0], R[1, 1], R[2, 2]]))
    j, k = (i + 1) % 3, (i + 2) % 3
    s = math.sqrt(1.0 + R[i, i] - R[j, j] - R[k, k]) * 2
    q = [0.0, 0.0, 0.0, 0.0]
    q[0] = (R[k, j] - R[j, k]) / s
    q[1 + i] = 0.25 * s
    q[1 + j] = (R[j, i] + R[i, j]) / s
    q[1 + k] = (R[k, i] + R[i, k]) / s
    return tuple(q)


def _rot(yaw, pitch, roll):
    y, p, r = (math.radians(v) for v in (yaw, pitch, roll))
    Rz = np.array([[math.cos(y), -math.sin(y), 0], [math.sin(y), math.cos(y), 0], [0, 0, 1]])
    Ry = np.array([[math.cos(p), 0, math.sin(p)], [0, 1, 0], [-math.sin(p), 0, math.cos(p)]])
    Rx = np.array([[1, 0, 0], [0, math.cos(r), -math.sin(r)], [0, math.sin(r), math.cos(r)]])
    return Rz @ Ry @ Rx


def camera_model(stage, width: int, height: int) -> Dict:
    """Pinhole model of the USD camera as rendered (USD camera looks along local -Z, +Y up)."""
    from pxr import UsdGeom
    prim = stage.GetPrimAtPath(CAMERA)
    c = UsdGeom.Camera(prim)
    f = float(c.GetFocalLengthAttr().Get())
    ha = float(c.GetHorizontalApertureAttr().Get())
    va = float(c.GetVerticalApertureAttr().Get())
    R, t = rc.pose(prim)
    fx = width * f / ha
    fy = height * f / va
    return {"width": width, "height": height, "fx": fx, "fy": fy, "cx": width / 2.0, "cy": height / 2.0,
            "focal_length": f, "horizontal_aperture": ha, "vertical_aperture": va,
            "R_world_cam": R.tolist(), "t_world": t.tolist(), "convention": "usd camera: -Z forward, +Y up",
            "model": "pinhole_no_distortion", "calibrated": False}


def camera_rays(cam: Dict, step: int = 1):
    """World unit ray directions (H*W,3), the world forward axis, and (H,W) of the sampled grid."""
    R = np.asarray(cam["R_world_cam"])
    u = np.arange(0, cam["width"], step) + 0.5
    v = np.arange(0, cam["height"], step) + 0.5
    U, V = np.meshgrid(u, v)
    d = np.stack([(U - cam["cx"]) / cam["fx"], -(V - cam["cy"]) / cam["fy"], -np.ones_like(U)], -1).reshape(-1, 3)
    d = d @ R.T
    d /= np.linalg.norm(d, axis=1, keepdims=True)
    fwd = R @ np.array([0.0, 0.0, -1.0])
    return d, fwd, U.shape


def lidar_beams(cfg: Dict) -> np.ndarray:
    """(channels*H,3) unit directions in the LiDAR frame (x fwd, y left, z up), ring-major, ring 0 = top."""
    el = np.radians(np.linspace(cfg["vertical_fov_deg"][1], cfg["vertical_fov_deg"][0], int(cfg["channels"])))
    az = np.radians(np.arange(int(cfg["horizontal_resolution"])) * 360.0 / int(cfg["horizontal_resolution"]) - 180.0)
    E, A = np.meshgrid(el, az, indexing="ij")
    return np.stack([np.cos(E) * np.cos(A), np.cos(E) * np.sin(A), np.sin(E)], -1).reshape(-1, 3)


def lidar_scan(stage, cfg: Dict, rng=None) -> Dict:
    """Analytic single-return scan against the stage (vehicle excluded, no self-hits)."""
    R, t = rc.pose(stage.GetPrimAtPath(LIDAR))
    boxes = rc.collect(stage, exclude_prefixes=(VEHICLE,))
    d_s = lidar_beams(cfg)
    h = rc.cast(t, d_s @ R.T, boxes, max_range=float(cfg["range_max_m"]))
    r = h.t.copy()
    valid = np.isfinite(r) & (r >= float(cfg["range_min_m"]))
    noise = float(cfg.get("range_noise_std_m", 0.0))
    if noise > 0 and rng is not None:
        r = r + rng.normal(0.0, noise, r.shape)
    r = np.where(valid, r, 0.0)
    cosi = np.abs((h.normal * (d_s @ R.T)).sum(1))
    intensity = np.clip(0.3 + 0.7 * cosi, 0, 1) * valid
    ring = np.repeat(np.arange(int(cfg["channels"])), int(cfg["horizontal_resolution"]))
    pts = d_s * r[:, None]
    cloud = np.concatenate([pts[valid], intensity[valid, None], ring[valid, None]], 1).astype(np.float32)
    hit_paths = sorted({boxes[i].path for i in h.idx[valid]})
    approx = sorted({boxes[i].path for i in h.idx[valid] if not boxes[i].exact})
    return {"points": cloud, "R_world_lidar": R.tolist(), "t_world": t.tolist(), "beams": int(len(d_s)),
            "returns": int(valid.sum()), "hit_prims": hit_paths, "approximate_geometry_prims": approx}


def analytic_camera_depth(stage, cam: Dict, step: int = 1):
    """Analytic z-depth image (distance to image plane) for the QA cross-check; 0 where no hit."""
    boxes = rc.collect(stage, exclude_prefixes=(VEHICLE,))
    d, fwd, hw = camera_rays(cam, step)
    h = rc.cast(np.asarray(cam["t_world"]), d, boxes)
    z = np.where(np.isfinite(h.t), h.t * (d @ fwd), 0.0).reshape(hw).astype(np.float32)
    exact = np.array([boxes[i].exact if i >= 0 else False for i in h.idx]).reshape(hw)
    return z, exact, h, boxes


def _surface(stage, ref_prim_path: str) -> Dict:
    """Stand-off from a vehicle reference point to the wall face along the wall's thin axis."""
    wall = stage.GetPrimAtPath(WALL)
    ref = stage.GetPrimAtPath(ref_prim_path)
    if not wall or not ref:
        return {}
    from pxr import Usd, UsdGeom
    bb = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render],
                           useExtentsHint=False).ComputeUntransformedBound(wall).ComputeAlignedRange()
    if bb.IsEmpty():
        return {}
    M = rc.world_matrix(wall)
    lo, hi = np.array(bb.GetMin()), np.array(bb.GetMax())
    axes = M[:3, :3]                                  # row i = world vector of local axis i
    L = np.linalg.norm(axes, axis=1)
    half = (hi - lo) / 2.0 * L
    k = int(np.argmin(half))
    c = (np.append((lo + hi) / 2.0, 1.0) @ M)[:3]
    n = axes[k] / L[k]
    p = rc.pose(ref)[1]
    if n @ (p - c) < 0:
        n = -n
    return {"target_prim": WALL, "reference_prim": ref_prim_path, "standoff_m": float(n @ (p - c) - half[k]),
            "wall_normal_world": n.tolist(), "reference_point_world": p.tolist(), "method": "wall OBB thin axis"}


def build(phase1_usda: str, out_usda: str, sensors_cfg: Dict, mounts_cfg: Dict, run_id: str,
          phase1_run_id: str, width: int, height: int) -> Dict:
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux

    src = Usd.Stage.Open(str(phase1_usda), Usd.Stage.LoadAll)
    if src is None:
        raise RuntimeError("cannot open Phase 1 baseline %s" % phase1_usda)
    flat = src.Flatten()
    Path(out_usda).parent.mkdir(parents=True, exist_ok=True)
    flat.Export(str(out_usda))
    stage = Usd.Stage.Open(str(out_usda))
    rec: Dict = {"phase1_usda": str(phase1_usda), "phase1_sha256": sha256(phase1_usda),
                 "phase1_prim_count": len(list(src.Traverse())), "changes": []}

    if UsdGeom.GetStageUpAxis(stage) != UsdGeom.Tokens.z:
        raise RuntimeError("Phase 1 baseline upAxis is not Z")
    for req in (VEHICLE, CAMERA):
        if not stage.GetPrimAtPath(req).IsValid():
            raise RuntimeError("Phase 1 baseline prim missing: %s (not re-created: it must be preserved)" % req)
    if not stage.GetPrimAtPath(CAMERA).IsA(UsdGeom.Camera):
        raise RuntimeError("Phase 1 prim %s is not a UsdGeom.Camera" % CAMERA)
    if not stage.GetPrimAtPath(SENSORS).IsValid():
        UsdGeom.Xform.Define(stage, SENSORS)
        rec["changes"].append("defined %s (container)" % SENSORS)

    # --- camera: keep pose + focal length, set depth clipping and 16:9 aperture
    cam = UsdGeom.Camera(stage.GetPrimAtPath(CAMERA))
    ccfg = sensors_cfg["camera"]
    before = {"clipping_range": list(cam.GetClippingRangeAttr().Get() or []),
              "horizontal_aperture": cam.GetHorizontalApertureAttr().Get(),
              "vertical_aperture": cam.GetVerticalApertureAttr().Get(),
              "focal_length": cam.GetFocalLengthAttr().Get()}
    ha = float(before["horizontal_aperture"] or ccfg.get("usd_horizontal_aperture_mm", 20.955))
    cam.GetHorizontalApertureAttr().Set(ha)
    cam.GetVerticalApertureAttr().Set(ha / ASPECT)
    cam.GetClippingRangeAttr().Set(Gf.Vec2f(float(ccfg["depth_min_m"]), float(ccfg["depth_max_m"])))
    after = {"clipping_range": [float(ccfg["depth_min_m"]), float(ccfg["depth_max_m"])],
             "horizontal_aperture": ha, "vertical_aperture": ha / ASPECT, "focal_length": before["focal_length"]}
    rec["camera_adjustment"] = {"before": before, "after": after}
    rec["changes"].append("camera clipping/aperture set (pose and focal length unchanged)")
    cp = cam.GetPrim()
    _set(cp, "adp24:camera:width_px", Sdf.ValueTypeNames.Int, int(width))
    _set(cp, "adp24:camera:height_px", Sdf.ValueTypeNames.Int, int(height))
    _set(cp, "adp24:camera:rate_hz", Sdf.ValueTypeNames.Double, float(ccfg["rate_hz"]))
    _set(cp, "adp24:camera:depth_min_m", Sdf.ValueTypeNames.Double, float(ccfg["depth_min_m"]))
    _set(cp, "adp24:camera:depth_max_m", Sdf.ValueTypeNames.Double, float(ccfg["depth_max_m"]))
    _set(cp, "adp24:camera:status", Sdf.ValueTypeNames.String, "SIMULATION_TARGET_UNCALIBRATED")

    # --- LiDAR prim at the ASSUMED mount (vehicle body frame), expressed relative to /Sensors
    lcfg = sensors_cfg["lidar"]
    m = mounts_cfg["lidar"]
    Mv = rc.world_matrix(stage.GetPrimAtPath(VEHICLE))
    Ms = rc.world_matrix(stage.GetPrimAtPath(SENSORS))
    Rm = _rot(m.get("yaw_deg", 0), m.get("pitch_deg", 0), m.get("roll_deg", 0))
    mount = np.eye(4)
    mount[:3, :3] = Rm.T                               # row-vector form
    mount[3, :3] = np.asarray(m["translation"], float)
    local = mount @ Mv @ np.linalg.inv(Ms)
    lx = UsdGeom.Xform.Define(stage, LIDAR)
    lx.ClearXformOpOrder()
    lx.AddTransformOp().Set(Gf.Matrix4d(*[float(x) for x in local.reshape(-1)]))
    lp = lx.GetPrim()
    _set(lp, "adp24:lidar:model", Sdf.ValueTypeNames.String, "OS1_REV6_32ch20hz512res (OS1-32-like target)")
    _set(lp, "adp24:lidar:channels", Sdf.ValueTypeNames.Int, int(lcfg["channels"]))
    _set(lp, "adp24:lidar:horizontal_resolution", Sdf.ValueTypeNames.Int, int(lcfg["horizontal_resolution"]))
    _set(lp, "adp24:lidar:rotation_rate_hz", Sdf.ValueTypeNames.Double, float(lcfg["rate_hz"]))
    _set(lp, "adp24:lidar:vertical_fov_deg", Sdf.ValueTypeNames.Double2, Gf.Vec2d(*map(float, lcfg["vertical_fov_deg"])))
    _set(lp, "adp24:lidar:range_min_m", Sdf.ValueTypeNames.Double, float(lcfg["range_min_m"]))
    _set(lp, "adp24:lidar:range_max_m", Sdf.ValueTypeNames.Double, float(lcfg["range_max_m"]))
    _set(lp, "adp24:lidar:range_noise_std_m", Sdf.ValueTypeNames.Double, float(lcfg.get("range_noise_std_m", 0.0)))
    _set(lp, "adp24:lidar:data_source", Sdf.ValueTypeNames.String,
         "analytic USD ray cast (exact for Cube prims, bounding-box approximation for other prims); not RTX LiDAR")
    _set(lp, "adp24:lidar:mount_status", Sdf.ValueTypeNames.String, "ASSUMED (configs/phase2/environment.yaml mounts.lidar)")
    _set(lp, "adp24:lidar:calibrated", Sdf.ValueTypeNames.Bool, False)
    rec["changes"].append("defined %s" % LIDAR)

    # --- lights only if the baseline has none
    has_light = any(p.HasAPI(UsdLux.LightAPI) or "Light" in str(p.GetTypeName()) for p in stage.Traverse())
    if not has_light:
        UsdGeom.Xform.Define(stage, LIGHTS)
        UsdLux.DomeLight.Define(stage, LIGHTS + "/Dome").CreateIntensityAttr(1000.0)
        sun = UsdLux.DistantLight.Define(stage, LIGHTS + "/Sun")
        sun.CreateIntensityAttr(3000.0)
        sun.CreateAngleAttr(0.53)
        UsdGeom.Xformable(sun.GetPrim()).AddRotateXYZOp().Set(Gf.Vec3f(-45.0, 0.0, 30.0))
        rec["changes"].append("added %s (baseline had no lights)" % LIGHTS)

    # --- semantics
    labels: Dict[str, str] = {}
    method = None
    for prim in stage.Traverse():
        p = str(prim.GetPath())
        lab = next((n for rx, n in LABEL_RULES if re.match(rx, p)), None)
        if lab is None and prim.IsA(UsdGeom.Gprim) and not p.startswith(VEHICLE + "/") and \
                not any(p.startswith(q + "/") for q in labels):
            lab = FALLBACK_LABEL
        if lab:
            method = _label(prim, lab)
            labels[p] = lab
    rec["semantic_labels"] = labels
    rec["semantic_method"] = method

    # --- vehicle state + surface relationship (typed)
    vp = stage.GetPrimAtPath(VEHICLE)
    Rv, tv = rc.pose(vp)
    q = _quat_wxyz(Rv)
    T = Sdf.ValueTypeNames
    _set(vp, "adp24:state:position_m", T.Double3, Gf.Vec3d(*map(float, tv)))
    _set(vp, "adp24:state:orientation_quat_wxyz", T.Quatd, Gf.Quatd(float(q[0]), Gf.Vec3d(*map(float, q[1:]))))
    _set(vp, "adp24:state:linear_velocity_mps", T.Double3, Gf.Vec3d(0, 0, 0))
    _set(vp, "adp24:state:angular_velocity_radps", T.Double3, Gf.Vec3d(0, 0, 0))
    _set(vp, "adp24:state:mode", T.String, "static_phase1_pose")
    ref = NOZZLE if stage.GetPrimAtPath(NOZZLE) else VEHICLE
    surf = _surface(stage, ref)
    if surf:
        _set(vp, "adp24:surface:target_prim", T.String, surf["target_prim"])
        _set(vp, "adp24:surface:reference_prim", T.String, surf["reference_prim"])
        _set(vp, "adp24:surface:standoff_m", T.Double, surf["standoff_m"])
        _set(vp, "adp24:surface:wall_normal_world", T.Double3, Gf.Vec3d(*surf["wall_normal_world"]))
        cam_fwd = rc.pose(stage.GetPrimAtPath(CAMERA))[0] @ np.array([0.0, 0.0, -1.0])
        inc = math.degrees(math.acos(float(np.clip(-cam_fwd @ np.asarray(surf["wall_normal_world"]), -1, 1))))
        surf["camera_incidence_deg"] = inc
        _set(vp, "adp24:surface:camera_incidence_deg", T.Double, inc)
    rec["vehicle_state"] = {"position_m": tv.tolist(), "orientation_quat_wxyz": list(q), "mode": "static_phase1_pose"}
    rec["surface"] = surf
    _set(vp, "adp24:meta:step1_run_id", T.String, run_id)
    _set(vp, "adp24:meta:phase1_run_id", T.String, phase1_run_id)
    _set(vp, "adp24:meta:phase1_sha256", T.String, rec["phase1_sha256"])
    _set(vp, "adp24:meta:release_status", T.String, "simulation_artifact_only")
    _set(vp, "adp24:meta:ai_direct_motor_control", T.Bool, False)
    _set(vp, "adp24:meta:physical_flight_release", T.Bool, False)

    stage.GetRootLayer().customLayerData = dict(stage.GetRootLayer().customLayerData,
                                                adp24_step1_run_id=run_id, adp24_phase1_run_id=phase1_run_id,
                                                adp24_release_status="simulation_artifact_only")
    stage.GetRootLayer().Save()
    rec["prim_count"] = len(list(stage.Traverse()))
    return {"stage": stage, "record": rec}
