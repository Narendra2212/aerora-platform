"""Contact-sheet previews of samples (RGB | semantic | depth | normals | masks | LiDAR BEV)."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from ..classes import PALETTE
from ..sample import png
from ..sample.writer import decode_depth


def _resize_nn(img, w):
    h0, w0 = img.shape[:2]
    h = int(round(h0 * w / w0))
    ys = (np.arange(h) * h0 / h).astype(int)
    xs = (np.arange(w) * w0 / w).astype(int)
    return img[ys][:, xs]


def _bev(points, size=240, extent=12.0):
    img = np.zeros((size, size, 3), np.uint8)
    if len(points):
        x, y, c = points[:, 0], points[:, 1], points[:, 5].astype(int)
        u = ((-y + extent) / (2 * extent) * size).astype(int)
        v = ((-x + extent) / (2 * extent) * size).astype(int)
        ok = (u >= 0) & (u < size) & (v >= 0) & (v < size)
        pal = np.array(PALETTE, np.uint8)
        img[v[ok], u[ok]] = pal[np.clip(c[ok], 0, len(pal) - 1)]
    img[size // 2 - 1:size // 2 + 2, size // 2 - 1:size // 2 + 2] = 255
    return img


def sample_preview(sample_dir, width: int = 320) -> np.ndarray:
    d = Path(sample_dir)
    rgb = png.read(d / "rgb.png")[..., :3]
    sem = png.read(d / "semantic.png")
    dep = decode_depth(png.read(d / "depth.png"))
    nor = png.read(d / "normals.png")
    msk = png.read(d / "masks.png")
    pal = np.array(PALETTE, np.uint8)
    sem_c = pal[np.clip(sem, 0, len(pal) - 1)]
    valid = dep > 0
    dn = np.zeros_like(dep)
    if valid.any():
        lo, hi = np.percentile(dep[valid], [2, 98])
        dn = np.clip((dep - lo) / max(1e-6, hi - lo), 0, 1)
    dep_c = np.stack([(1 - dn) * 255 * valid] * 3, -1).astype(np.uint8)
    msk_c = np.stack([(msk & 1) * 200, (msk >> 1 & 1) * 255, np.zeros_like(msk)], -1).astype(np.uint8)
    tiles = [_resize_nn(x, width) for x in (rgb, sem_c, dep_c, nor, msk_c)]
    pts = np.load(d / "lidar.npz")["points"]
    bev = _resize_nn(_bev(pts), tiles[0].shape[0])
    row = np.concatenate(tiles + [bev], axis=1)
    return row


def write_preview(sample_dirs, out_path, width: int = 320) -> str:
    rows = [sample_preview(s, width) for s in sample_dirs]
    w = max(r.shape[1] for r in rows)
    rows = [np.pad(r, ((0, 4), (0, w - r.shape[1]), (0, 0))) for r in rows]
    png.write(out_path, np.concatenate(rows, 0))
    return str(out_path)
