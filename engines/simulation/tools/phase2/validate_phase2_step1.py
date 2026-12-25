#!/usr/bin/env python3
"""
Aerora AD-P24 - Phase 2 Step 1 (sensorized simulation) validation gate.

WHY THIS EXISTS
    Isaac Sim's Kit runtime catches Python exceptions raised by standalone
    scripts and can still exit with code 0 (observed on this worker,
    bootstrap 20260929_194453: traceback in log, SCENE_RC=0). Exit codes are
    therefore NOT evidence of success. This validator is the gate.

WHAT IT CHECKS (BLOCKING unless marked WARN)
    V01 run directory exists
    V02 USD artifact exists and is non-trivial
    V03 USD opens; stage metadata (upAxis Z, metersPerUnit 1.0)
    V04 default prim set and valid
    V05 Phase 1 baseline prims preserved (configurable list)
    V06 at least one UsdGeom.Camera under the vehicle      (+WARN clipping/aspect)
    V07 at least one LiDAR prim under the vehicle          (+config evidence)
    V08 semantic labels authored (>=1 prim; WARN if <2 classes)
    V09 custom metadata attributes authored with values    (+WARN state / surface keys)
    V10 RGB data:   >=1 decoded frame, not blank           (WARN if not 1280x720)
    V11 depth data: >=1 decoded frame with values in [0.10, 100] m
    V12 LiDAR data: >=1 decoded point set with finite points
    V13 segmentation / normals data (WARN)
    V14 no zero-byte files; no files older than the run start (stale artifacts)
    V15 run log free of fatal patterns; known-benign Kit warnings classified
    V16 script-written manifest.json present and parseable (WARN)

OUTPUTS (in --out-dir)
    validation_report.json  machine-readable result of every check
    validation_report.md    human-readable report
    run_manifest.json       lineage manifest: run, code, config, simulator,
                            per-file sha256, Phase 1 baseline reference,
                            verification/safety flags (all physical flags false)

EXIT CODES
    0 PASS   1 FAIL   2 ERROR (validator could not run)

Run on the worker with the Isaac launcher (pxr, numpy available):
    python.sh validate_phase2_step1.py --run-dir <dir> --log <run.log> ...
Runs locally with usd-core 25.11 + numpy (+ Pillow for PNG/JPG).
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import platform
import re
import struct
import sys
import traceback
from pathlib import Path

VALIDATOR_VERSION = "1.0.0"

DEFAULT_REQUIRED_PRIMS = [
    "/World",
    "/World/PhysicsScene",
    "/World/Ground",
    "/World/IndustrialWall",
    "/World/AD_P24",
    *["/World/AD_P24/Motor_%d" % i for i in range(1, 7)],
    "/World/AD_P24/PaintTank",
    "/World/AD_P24/PaintChannel_1",
    "/World/AD_P24/PaintChannel_2",
    "/World/AD_P24/Nozzle",         # F29: real Phase 1 baseline has no PaintSystem Xform
    "/World/AD_P24/Sensors/RGBCamera",
]
VEHICLE_ROOT = "/World/AD_P24"

# Simulation targets (NOT physical sensor specifications).
TARGET_RGB_HW = (720, 1280)
DEPTH_MIN_M, DEPTH_MAX_M = 0.10, 100.0
DEPTH_MIN_VALID_FRACTION = 0.01

STATE_KEYS = ("pose", "state", "position", "orientation", "attitude", "velocity", "quat")
SURFACE_KEYS = ("standoff", "stand_off", "surface", "normal", "distance", "wall", "incidence")

FATAL_LOG_PATTERNS = [
    r"Traceback \(most recent call last\)",
    r"Boost\.Python\.ArgumentError",
    r"Tf\.ErrorException",
    r"\bAttributeError\b",
    r"\bModuleNotFoundError\b",
    r"\bImportError\b",
    r"\bNameError\b",
    r"ADP24_USD_TYPE_UNRESOLVED",
    r"Segmentation fault",
    r"core dumped",
    r"\[Fatal\]",
    r"CUDA error",
    r"out of memory",
]
KNOWN_NONBLOCKING_PATTERNS = [
    (r"carb\.audio", "headless audio device absent"),
    (r"GLFW", "headless display/windowing"),
    (r"basic_string::_M_construct null not valid", "carb.tasking startup exception (observed in prior runs)"),
    (r"USD Diagnostics are currently muted", "Kit USD diagnostics muted notice"),
    (r"asoundrc", "headless audio configuration"),
]

DATA_EXTS = {".npy", ".npz", ".png", ".jpg", ".jpeg", ".exr", ".ply", ".pcd", ".bin"}


# --------------------------------------------------------------------- helpers

def _now():
    return _dt.datetime.now(_dt.timezone.utc).isoformat()


def _sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _import_pxr(allow_simapp: bool):
    try:
        from pxr import Usd, UsdGeom, Sdf  # noqa: F401
        return None
    except Exception as first:
        if not allow_simapp:
            raise
        # Fallback for Isaac installs where pxr needs Kit to be started.
        from isaacsim import SimulationApp  # type: ignore
        app = SimulationApp({"headless": True, "hide_ui": True,
                             "disable_viewport_updates": True, "renderer": "MinimalRendering"})
        from pxr import Usd, UsdGeom, Sdf  # noqa: F401
        print("VALIDATOR_NOTE=pxr imported via SimulationApp fallback (%s)" % first)
        return app


def _classify_data_file(p: Path):
    name = "/".join(x.lower() for x in p.parts[-3:])
    if "normal" in name:
        return "normals"
    if any(k in name for k in ("semantic", "segmentation", "instance_id", "instance_seg", "/seg", "_seg")):
        return "segmentation"
    if any(k in name for k in ("lidar", "pointcloud", "point_cloud", "pcl", "os1")):
        return "lidar"
    if any(k in name for k in ("depth", "distance_to_camera", "distance_to_image_plane")):
        return "depth"
    if any(k in name for k in ("rgb", "ldrcolor", "color")):
        return "rgb"
    return None


def _png_dims(p: Path):
    with p.open("rb") as f:
        head = f.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    w, h = struct.unpack(">II", head[16:24])
    return h, w


def _load_array(p: Path, np):
    ext = p.suffix.lower()
    if ext == ".npy":
        return np.load(str(p), allow_pickle=False), None
    if ext == ".npz":
        z = np.load(str(p), allow_pickle=False)
        keys = list(z.keys())
        if not keys:
            return None, "empty npz"
        return z[keys[0]], None
    if ext in (".png", ".jpg", ".jpeg"):
        try:
            from PIL import Image  # type: ignore
        except Exception:
            dims = _png_dims(p) if ext == ".png" else None
            return None, "Pillow unavailable; content UNVERIFIED (header dims=%s)" % (dims,)
        with Image.open(str(p)) as im:
            return np.asarray(im), None
    if ext == ".ply":
        with p.open("rb") as f:
            header = f.read(4096).decode("latin-1", "replace")
        m = re.search(r"element vertex (\d+)", header)
        return ("PLY_COUNT", int(m.group(1)) if m else 0), None
    if ext == ".pcd":
        with p.open("rb") as f:
            header = f.read(4096).decode("latin-1", "replace")
        m = re.search(r"^POINTS (\d+)", header, re.M)
        return ("PCD_COUNT", int(m.group(1)) if m else 0), None
    return None, "format %s not decodable by validator" % ext


def _xyz_from(arr, np):
    if arr.dtype.names:
        names = [n.lower() for n in arr.dtype.names]
        if all(k in names for k in ("x", "y", "z")):
            fx = arr.dtype.names[names.index("x")]
            fy = arr.dtype.names[names.index("y")]
            fz = arr.dtype.names[names.index("z")]
            return np.stack([arr[fx], arr[fy], arr[fz]], axis=-1).astype(np.float64)
        return None
    a = np.asarray(arr)
    if a.ndim >= 2 and a.shape[-1] >= 3:
        return a.reshape(-1, a.shape[-1])[:, :3].astype(np.float64)
    if a.ndim == 1 and a.size % 3 == 0 and a.size > 0:
        return a.reshape(-1, 3).astype(np.float64)
    return None


# --------------------------------------------------------------------- report

class Report:
    def __init__(self):
        self.checks = []

    def add(self, cid, title, status, blocking=True, evidence=None, detail=""):
        assert status in ("PASS", "FAIL", "WARN", "INFO", "SKIP")
        self.checks.append({
            "id": cid, "title": title, "status": status,
            "blocking": bool(blocking and status == "FAIL"),
            "detail": detail, "evidence": evidence if evidence is not None else {},
        })

    @property
    def blocking_failures(self):
        return [c for c in self.checks if c["blocking"]]

    @property
    def warnings(self):
        return [c for c in self.checks if c["status"] == "WARN"]


# --------------------------------------------------------------------- checks

def check_usd(rep: Report, usd_path: Path, required_prims, ctx):
    from pxr import Usd, UsdGeom

    if not usd_path.is_file():
        rep.add("V02", "USD artifact exists", "FAIL", detail="missing: %s" % usd_path)
        return
    size = usd_path.stat().st_size
    ctx["usd_size_bytes"] = size
    if size <= 1024:
        rep.add("V02", "USD artifact exists and is non-trivial", "FAIL",
                evidence={"size_bytes": size},
                detail="<=1024 bytes (Phase 1 baseline alone is 6849 bytes)")
        return
    rep.add("V02", "USD artifact exists and is non-trivial", "PASS", evidence={"size_bytes": size})

    try:
        stage = Usd.Stage.Open(str(usd_path))
    except Exception as e:
        rep.add("V03", "USD opens", "FAIL", detail=str(e)[:500])
        return
    if stage is None:
        rep.add("V03", "USD opens", "FAIL", detail="Usd.Stage.Open returned None")
        return
    up = UsdGeom.GetStageUpAxis(stage)
    mpu = UsdGeom.GetStageMetersPerUnit(stage)
    ok_meta = (up == UsdGeom.Tokens.z and abs(mpu - 1.0) < 1e-9)
    rep.add("V03", "USD opens; upAxis Z, metersPerUnit 1.0", "PASS" if ok_meta else "FAIL",
            evidence={"upAxis": str(up), "metersPerUnit": mpu})

    dp = stage.GetDefaultPrim()
    ctx["default_prim"] = str(dp.GetPath()) if dp else None
    rep.add("V04", "Default prim set and valid", "PASS" if dp and dp.IsValid() else "FAIL",
            evidence={"default_prim": ctx["default_prim"]})

    missing = [p for p in required_prims if not stage.GetPrimAtPath(p).IsValid()]
    rep.add("V05", "Phase 1 baseline prims preserved", "FAIL" if missing else "PASS",
            evidence={"required": len(required_prims), "missing": missing})

    all_prims = list(stage.Traverse())
    ctx["prim_count"] = len(all_prims)
    vehicle = stage.GetPrimAtPath(VEHICLE_ROOT)
    vprims = [p for p in all_prims if str(p.GetPath()).startswith(VEHICLE_ROOT + "/")] if vehicle else []

    # V06 cameras
    cams = []
    for p in vprims:
        if p.IsA(UsdGeom.Camera):
            c = UsdGeom.Camera(p)
            cr = c.GetClippingRangeAttr().Get()
            ha = c.GetHorizontalApertureAttr().Get()
            va = c.GetVerticalApertureAttr().Get()
            cams.append({"path": str(p.GetPath()),
                         "focal_length": c.GetFocalLengthAttr().Get(),
                         "horizontal_aperture": ha, "vertical_aperture": va,
                         "clipping_range": [cr[0], cr[1]] if cr is not None else None})
    rep.add("V06", "Camera prim(s) under vehicle", "PASS" if cams else "FAIL",
            evidence={"cameras": cams})
    for c in cams:
        notes = []
        cr = c["clipping_range"]
        # clippingRange is float2 (float32): compare with float32-appropriate tolerance.
        if cr and (cr[0] > DEPTH_MIN_M * (1 + 1e-5) or cr[1] < DEPTH_MAX_M * (1 - 1e-5)):
            notes.append("clipping %s does not span depth target [%.2f, %.0f] m" % (cr, DEPTH_MIN_M, DEPTH_MAX_M))
        if c["horizontal_aperture"] and c["vertical_aperture"]:
            aspect = c["horizontal_aperture"] / c["vertical_aperture"]
            if abs(aspect - 16 / 9) > 0.02:
                notes.append("aperture aspect %.4f != 16:9 (1280x720 target); renderer may crop/stretch" % aspect)
        if notes:
            rep.add("V06w", "Camera configuration vs targets: %s" % c["path"], "WARN", blocking=False,
                    evidence=c, detail="; ".join(notes))

    # V07 LiDAR
    lidars = []
    for p in vprims:
        tn = str(p.GetTypeName())
        schemas = [str(s) for s in p.GetAppliedSchemas()]
        if "lidar" in tn.lower() or any("lidar" in s.lower() for s in schemas) or "lidar" in p.GetName().lower():
            cfg = {}
            for a in p.GetAttributes():
                n = a.GetName()
                if any(k in n.lower() for k in ("channel", "rotation", "frequency", "scan", "config",
                                                 "resolution", "sensormodel", "range")):
                    try:
                        v = a.Get()
                        cfg[n] = v if isinstance(v, (int, float, str, bool)) else str(v)[:120]
                    except Exception:
                        cfg[n] = "<unreadable>"
            lidars.append({"path": str(p.GetPath()), "type": tn, "schemas": schemas, "config_attrs": cfg})
    rep.add("V07", "LiDAR prim(s) under vehicle", "PASS" if lidars else "FAIL",
            evidence={"lidars": lidars},
            detail="" if lidars else "no prim with Lidar type/schema/name under %s" % VEHICLE_ROOT)

    # V08 semantics
    sem_prims = {}
    for p in all_prims:
        for a in p.GetAttributes():
            n = a.GetName()
            if n.startswith("semantics:labels:") or re.match(r"^semantic:[^:]+:params:semanticData$", n):
                v = a.Get()
                vals = list(v) if v is not None and not isinstance(v, str) else [v]
                sem_prims.setdefault(str(p.GetPath()), []).extend(str(x) for x in vals if x is not None)
    classes = sorted({c for vs in sem_prims.values() for c in vs})
    if not sem_prims:
        rep.add("V08", "Semantic labels authored", "FAIL", detail="no semantics:labels:* or legacy semantic attributes")
    else:
        rep.add("V08", "Semantic labels authored", "PASS",
                evidence={"labeled_prims": len(sem_prims), "classes": classes})
        if len(classes) < 2:
            rep.add("V08w", "Semantic class diversity", "WARN", blocking=False,
                    evidence={"classes": classes}, detail="fewer than 2 classes labeled")

    # V09 custom metadata
    custom = []
    unset = []
    for p in all_prims:
        for a in p.GetAttributes():
            n = a.GetName()
            if not a.IsCustom() or n.startswith("semantic"):
                continue
            if not a.HasAuthoredValue():
                unset.append("%s.%s" % (p.GetPath(), n))
                continue
            try:
                v = a.Get()
                vr = v if isinstance(v, (int, float, str, bool)) else str(v)[:160]
            except Exception:
                vr = "<unreadable>"
            custom.append({"prim": str(p.GetPath()), "name": n, "type": str(a.GetTypeName()), "value": vr})
    ctx["custom_metadata_count"] = len(custom)
    rep.add("V09", "Custom metadata attributes authored with values",
            "PASS" if custom else "FAIL", evidence={"count": len(custom), "attributes": custom[:200]},
            detail="" if custom else "no custom attributes with authored values (this is the path that failed)")
    if unset:
        rep.add("V09u", "Custom attributes without authored values", "WARN", blocking=False,
                evidence={"attributes": unset[:100]})
    keys = " ".join(c["name"].lower() for c in custom)
    if custom and not any(k in keys for k in STATE_KEYS):
        rep.add("V09s", "Vehicle state metadata present (heuristic)", "WARN", blocking=False,
                detail="no custom attribute name matches %s - REVIEW REQUIRED" % (STATE_KEYS,))
    if custom and not any(k in keys for k in SURFACE_KEYS):
        rep.add("V09r", "Surface-relationship metadata present (heuristic)", "WARN", blocking=False,
                detail="no custom attribute name matches %s - REVIEW REQUIRED" % (SURFACE_KEYS,))

    ctx["lidar_prims"] = [l["path"] for l in lidars]
    ctx["camera_prims"] = [c["path"] for c in cams]
    ctx["semantic_classes"] = classes


def check_data(rep: Report, run_dir: Path, run_start, usd_path: Path, ctx):
    import numpy as np

    files = sorted(p for p in run_dir.rglob("*") if p.is_file())
    ctx["files"] = []
    zero, stale = [], []
    for p in files:
        st = p.stat()
        rel = str(p.relative_to(run_dir))
        ctx["files"].append({"path": rel, "size_bytes": st.st_size, "sha256": _sha256_file(p),
                             "mtime_utc": _dt.datetime.fromtimestamp(st.st_mtime, _dt.timezone.utc).isoformat()})
        if st.st_size == 0:
            zero.append(rel)
        if run_start is not None and st.st_mtime < run_start - 5:
            stale.append(rel)
    rep.add("V14", "No zero-byte or stale (pre-run) files",
            "FAIL" if (zero or stale) else "PASS",
            evidence={"files": len(files), "zero_byte": zero, "stale_before_run_start": stale,
                      "run_start_epoch": run_start})

    by_kind = {"rgb": [], "depth": [], "lidar": [], "segmentation": [], "normals": []}
    unclassified = []
    for p in files:
        if p.suffix.lower() not in DATA_EXTS or p == usd_path:
            continue
        k = _classify_data_file(p)
        (by_kind[k] if k else unclassified).append(p)
    ctx["data_files_by_kind"] = {k: len(v) for k, v in by_kind.items()}

    def judge(kind, cid, title, blocking, fn):
        results = []
        for p in by_kind[kind][:50]:
            try:
                arr, why = _load_array(p, np)
                if arr is None:
                    results.append({"file": str(p.relative_to(run_dir)), "ok": False, "why": why})
                    continue
                ok, ev = fn(arr)
                ev["file"] = str(p.relative_to(run_dir))
                ev["ok"] = ok
                results.append(ev)
            except Exception as e:
                results.append({"file": str(p.relative_to(run_dir)), "ok": False, "why": "%s: %s" % (type(e).__name__, e)})
        n_ok = sum(1 for r in results if r.get("ok"))
        status = "PASS" if n_ok else ("FAIL" if blocking else "WARN")
        detail = "" if n_ok else ("no %s files found" % kind if not results else "no valid %s file decoded" % kind)
        rep.add(cid, title, status, blocking=blocking,
                evidence={"files_found": len(by_kind[kind]), "files_checked": len(results),
                          "valid": n_ok, "results": results[:10]}, detail=detail)
        return results

    def rgb_fn(a):
        a = np.asarray(a)
        if a.ndim != 3 or a.shape[2] not in (3, 4):
            return False, {"shape": list(a.shape), "why": "not HxWx3/4"}
        rgb = a[..., :3].astype(np.float64)
        scale = 255.0 if a.dtype == np.uint8 else 1.0
        std = float(rgb.std() / scale)
        ok = std > 0.004
        return ok, {"shape": list(a.shape), "dtype": str(a.dtype), "norm_std": round(std, 5),
                    "why": "" if ok else "blank/constant image"}

    rgb_res = judge("rgb", "V10", "RGB frames decoded and non-blank", True, rgb_fn)
    shapes = {tuple(r["shape"][:2]) for r in rgb_res if r.get("ok") and "shape" in r}
    if shapes and shapes != {TARGET_RGB_HW}:
        rep.add("V10w", "RGB resolution vs 1280x720 simulation target", "WARN", blocking=False,
                evidence={"observed_hw": sorted(list(s) for s in shapes), "target_hw": list(TARGET_RGB_HW)})

    def depth_fn(a):
        a = np.asarray(a, dtype=np.float64)
        a = np.squeeze(a)
        if a.ndim != 2:
            return False, {"shape": list(a.shape), "why": "not 2-D after squeeze"}
        fin = np.isfinite(a) & (a > 0)
        inr = fin & (a >= DEPTH_MIN_M) & (a <= DEPTH_MAX_M)
        frac = float(inr.sum()) / a.size
        ev = {"shape": list(a.shape), "finite_positive": int(fin.sum()), "in_range": int(inr.sum()),
              "in_range_fraction": round(frac, 5)}
        if inr.any():
            v = a[inr]
            ev.update(min_m=round(float(v.min()), 4), median_m=round(float(np.median(v)), 4),
                      max_m=round(float(v.max()), 4))
        ok = frac >= DEPTH_MIN_VALID_FRACTION
        ev["why"] = "" if ok else "fewer than %.0f%% pixels in [%.2f, %.0f] m" % (
            DEPTH_MIN_VALID_FRACTION * 100, DEPTH_MIN_M, DEPTH_MAX_M)
        return ok, ev

    judge("depth", "V11", "Depth frames with values in [0.10, 100] m", True, depth_fn)

    def lidar_fn(a):
        if isinstance(a, tuple) and a and a[0] in ("PLY_COUNT", "PCD_COUNT"):
            return a[1] > 0, {"header_point_count": a[1], "why": "" if a[1] > 0 else "zero points",
                              "note": "header-only check"}
        xyz = _xyz_from(a, np)
        if xyz is None:
            return False, {"shape": list(np.asarray(a).shape), "why": "cannot interpret as XYZ points"}
        fin = np.isfinite(xyz).all(axis=1)
        nf = int(fin.sum())
        ev = {"points": int(xyz.shape[0]), "finite_points": nf}
        if nf:
            r = np.linalg.norm(xyz[fin], axis=1)
            ev.update(range_min_m=round(float(r.min()), 4), range_median_m=round(float(np.median(r)), 4),
                      range_max_m=round(float(r.max()), 4), nonzero_points=int((r > 1e-6).sum()))
            ok = ev["nonzero_points"] > 0
        else:
            ok = False
        ev["why"] = "" if ok else "no finite non-zero points"
        return ok, ev

    judge("lidar", "V12", "LiDAR point data decoded with finite points", True, lidar_fn)

    def seg_fn(a):
        a = np.asarray(a)
        u = np.unique(a.reshape(-1, a.shape[-1]) if a.ndim == 3 else a.reshape(-1), axis=0)
        return len(u) >= 2, {"shape": list(a.shape), "unique_ids": int(len(u)),
                             "why": "" if len(u) >= 2 else "single id only"}

    judge("segmentation", "V13a", "Segmentation data (Step 3 target; informative here)", False, seg_fn)

    def norm_fn(a):
        a = np.asarray(a, dtype=np.float64)
        if a.ndim != 3 or a.shape[2] not in (3, 4):
            return False, {"shape": list(a.shape), "why": "not HxWx3/4"}
        fin = float(np.isfinite(a[..., :3]).all(axis=2).mean())
        return fin > 0.01, {"shape": list(a.shape), "finite_fraction": round(fin, 5)}

    judge("normals", "V13b", "Surface-normal data (Step 3 target; informative here)", False, norm_fn)

    if unclassified:
        rep.add("V13u", "Unclassified data files", "INFO", blocking=False,
                evidence={"files": [str(p.relative_to(run_dir)) for p in unclassified[:50]]})


def check_log(rep: Report, log_path, ctx):
    if not log_path:
        rep.add("V15", "Run log scanned", "FAIL", detail="no --log supplied; exit code alone is not evidence")
        return
    lp = Path(log_path)
    if not lp.is_file():
        rep.add("V15", "Run log scanned", "FAIL", detail="log missing: %s" % lp)
        return
    text = lp.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    fatal, benign, other_errors = [], [], []
    for i, ln in enumerate(lines, 1):
        hit = next((p for p in FATAL_LOG_PATTERNS if re.search(p, ln)), None)
        if hit:
            fatal.append({"line": i, "pattern": hit, "text": ln.strip()[:300]})
            continue
        kb = next((why for p, why in KNOWN_NONBLOCKING_PATTERNS if re.search(p, ln)), None)
        if kb and re.search(r"\[(Error|Warning)\]|warn|error", ln, re.I):
            benign.append({"line": i, "class": kb, "text": ln.strip()[:200]})
        elif "[Error]" in ln:
            other_errors.append({"line": i, "text": ln.strip()[:300]})
    sentinels = sorted({m.group(0) for m in re.finditer(r"\b[A-Z0-9_]+_SENSOR=[A-Z_]+\b", text)})
    ctx["log_sentinels"] = sentinels
    rep.add("V15", "Run log free of fatal patterns", "FAIL" if fatal else "PASS",
            evidence={"log": str(lp), "lines": len(lines), "fatal": fatal[:40], "sensor_sentinels": sentinels})
    if benign:
        rep.add("V15b", "Known non-blocking Kit warnings", "INFO", blocking=False,
                evidence={"count": len(benign), "samples": benign[:15]})
    if other_errors:
        rep.add("V15e", "Unclassified [Error] log lines (review)", "WARN", blocking=False,
                evidence={"count": len(other_errors), "samples": other_errors[:25]})


def check_script_manifest(rep: Report, run_dir: Path, ctx):
    m = run_dir / "manifest.json"
    if not m.is_file():
        rep.add("V16", "Script-written manifest.json", "WARN", blocking=False,
                detail="absent; validator run_manifest.json is the authoritative lineage record")
        return
    try:
        data = json.loads(m.read_text(encoding="utf-8-sig"))
        ctx["script_manifest"] = data
        rep.add("V16", "Script-written manifest.json parseable", "PASS",
                evidence={"keys": sorted(data.keys()) if isinstance(data, dict) else type(data).__name__})
    except Exception as e:
        rep.add("V16", "Script-written manifest.json parseable", "FAIL", detail=str(e)[:300])


# --------------------------------------------------------------------- outputs

def _isaac_version(isaac_root):
    if not isaac_root:
        return None
    for name in ("VERSION", "version.txt"):
        p = Path(isaac_root) / name
        if p.is_file():
            return p.read_text(errors="replace").strip()[:200]
    return None


def write_outputs(out_dir: Path, rep: Report, ctx, args, status):
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        from pxr import Usd
        pxr_version = ".".join(str(x) for x in Usd.GetVersion())
    except Exception:
        pxr_version = None

    def sha_or_none(p):
        return _sha256_file(Path(p)) if p and Path(p).is_file() else None

    configs = {}
    for c in args.config or []:
        configs[c] = sha_or_none(c)

    report = {
        "validator": "tools/phase2/validate_phase2_step1.py",
        "validator_version": VALIDATOR_VERSION,
        "timestamp_utc": _now(),
        "run_id": args.run_id,
        "status": status,
        "blocking_failures": [c["id"] for c in rep.blocking_failures],
        "warnings": [c["id"] for c in rep.warnings],
        "checks": rep.checks,
    }
    (out_dir / "validation_report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")

    manifest = {
        "project": "aerora-adp24-ai",
        "aircraft": "AD-P24",
        "usd_vehicle_prim": VEHICLE_ROOT,
        "phase": "phase2_step1_sensorized",
        "run_id": args.run_id,
        "timestamp_utc": _now(),
        "simulator": "isaac_sim",
        "isaac_sim_version": _isaac_version(args.isaac_root),
        "pxr_version": pxr_version,
        "python": sys.version.split()[0],
        "host": platform.node(),
        "code": {
            "git_commit": args.git_commit,
            "script": args.script,
            "script_sha256": sha_or_none(args.script),
            "validator_version": VALIDATOR_VERSION,
        },
        "configuration": configs,
        "lineage": {
            "phase1_baseline_run_id": args.phase1_run_id,
            "phase1_baseline_s3": args.phase1_s3,
        },
        "artifact": {
            "usd": str(Path(args.usd).name) if args.usd else None,
            "usd_size_bytes": ctx.get("usd_size_bytes"),
            "default_prim": ctx.get("default_prim"),
            "camera_prims": ctx.get("camera_prims"),
            "lidar_prims": ctx.get("lidar_prims"),
            "semantic_classes": ctx.get("semantic_classes"),
            "custom_metadata_count": ctx.get("custom_metadata_count"),
            "data_files_by_kind": ctx.get("data_files_by_kind"),
        },
        "files": ctx.get("files", []),
        "validation": {"status": status, "report": "validation_report.json",
                       "blocking_failures": report["blocking_failures"], "warnings": report["warnings"]},
        "sensor_targets_note": "1280x720 RGB, depth 0.10-100 m, OS1-32 20 Hz 512 are SIMULATION TARGETS, "
                               "not physical sensor specifications.",
        "verification": {
            "physical_geometry_verified": False, "mass_properties_verified": False,
            "propulsion_verified": False, "sensor_calibration_verified": False,
            "flight_dynamics_verified": False,
        },
        "safety": {
            "ai_direct_motor_control": False, "autonomous_paint_activation": False,
            "physical_flight_release": False,
        },
        "release_status": "simulation_artifact_only",
    }
    (out_dir / "run_manifest.json").write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")

    md = ["# AD-P24 Phase 2 Step 1 - Validation Report", "",
          "| Field | Value |", "|---|---|",
          "| Run ID | `%s` |" % args.run_id,
          "| Status | **%s** |" % status,
          "| Validator | v%s |" % VALIDATOR_VERSION,
          "| Isaac Sim | %s |" % (manifest["isaac_sim_version"] or "UNKNOWN"),
          "| pxr | %s |" % (pxr_version or "UNKNOWN"),
          "| Git commit | `%s` |" % (args.git_commit or "UNKNOWN"),
          "| Script sha256 | `%s` |" % (manifest["code"]["script_sha256"] or "UNKNOWN"),
          "| Timestamp (UTC) | %s |" % report["timestamp_utc"], "",
          "Simulation artifact only. This report is not evidence of flight readiness, "
          "sensor calibration, or physical performance.", "",
          "| ID | Check | Status | Detail |", "|---|---|---|---|"]
    for c in rep.checks:
        md.append("| %s | %s | %s | %s |" % (c["id"], c["title"], c["status"],
                                               (c["detail"] or "").replace("|", "/")[:200]))
    (out_dir / "validation_report.md").write_text("\n".join(md) + "\n", encoding="utf-8")


# --------------------------------------------------------------------- main

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--usd", help="default: <run-dir>/phase2_step1_sensorized.usda")
    ap.add_argument("--log", help="captured stdout+stderr of the Isaac run (required for PASS)")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--script")
    ap.add_argument("--git-commit")
    ap.add_argument("--isaac-root")
    ap.add_argument("--config", action="append", help="config file to fingerprint (repeatable)")
    ap.add_argument("--phase1-run-id", default="adp24_phase1_20260930_095714")
    ap.add_argument("--phase1-s3", default="s3://aerora-adp24-273709947018-us-east-1/simulation/phase1/"
                                           "adp24_phase1_20260930_095714/")
    ap.add_argument("--run-start", type=float, help="epoch seconds; files older than this are stale")
    ap.add_argument("--required-prims-json", help="JSON list overriding the Phase 1 baseline prim list")
    ap.add_argument("--no-simapp-fallback", action="store_true")
    args = ap.parse_args(argv)

    run_dir = Path(args.run_dir)
    args.usd = args.usd or str(run_dir / "phase2_step1_sensorized.usda")
    required = DEFAULT_REQUIRED_PRIMS
    if args.required_prims_json:
        required = json.loads(Path(args.required_prims_json).read_text())

    rep, ctx, app = Report(), {}, None
    try:
        app = _import_pxr(not args.no_simapp_fallback)
        if not run_dir.is_dir():
            rep.add("V01", "Run directory exists", "FAIL", detail="missing: %s" % run_dir)
        else:
            rep.add("V01", "Run directory exists", "PASS", evidence={"run_dir": str(run_dir)})
            check_usd(rep, Path(args.usd), required, ctx)
            check_data(rep, run_dir, args.run_start, Path(args.usd), ctx)
            check_script_manifest(rep, run_dir, ctx)
        check_log(rep, args.log, ctx)
        status = "FAIL" if rep.blocking_failures else "PASS"
        write_outputs(Path(args.out_dir), rep, ctx, args, status)
        # Print before any SimulationApp shutdown: Kit may terminate the process on close().
        print("VALIDATION_STATUS=%s" % status)
        print("VALIDATION_BLOCKING=%s" % ",".join(c["id"] for c in rep.blocking_failures))
        print("VALIDATION_WARNINGS=%s" % ",".join(c["id"] for c in rep.warnings))
        for c in rep.checks:
            print("CHECK %-5s %-5s %s%s" % (c["id"], c["status"], c["title"],
                                            (" :: " + c["detail"][:160]) if c["detail"] else ""))
        sys.stdout.flush()
        rc = 0 if status == "PASS" else 1
    except Exception:
        tb = traceback.format_exc()
        print(tb, file=sys.stderr)
        try:
            rep.add("VXX", "Validator internal error", "FAIL", detail=tb[-800:])
            write_outputs(Path(args.out_dir), rep, ctx, args, "ERROR")
        except Exception:
            pass
        print("VALIDATION_STATUS=ERROR")
        sys.stdout.flush()
        rc = 2
    finally:
        if app is not None:
            # Kit's SimulationApp.close() terminates the process with exit code 0, which hid FAIL results
            # (run adp24_phase2_step1_20261009_200039: VALIDATION_STATUS=FAIL, VALIDATION_RC=0 -> published).
            # Outputs are already written and flushed, so end the process with the REAL code, without close().
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(rc)
    return rc


if __name__ == "__main__":
    sys.exit(main())
