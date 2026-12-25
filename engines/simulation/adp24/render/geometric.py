"""Geometric camera renderer: exact labels + a simple shaded RGB.

Labels (ground truth for the simulated scene):
  depth      float32 (H,W) z-depth in metres, 0 = invalid (no hit / outside [min,max])
  semantic   uint8   (H,W) class id (adp24.classes), 0 = void
  instance   uint16  (H,W) instance id, 0 = void
  normals    float32 (H,W,3) unit surface normal in the CAMERA OPTICAL frame, 0 where invalid
  paintable  bool    (H,W)
  coated     bool    (H,W) already-coated region of the target wall (coverage ground truth)

RGB from this module is labelled rgb_source="geometric_shading": Lambert + Blinn-Phong with
hard shadows and procedural texture. It is NOT photoreal; it exists for pipeline smoke tests
and as a fallback. Photoreal RGB comes from Isaac Sim (rgb_source="isaac_rtx").
"""
from __future__ import annotations

from typing import Dict

import numpy as np

from ..scene.spec import SceneSpec
from ..sensors.models import PinholeCamera, camera_optical_pose
from ..sensors.raycast import cast, occluded


def _lookup(prims, idx, attr_fn, dtype, default=0):
    table = np.array([attr_fn(p) for p in prims] + [default], dtype=dtype)
    return table[np.where(idx >= 0, idx, len(prims))]


def _value_noise(x, y, seed):
    """Cheap deterministic pseudo-noise in [0,1] from local surface coordinates."""
    s = (seed % 9973) * 0.001
    v = (np.sin(x * 12.9898 + y * 78.233 + s) * 43758.5453)
    v = v - np.floor(v)
    w = (np.sin(x * 3.1 + s * 7) * np.cos(y * 2.7 - s * 3) + 1) * 0.5
    return 0.6 * v + 0.4 * w


def render_labels(spec: SceneSpec, cam: PinholeCamera) -> Dict:
    R, t = camera_optical_pose(spec)
    d_opt = cam.optical_rays()
    d_w = d_opt @ R.T
    h = cast(t, d_w, spec.primitives, max_range=cam.depth_max / max(1e-6, d_opt[:, 2].min()))
    prims = spec.primitives
    zdepth = np.where(np.isfinite(h.t), h.t * d_opt[:, 2], 0.0)
    valid = (zdepth >= cam.depth_min) & (zdepth <= cam.depth_max) & (h.prim >= 0)
    idx = np.where(valid, h.prim, -1)
    semantic = _lookup(prims, idx, lambda p: p.class_id, np.uint8)
    instance = _lookup(prims, idx, lambda p: p.instance_id, np.uint16)
    paintable = _lookup(prims, idx, lambda p: p.is_paintable, bool, False)
    coated = np.zeros(len(idx), bool)
    for i, p in enumerate(prims):
        if not p.coated_rects:
            continue
        on = (idx == i) & (h.local[:, 1] < -p.half_extents[1] + 1e-4)   # front (-local Y) face only
        if not on.any():
            continue
        lx, lz = h.local[:, 0], h.local[:, 2]
        for x0, x1, z0, z1 in p.coated_rects:
            coated |= on & (lx >= x0) & (lx <= x1) & (lz >= z0) & (lz <= z1)
    n_cam = h.normal @ R            # world -> optical frame
    n_cam = np.where(valid[:, None], n_cam, 0.0)
    H, W = cam.height, cam.width
    return {
        "depth": np.where(valid, zdepth, 0.0).reshape(H, W).astype(np.float32),
        "semantic": semantic.reshape(H, W),
        "instance": instance.reshape(H, W),
        "normals": n_cam.reshape(H, W, 3).astype(np.float32),
        "paintable": paintable.reshape(H, W),
        "coated": coated.reshape(H, W),
        "_hits": h, "_dirs_world": d_w, "_origin": t, "_valid": valid,
    }


def shade_rgb(spec: SceneSpec, cam: PinholeCamera, labels: Dict, shadows: bool = True,
              ambient_floor: float = 0.0, rng: np.random.Generator = None) -> np.ndarray:
    h, d_w, origin, valid = labels["_hits"], labels["_dirs_world"], labels["_origin"], labels["_valid"]
    prims = spec.primitives
    idx = np.where(valid, h.prim, -1)
    alb = _lookup(prims, idx, lambda p: p.material.albedo, np.float64, (0, 0, 0)).reshape(-1, 3)
    tex = _lookup(prims, idx, lambda p: p.material.texture_strength, np.float64)
    stain = _lookup(prims, idx, lambda p: p.material.stain_density, np.float64)
    seed = _lookup(prims, idx, lambda p: p.material.texture_seed, np.int64)
    rough = _lookup(prims, idx, lambda p: p.material.roughness, np.float64, 1.0)
    metal = _lookup(prims, idx, lambda p: p.material.metallic, np.float64)
    lx, ly, lz = h.local[:, 0], h.local[:, 1], h.local[:, 2]
    n1 = _value_noise(lx * 9 + ly * 5, lz * 9, seed)
    n2 = _value_noise(lx * 1.3, lz * 1.1 + ly, seed + 11)
    alb = alb * (1 + tex[:, None] * (n1[:, None] - 0.5) * 2)
    blot = (n2 > 1 - 0.5 * stain) & (stain > 0)
    alb = np.where(blot[:, None], alb * 0.55, alb)
    coat = labels["coated"].reshape(-1)
    alb = np.where(coat[:, None], np.array([0.92, 0.92, 0.90]) * (1 + 0.02 * (n1[:, None] - 0.5)), alb)
    alb = np.clip(alb, 0, 1)

    pts = origin + d_w * np.where(np.isfinite(h.t), h.t, 0)[:, None]
    n = h.normal
    view = -d_w
    col = np.zeros_like(alb)
    sel = np.where(valid)[0]
    for L in spec.lights:
        lc = np.asarray(L.color, float) * L.intensity
        if L.kind == "dome":
            sky = 0.6 + 0.4 * np.clip(n[:, 2], 0, 1)
            col += alb * lc * max(ambient_floor, 1.0) * sky[:, None]
            continue
        if L.kind == "distant":
            ldir = -np.asarray(L.direction, float)
            ldir = np.broadcast_to(ldir / np.linalg.norm(ldir), pts.shape)
            dist = np.full(len(pts), np.inf)
            atten = np.ones(len(pts))
        else:
            v = np.asarray(L.position, float) - pts
            dist = np.linalg.norm(v, axis=1)
            ldir = v / np.maximum(dist, 1e-6)[:, None]
            atten = 1.0 / (1.0 + 0.09 * dist + 0.032 * dist ** 2)
        ndl = np.clip((n * ldir).sum(1), 0, 1)
        lit = ndl > 0
        if shadows and L.cast_shadows:
            cand = sel[lit[sel]]
            if len(cand):
                occ = occluded(pts[cand] + n[cand] * 2e-3, ldir[cand], dist[cand], prims)
                lit[cand[occ]] = False
        hv = ldir + view
        hv /= np.maximum(np.linalg.norm(hv, axis=1, keepdims=True), 1e-9)
        shin = 2.0 + 120.0 * (1 - rough) ** 2
        spec_term = np.clip((n * hv).sum(1), 0, 1) ** shin * (0.04 + 0.6 * metal) * (1 - rough * 0.7)
        contrib = (alb * ndl[:, None] + spec_term[:, None]) * lc * atten[:, None]
        col += np.where(lit[:, None], contrib, 0.0)
    # sky / void background
    sky = np.array([0.62, 0.70, 0.80]) * (0.6 + 0.4 * np.clip(d_w[:, 2], 0, 1))[:, None]
    dome_i = sum(L.intensity for L in spec.lights if L.kind == "dome")
    col = np.where(valid[:, None], col, sky * min(1.5, 0.4 + dome_i))
    # camera-like auto exposure: 90th-percentile luminance -> 0.8, gain limited to [0.25, 4];
    # read noise grows with gain (dark scenes look dark AND noisy, as a real camera would)
    lum = col.mean(1)
    ref = float(np.percentile(lum, 90)) if lum.size else 1.0
    gain = float(np.clip(0.8 / max(ref, 1e-4), 0.25, 4.0))
    col = col * gain
    if rng is not None:
        col = col + rng.normal(0.0, 0.004 * gain, col.shape)
    img = np.clip(col, 0, 1) ** (1 / 2.2)
    return (img.reshape(cam.height, cam.width, 3) * 255 + 0.5).astype(np.uint8)
