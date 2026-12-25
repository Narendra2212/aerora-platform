"""Vectorised ray casting against analytic SceneSpec primitives (numpy only).

This is the exact-label engine of the synthetic generator: depth, segmentation, instance ids,
surface normals, paintable / coated masks and LiDAR returns are all computed from the same
analytic geometry that is written to USD (Isaac) and SDF (Gazebo). No learned or measured
component is involved, so these labels are ground truth *for the simulated scene*.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Sequence

import numpy as np

from ..scene.spec import Primitive

EPS = 1e-6


@dataclass
class Hits:
    t: np.ndarray        # (N,) distance along unit ray; inf if no hit
    prim: np.ndarray     # (N,) index into primitive list; -1 if no hit
    normal: np.ndarray   # (N,3) world unit normal (facing the ray origin)
    local: np.ndarray    # (N,3) hit point in the primitive's local frame


def _box(o, d, half):
    with np.errstate(divide="ignore", invalid="ignore"):
        inv = 1.0 / np.where(np.abs(d) < 1e-12, 1e-12, d)
        t1 = (-half - o) * inv
        t2 = (half - o) * inv
    tmin = np.minimum(t1, t2)
    tmax = np.maximum(t1, t2)
    tnear = tmin.max(axis=1)
    tfar = tmax.min(axis=1)
    axis = tmin.argmax(axis=1)
    hit = (tnear <= tfar) & (tfar > EPS)
    t = np.where(tnear > EPS, tnear, np.inf)        # origin inside a box -> ignore (no camera inside geometry)
    t = np.where(hit, t, np.inf)
    n = np.zeros_like(o)
    rows = np.arange(len(o))
    n[rows, axis] = -np.sign(d[rows, axis])
    return t, n


def _cylinder(o, d, r, hl):
    a = d[:, 0] ** 2 + d[:, 1] ** 2
    b = 2 * (o[:, 0] * d[:, 0] + o[:, 1] * d[:, 1])
    c = o[:, 0] ** 2 + o[:, 1] ** 2 - r * r
    disc = b * b - 4 * a * c
    t_side = np.full(len(o), np.inf)
    ok = (disc >= 0) & (a > 1e-12)
    sq = np.sqrt(np.where(ok, disc, 0))
    with np.errstate(divide="ignore", invalid="ignore"):
        for sgn in (-1.0, 1.0):
            t = (-b + sgn * sq) / (2 * a)
            z = o[:, 2] + t * d[:, 2]
            good = ok & (t > EPS) & (np.abs(z) <= hl) & (t < t_side)
            t_side = np.where(good, t, t_side)
        t_cap = np.full(len(o), np.inf)
        cap_sign = np.zeros(len(o))
        for zc in (-hl, hl):
            t = (zc - o[:, 2]) / np.where(np.abs(d[:, 2]) < 1e-12, 1e-12, d[:, 2])
            x = o[:, 0] + t * d[:, 0]
            y = o[:, 1] + t * d[:, 1]
            good = (t > EPS) & (x * x + y * y <= r * r) & (t < t_cap)
            t_cap = np.where(good, t, t_cap)
            cap_sign = np.where(good, np.sign(zc), cap_sign)
    use_cap = t_cap < t_side
    t = np.where(use_cap, t_cap, t_side)
    p = o + d * np.where(np.isfinite(t), t, 0)[:, None]
    n = np.zeros_like(o)
    n[:, 0] = p[:, 0] / r
    n[:, 1] = p[:, 1] / r
    n = np.where(use_cap[:, None], np.stack([np.zeros(len(o)), np.zeros(len(o)), cap_sign], 1), n)
    return t, n


def _sphere(o, d, r):
    b = 2 * (o * d).sum(1)
    c = (o * o).sum(1) - r * r
    disc = b * b - 4 * c
    ok = disc >= 0
    sq = np.sqrt(np.where(ok, disc, 0))
    t0 = (-b - sq) / 2
    t1 = (-b + sq) / 2
    t = np.where(t0 > EPS, t0, np.where(t1 > EPS, t1, np.inf))
    t = np.where(ok, t, np.inf)
    p = o + d * np.where(np.isfinite(t), t, 0)[:, None]
    return t, p / r


def _plane(o, d):
    dz = d[:, 2]
    with np.errstate(divide="ignore", invalid="ignore"):
        t = -o[:, 2] / np.where(np.abs(dz) < 1e-12, 1e-12, dz)
    t = np.where((t > EPS) & (np.abs(dz) > 1e-9), t, np.inf)
    n = np.zeros_like(o)
    n[:, 2] = 1.0
    return t, n


def bounding_radius(p: Primitive) -> float:
    if p.kind == "box":
        return float(np.linalg.norm(p.half_extents))
    if p.kind == "cylinder":
        return float(np.hypot(p.radius, p.half_length))
    if p.kind == "sphere":
        return float(p.radius)
    return float("inf")


def cast(origins: np.ndarray, dirs: np.ndarray, prims: Sequence[Primitive], max_range: float = np.inf,
         skip_classes=()) -> Hits:
    """Cast rays; dirs must be unit vectors. origins (N,3) or (3,).

    Broad phase: each primitive's bounding sphere culls rays that cannot hit it or cannot beat the
    current nearest hit; primitives are visited nearest-first so the early-out is effective.
    The narrow phase is exact, so culling never changes the result (tested).
    """
    dirs = np.asarray(dirs, dtype=np.float64)
    N = len(dirs)
    origins = np.broadcast_to(np.asarray(origins, dtype=np.float64), (N, 3))
    single_origin = origins.strides[0] == 0
    best_t = np.full(N, np.inf)
    best_p = np.full(N, -1, dtype=np.int32)
    best_n = np.zeros((N, 3))
    best_l = np.zeros((N, 3))
    o_ref = origins[0] if N else np.zeros(3)
    order = sorted(range(len(prims)), key=lambda i: (np.linalg.norm(np.asarray(prims[i].center) - o_ref)
                                                     - min(bounding_radius(prims[i]), 1e9)))
    for i in order:
        p = prims[i]
        if p.class_id in skip_classes:
            continue
        c = np.asarray(p.center, float)
        rad = bounding_radius(p)
        if np.isfinite(rad):
            if single_origin:
                oc = c - o_ref
                tca = dirs @ oc
                d2 = float(oc @ oc) - tca * tca
            else:
                oc = c - origins
                tca = (oc * dirs).sum(1)
                d2 = (oc * oc).sum(1) - tca * tca
            cand = np.nonzero((d2 <= rad * rad) & (tca + rad > EPS) & (tca - rad < best_t))[0]
        else:
            cand = np.arange(N)
        if len(cand) == 0:
            continue
        R = p.R()
        o = (origins[cand] - c) @ R      # = R^T (o - c) for each row
        d = dirs[cand] @ R
        if p.kind == "box":
            t, n = _box(o, d, np.asarray(p.half_extents, float))
        elif p.kind == "cylinder":
            t, n = _cylinder(o, d, float(p.radius), float(p.half_length))
        elif p.kind == "sphere":
            t, n = _sphere(o, d, float(p.radius))
        elif p.kind == "plane":
            t, n = _plane(o, d)
        else:
            raise ValueError(p.kind)
        closer = t < best_t[cand]
        if not closer.any():
            continue
        idx = cand[closer]
        tc = t[closer]
        best_t[idx] = tc
        best_p[idx] = i
        best_n[idx] = n[closer] @ R.T
        best_l[idx] = o[closer] + d[closer] * tc[:, None]
    best_t = np.where(best_t <= max_range, best_t, np.inf)
    best_p = np.where(np.isfinite(best_t), best_p, -1)
    # orient normals toward the ray origin
    flip = (best_n * dirs).sum(1) > 0
    best_n = np.where(flip[:, None], -best_n, best_n)
    nn = np.linalg.norm(best_n, axis=1, keepdims=True)
    best_n = np.where(nn > 0, best_n / np.maximum(nn, 1e-12), 0)
    return Hits(best_t, best_p, best_n, best_l)


def occluded(points: np.ndarray, to_light: np.ndarray, dist: np.ndarray, prims: Sequence[Primitive]) -> np.ndarray:
    """Shadow test: True where a primitive blocks the segment point -> light."""
    h = cast(points, to_light, prims)
    return h.t < dist - 1e-3


def cast_bruteforce(origins, dirs, prims, max_range=np.inf):
    """Reference implementation without culling (tests only)."""
    dirs = np.asarray(dirs, dtype=np.float64)
    N = len(dirs)
    origins = np.broadcast_to(np.asarray(origins, dtype=np.float64), (N, 3))
    best_t = np.full(N, np.inf)
    best_p = np.full(N, -1, dtype=np.int32)
    for i, p in enumerate(prims):
        R = p.R()
        o = (origins - np.asarray(p.center, float)) @ R
        d = dirs @ R
        t = {"box": lambda: _box(o, d, np.asarray(p.half_extents, float))[0],
             "cylinder": lambda: _cylinder(o, d, float(p.radius), float(p.half_length))[0],
             "sphere": lambda: _sphere(o, d, float(p.radius))[0],
             "plane": lambda: _plane(o, d)[0]}[p.kind]()
        closer = t < best_t
        best_t = np.where(closer, t, best_t)
        best_p = np.where(closer, i, best_p)
    best_t = np.where(best_t <= max_range, best_t, np.inf)
    return best_t, np.where(np.isfinite(best_t), best_p, -1)
