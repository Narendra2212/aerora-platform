"""Phase 2 Step 4: dataset QA.

Every sample is checked; failures are MOVED to <run_dir>/rejected/<sample_id>/ with a
rejection.json (never deleted). Accepted samples stay in <run_dir>/samples/.

Check codes (blocking unless marked W):
  Q01 meta.json present and parseable          Q09 depth range / validity / agreement with semantics
  Q02 schema v1.1 required fields + types       Q10 normals unit length and facing the camera
  Q03 every artifact file exists                Q11 LiDAR finite, enough points, ranges/rings/classes valid
  Q04 sha256 + byte size match meta (manifest)  Q12 metadata completeness (state/surface finite)
  Q05 every image decodes                       Q13 RGB not blank / not saturated
  Q06 resolutions match intrinsics, all equal   Q14 Isaac depth cross-check (Isaac backend only)
  Q07 frame id / timestamp consistency          Q15 exact duplicate / thumbnail-identical across scenes
  Q08 label ids known; instance->class unique   Q16 camera faces the target wall (incidence < 90 deg)
  W01 near-duplicate within the same scene (warning)   W02 target wall mostly occluded (warning)
"""
from __future__ import annotations

import json
import math
import shutil
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, List

import numpy as np

from ..classes import CLASS_NAMES, NUM_CLASSES
from ..config import sha256_file, utc_iso, write_json
from ..sample import png
from ..sample.writer import decode_depth, decode_normals

REQUIRED = {"scenario_id": str, "frame_id": int, "simulator": str, "timestamp_s": (int, float), "artifacts": dict,
            "schema_version": str, "sample_id": str, "run_id": str, "scene_id": str, "seed": int,
            "simulator_version": str, "rgb_source": str, "code_version": str, "label_schema_version": str,
            "sensors": dict, "vehicle_state": dict, "surface_relationship": dict, "lineage": dict,
            "physical_verification": dict}
ARTIFACTS = ["rgb", "depth", "semantic", "instance", "normals", "masks", "lidar"]


def thumb_signature(rgb: np.ndarray) -> str:
    """Near-duplicate signature: 16x16 colour thumbnail quantised to 16 levels/channel.

    Equal signatures = visually identical at thumbnail scale. (An 8x8 grey average hash was tried
    first and collided on plain industrial walls, flagging distinct scenes as duplicates.)
    """
    a = rgb[..., :3].astype(np.float32)
    h, w = a.shape[:2]
    ys = np.arange(16) * h // 16
    xs = np.arange(16) * w // 16
    cnt = np.diff(np.append(ys, h))[:, None] * np.diff(np.append(xs, w))[None, :]
    small = np.add.reduceat(np.add.reduceat(a, ys, axis=0), xs, axis=1) / cnt[..., None]
    q = np.clip(small // 16, 0, 15).astype(np.uint8)
    import hashlib
    return hashlib.sha256(q.tobytes()).hexdigest()[:32]


def ahash(rgb: np.ndarray) -> int:
    g = rgb[..., :3].astype(np.float32).mean(-1)
    h, w = g.shape
    ys = (np.arange(8) * h // 8)
    xs = (np.arange(8) * w // 8)
    small = np.add.reduceat(np.add.reduceat(g, ys, axis=0), xs, axis=1)
    bits = (small > small.mean()).flatten()
    return int("".join("1" if b else "0" for b in bits), 2)


def _finite(x) -> bool:
    if isinstance(x, (int, float)):
        return math.isfinite(x)
    if isinstance(x, (list, tuple)):
        return all(_finite(v) for v in x)
    return True


class SampleCheck:
    def __init__(self, sample_dir: Path, cfg: Dict):
        self.d = sample_dir
        self.cfg = cfg
        self.fail: List[str] = []
        self.warn: List[str] = []
        self.meta = None
        self.rgb_hash = None
        self.ahash = None
        self.thumb = None
        self.stats = {}

    def f(self, code, msg):
        self.fail.append("%s %s" % (code, msg))

    def run(self) -> "SampleCheck":
        d = self.d
        try:
            self.meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        except Exception as e:
            self.f("Q01", "meta.json unreadable: %s" % e)
            return self
        m = self.meta
        for k, t in REQUIRED.items():
            if k not in m or m[k] is None:
                self.f("Q02", "missing field %s" % k)
            elif not isinstance(m[k], t) or (t is int and isinstance(m[k], bool)):
                self.f("Q02", "field %s has type %s" % (k, type(m[k]).__name__))
        if m.get("schema_version") != "1.1":
            self.f("Q02", "schema_version %r != 1.1" % m.get("schema_version"))
        if m.get("simulator") not in ("isaac_sim", "gazebo", "adp24_geometric"):
            self.f("Q02", "simulator %r not in schema enum" % m.get("simulator"))
        if self.fail:
            return self
        arts = m["artifacts"]
        for a in ARTIFACTS:
            if a not in arts:
                self.f("Q03", "artifact %s not listed" % a)
                continue
            p = d / arts[a]["path"]
            if not p.is_file():
                self.f("Q03", "artifact file missing: %s" % arts[a]["path"])
                continue
            if p.stat().st_size != arts[a]["bytes"] or sha256_file(p) != arts[a]["sha256"]:
                self.f("Q04", "sha256/size mismatch: %s" % arts[a]["path"])
        if self.fail:
            return self
        imgs = {}
        for a in ("rgb", "depth", "semantic", "instance", "normals", "masks"):
            try:
                imgs[a] = png.read(d / arts[a]["path"])
            except Exception as e:
                self.f("Q05", "%s does not decode: %s" % (a, e))
        try:
            lid = np.load(d / arts["lidar"]["path"])
            pts = lid["points"]
        except Exception as e:
            self.f("Q05", "lidar does not load: %s" % e)
            return self
        if self.fail:
            return self
        intr = m["sensors"]["camera"]["intrinsics"]
        H, W = intr["height"], intr["width"]
        for a, im in imgs.items():
            if im.shape[:2] != (H, W):
                self.f("Q06", "%s is %dx%d, expected %dx%d" % (a, im.shape[1], im.shape[0], W, H))
        if self.fail:
            return self
        if m["frame_id"] < 0 or m["timestamp_s"] < 0:
            self.f("Q07", "negative frame id / timestamp")
        sem, inst = imgs["semantic"], imgs["instance"]
        bad = set(np.unique(sem).tolist()) - set(range(NUM_CLASSES))
        if bad:
            self.f("Q08", "unknown semantic ids %s" % sorted(bad))
        pairs = np.unique(np.stack([inst.ravel(), sem.ravel()], 1), axis=0)
        per_inst = Counter(pairs[:, 0].tolist())
        multi = [i for i, c in per_inst.items() if c > 1]
        if multi:
            self.f("Q08", "instances with >1 class: %s" % multi[:5])
        depth = decode_depth(imgs["depth"])
        valid = depth > 0
        vf = float(valid.mean())
        self.stats["valid_depth_fraction"] = vf
        if vf < self.cfg["min_valid_depth_fraction"]:
            self.f("Q09", "valid depth fraction %.3f < %.3f" % (vf, self.cfg["min_valid_depth_fraction"]))
        if valid.any():
            dmin, dmax = intr["depth_min_m"], intr["depth_max_m"]
            if depth[valid].min() < dmin - 0.002 or depth[valid].max() > dmax + 0.002:
                self.f("Q09", "depth outside [%.2f, %.1f]" % (dmin, dmax))
        agree = float(((sem > 0) == valid).mean())
        if agree < self.cfg["depth_semantic_agreement"]:
            self.f("Q09", "depth/semantic validity agreement %.4f" % agree)
        n = decode_normals(imgs["normals"])
        if valid.any():
            nv = n[valid]
            unit_err = float(np.abs(np.linalg.norm(nv, axis=1) - 1).mean())
            vv, uu = np.nonzero(valid)
            rays = np.stack([(uu - intr["cx"]) / intr["fx"], (vv - intr["cy"]) / intr["fy"], np.ones(len(uu))], 1)
            rays /= np.linalg.norm(rays, axis=1, keepdims=True)
            facing = float(((nv * rays).sum(1) <= 0.02).mean())   # 8-bit quantisation margin
            self.stats.update(normal_unit_error=unit_err, normal_facing_fraction=facing)
            if unit_err > self.cfg["normal_unit_tolerance"]:
                self.f("Q10", "normal unit error %.3f" % unit_err)
            if facing < 0.99:
                self.f("Q10", "only %.3f of normals face the camera" % facing)
        lc = m["sensors"]["lidar"]
        if pts.ndim != 2 or pts.shape[1] != 6 or not np.isfinite(pts).all():
            self.f("Q11", "lidar points malformed/non-finite")
        else:
            rng = np.linalg.norm(pts[:, :3], axis=1)
            self.stats["lidar_points"] = int(len(pts))
            if len(pts) < self.cfg["min_lidar_points"]:
                self.f("Q11", "only %d lidar points" % len(pts))
            if len(pts) and (rng.min() < lc["range_min_m"] - 0.05 or rng.max() > lc["range_max_m"] + 0.05):
                self.f("Q11", "lidar range outside [%.2f, %.1f]" % (lc["range_min_m"], lc["range_max_m"]))
            if len(pts) and (pts[:, 4].min() < 0 or pts[:, 4].max() >= lc["channels"]):
                self.f("Q11", "lidar ring index out of range")
            if len(pts) and not set(np.unique(pts[:, 5]).astype(int).tolist()) <= set(range(1, NUM_CLASSES)):
                self.f("Q11", "lidar class ids invalid")
        vs, sr = m["vehicle_state"], m["surface_relationship"]
        for k in ("position_m", "orientation_wxyz"):
            if not _finite(vs.get(k)) or vs.get(k) is None:
                self.f("Q12", "vehicle_state.%s missing/non-finite" % k)
        for k in ("standoff_m", "incidence_deg"):
            if not isinstance(sr.get(k), (int, float)) or not math.isfinite(sr[k]):
                self.f("Q12", "surface_relationship.%s missing/non-finite" % k)
        if abs(np.linalg.norm(vs.get("orientation_wxyz", [0, 0, 0, 0])) - 1) > 1e-3:
            self.f("Q12", "orientation quaternion not unit")
        rgb = imgs["rgb"][..., :3]
        sd = float(rgb.std())
        sat = float(((rgb <= 2) | (rgb >= 253)).all(-1).mean())
        self.stats.update(rgb_std=sd, rgb_saturated_fraction=sat)
        if sd < self.cfg["rgb_min_std"]:
            self.f("Q13", "rgb blank (std %.2f)" % sd)
        if sat > self.cfg["rgb_max_saturated_fraction"]:
            self.f("Q13", "rgb saturated (%.3f)" % sat)
        if "isaac_depth" in arts:
            idp = decode_depth(png.read(d / arts["isaac_depth"]["path"]))
            both = valid & (idp > 0)
            overlap = float(both.sum() / max(1, valid.sum()))
            med = float(np.median(np.abs(idp[both] - depth[both]))) if both.any() else float("inf")
            self.stats.update(isaac_depth_overlap=overlap, isaac_depth_median_abs_err_m=med)
            if overlap < self.cfg["isaac_depth_min_overlap"] or med > self.cfg["isaac_depth_tolerance_m"]:
                self.f("Q14", "isaac/analytic depth mismatch: overlap %.2f, median err %.3f m" % (overlap, med))
        if not sr.get("incidence_deg", 180.0) < 90.0:
            self.f("Q16", "camera does not face the target wall (incidence %.1f deg)" % sr.get("incidence_deg", -1))
        tw = sr.get("target_wall_pixel_fraction", 0.0)
        if tw < self.cfg["min_target_wall_fraction"]:
            self.warn.append("W02 target wall fraction %.3f (view occluded by wall features/clutter)" % tw)
        self.rgb_hash = arts["rgb"]["sha256"]
        self.ahash = ahash(rgb)
        self.thumb = thumb_signature(rgb)
        self.stats["class_pixels"] = {CLASS_NAMES[int(k)]: int(v) for k, v in zip(*np.unique(sem, return_counts=True))}
        return self


def run_qa(run_dir, cfg: Dict, move_rejected: bool = True, log=print) -> Dict:
    run_dir = Path(run_dir)
    samples = sorted(p for p in (run_dir / "samples").iterdir() if p.is_dir()) if (run_dir / "samples").is_dir() else []
    checks = [SampleCheck(p, cfg).run() for p in samples]
    # duplicates (Q15) - deterministic: the lexicographically first sample is kept
    seen_sha, seen_hash = {}, {}
    for c in checks:
        if c.fail or c.meta is None:
            continue
        if c.rgb_hash in seen_sha:
            c.f("Q15", "exact RGB duplicate of %s" % seen_sha[c.rgb_hash])
            continue
        seen_sha[c.rgb_hash] = c.meta["sample_id"]
        hit = seen_hash.get(c.thumb)
        if hit is not None:
            if hit[1] != c.meta["scene_id"]:
                c.f("Q15", "near-duplicate (thumbnail signature) of %s" % hit[0])
            else:
                c.warn.append("W01 near-duplicate within scene of %s" % hit[0])
        if not c.fail and hit is None:
            seen_hash[c.thumb] = (c.meta["sample_id"], c.meta["scene_id"])
    # Q07 per-scene monotonic timestamps
    by_scene = defaultdict(list)
    for c in checks:
        if c.meta and not c.fail:
            by_scene[c.meta["scene_id"]].append(c)
    for sc, lst in by_scene.items():
        lst.sort(key=lambda c: c.meta["frame_id"])
        ts = [c.meta["timestamp_s"] for c in lst]
        if any(b <= a for a, b in zip(ts, ts[1:])):
            for c in lst:
                c.f("Q07", "non-monotonic timestamps in scene %s" % sc)

    accepted, rejected = [], []
    reasons = Counter()
    class_pixels = Counter()
    rej_dir = run_dir / "rejected"
    for c in checks:
        sid = c.d.name
        if c.fail:
            for r in c.fail:
                reasons[r.split()[0]] += 1
            rejected.append({"sample_id": sid, "reasons": c.fail})
            if move_rejected:
                rej_dir.mkdir(parents=True, exist_ok=True)
                dest = rej_dir / sid
                if dest.exists():
                    shutil.rmtree(dest)
                shutil.move(str(c.d), str(dest))
                write_json(dest / "rejection.json", {"sample_id": sid, "reasons": c.fail, "qa_utc": utc_iso()})
        else:
            accepted.append({"sample_id": sid, "path": "samples/%s" % sid, "scene_id": c.meta["scene_id"],
                             "run_id": c.meta["run_id"], "simulator": c.meta["simulator"],
                             "rgb_source": c.meta["rgb_source"], "ahash": "%016x" % c.ahash, "thumb_signature": c.thumb,
                             "rgb_sha256": c.rgb_hash, "warnings": c.warn, "stats": c.stats,
                             "scene_params": c.meta.get("scene_params", {})})
            class_pixels.update(c.stats.get("class_pixels", {}))
    with open(run_dir / "accepted_index.jsonl", "w", encoding="utf-8") as fh:
        for a in accepted:
            fh.write(json.dumps(a) + "\n")
    report = {"run_dir": str(run_dir), "qa_utc": utc_iso(), "total": len(checks), "accepted": len(accepted),
              "rejected": len(rejected), "rejection_reasons": dict(reasons), "rejected_samples": rejected,
              "class_pixel_totals": dict(class_pixels), "thresholds": cfg,
              "status": "PASS" if checks and accepted else "FAIL"}
    write_json(run_dir / "qa_report.json", report)
    _write_md(run_dir / "qa_report.md", report)
    log("QA total=%d accepted=%d rejected=%d reasons=%s" % (len(checks), len(accepted), len(rejected), dict(reasons)))
    return report


def _write_md(path: Path, r: Dict):
    lines = ["# AD-P24 synthetic dataset QA report", "", "| Field | Value |", "|---|---|",
             "| QA time (UTC) | %s |" % r["qa_utc"], "| Total samples | %d |" % r["total"],
             "| Accepted | %d |" % r["accepted"], "| Rejected (moved to rejected/) | %d |" % r["rejected"],
             "| Status | %s |" % r["status"], "", "## Rejection reasons", ""]
    lines += ["- %s: %d" % (k, v) for k, v in sorted(r["rejection_reasons"].items())] or ["- none"]
    lines += ["", "## Class pixel totals (accepted)", ""]
    tot = sum(r["class_pixel_totals"].values()) or 1
    lines += ["- %s: %.2f%%" % (k, 100.0 * v / tot) for k, v in sorted(r["class_pixel_totals"].items())]
    lines += ["", "Synthetic simulation data only. QA PASS is not evidence of model accuracy or flight readiness."]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
