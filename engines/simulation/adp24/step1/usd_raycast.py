"""Analytic ray casting against a USD stage (pxr + numpy only).

Each visible UsdGeom.Gprim outside the excluded subtrees is represented by its untransformed
bounding box placed with its full local-to-world matrix (an oriented box). For UsdGeom.Cube this
is the exact surface; for meshes, cylinders and spheres it is a bounding-box APPROXIMATION.
Every hit records which kind of primitive it came from so consumers can tell exact from approximate.

Row-vector convention as in USD: p_world = p_local * M.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Sequence

import numpy as np

EPS = 1e-9


@dataclass
class Obb:
    path: str
    type_name: str
    exact: bool            # True if the OBB is the true surface (Cube)
    lo: np.ndarray         # (3,) local box min
    hi: np.ndarray         # (3,) local box max
    M: np.ndarray          # (4,4) local -> world (row-vector)
    Minv: np.ndarray       # (4,4) world -> local


def _np(m) -> np.ndarray:
    return np.array([[m[i][j] for j in range(4)] for i in range(4)], dtype=np.float64)


def world_matrix(prim) -> np.ndarray:
    from pxr import Usd, UsdGeom
    return _np(UsdGeom.XformCache(Usd.TimeCode.Default()).GetLocalToWorldTransform(prim))


def pose(prim):
    """(R 3x3 column-vector rotation with scale removed, t (3,)) of a prim in world."""
    M = world_matrix(prim)
    R = M[:3, :3].T.copy()
    for k in range(3):
        n = np.linalg.norm(R[:, k])
        if n > EPS:
            R[:, k] /= n
    return R, M[3, :3].copy()


def collect(stage, exclude_prefixes: Sequence[str] = ()) -> List[Obb]:
    from pxr import Usd, UsdGeom
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render],
                              useExtentsHint=False)
    xc = UsdGeom.XformCache(Usd.TimeCode.Default())
    out = []
    for prim in stage.Traverse():
        if not prim.IsA(UsdGeom.Gprim):
            continue
        p = str(prim.GetPath())
        if any(p == e or p.startswith(e + "/") for e in exclude_prefixes):
            continue
        if UsdGeom.Imageable(prim).ComputeVisibility() == UsdGeom.Tokens.invisible:
            continue
        rng = cache.ComputeUntransformedBound(prim).ComputeAlignedRange()
        if rng.IsEmpty():
            continue
        lo = np.array(rng.GetMin(), dtype=np.float64)
        hi = np.array(rng.GetMax(), dtype=np.float64)
        M = _np(xc.GetLocalToWorldTransform(prim))
        try:
            Minv = np.linalg.inv(M)
        except np.linalg.LinAlgError:
            continue
        out.append(Obb(p, str(prim.GetTypeName()), prim.IsA(UsdGeom.Cube), lo, hi, M, Minv))
    return out


@dataclass
class Hits:
    t: np.ndarray        # (N,) distance along the unit world ray; inf = no hit
    idx: np.ndarray      # (N,) index into the Obb list; -1 = no hit
    normal: np.ndarray   # (N,3) world unit normal facing the ray origin


def cast(origin: np.ndarray, dirs: np.ndarray, boxes: List[Obb], max_range: float = np.inf) -> Hits:
    """origin (3,), dirs (N,3) unit world directions."""
    n = len(dirs)
    best = np.full(n, np.inf)
    idx = np.full(n, -1, dtype=np.int64)
    normal = np.zeros((n, 3))
    o_h = np.append(np.asarray(origin, float), 1.0)
    for i, b in enumerate(boxes):
        o = (o_h @ b.Minv)[:3]
        d = dirs @ b.Minv[:3, :3]
        with np.errstate(divide="ignore", invalid="ignore"):
            inv = 1.0 / np.where(np.abs(d) < 1e-15, 1e-15, d)
            t1 = (b.lo - o) * inv
            t2 = (b.hi - o) * inv
        tmin = np.minimum(t1, t2)
        tmax = np.maximum(t1, t2)
        tnear = tmin.max(axis=1)
        tfar = tmax.min(axis=1)
        axis = tmin.argmax(axis=1)
        hit = (tnear <= tfar + 1e-12) & (tnear > 1e-6) & (tnear < best) & (tnear <= max_range)
        if not hit.any():
            continue
        rows = np.nonzero(hit)[0]
        nl = np.zeros((len(rows), 3))
        nl[np.arange(len(rows)), axis[rows]] = -np.sign(d[rows, axis[rows]])
        nw = nl @ b.Minv[:3, :3].T
        nw /= np.maximum(np.linalg.norm(nw, axis=1, keepdims=True), EPS)
        best[rows] = tnear[rows]
        idx[rows] = i
        normal[rows] = nw
    return Hits(best, idx, normal)
