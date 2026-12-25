"""Write one synthetic sample (images + LiDAR + metadata) in dataset schema v1.1.

Encodings (documented in meta.encodings, consumed by QA and the training loader):
  rgb.png       uint8 RGB
  depth.png     uint16, metres = value * depth_scale_m (0.002 -> 2 mm steps, max 131 m); 0 = invalid
  semantic.png  uint8 class id (adp24.classes, label schema 1.0)
  instance.png  uint16 instance id
  normals.png   uint8 RGB, n = value/127.5 - 1 (camera optical frame); (128,128,128)-ish where invalid
  masks.png     uint8 bit0 = paintable, bit1 = coated
  lidar.npz     points (N,6) float32 [x,y,z,intensity,ring,class_id], instance (N,), range_image (32,512),
                class_image (32,512)
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict

import numpy as np

from ..config import sha256_file, write_json
from . import png

DEPTH_SCALE_M = 0.002
ENCODINGS = {
    "rgb": "png uint8 RGB",
    "depth": "png uint16; metres = value * depth_scale_m; 0 = invalid",
    "depth_scale_m": DEPTH_SCALE_M,
    "semantic": "png uint8 class id (label schema %s)",
    "instance": "png uint16 instance id; 0 = void",
    "normals": "png uint8 RGB; n = v/127.5 - 1; camera optical frame (x right, y down, z fwd)",
    "masks": "png uint8; bit0 paintable, bit1 coated",
    "lidar": "npz: points (N,6) float32 x,y,z,intensity,ring,class_id in lidar frame; instance; range_image; class_image",
}


def encode_depth(depth: np.ndarray) -> np.ndarray:
    q = np.round(depth / DEPTH_SCALE_M)
    return np.clip(q, 0, 65535).astype(np.uint16)


def decode_depth(d16: np.ndarray) -> np.ndarray:
    return d16.astype(np.float32) * DEPTH_SCALE_M


def encode_normals(n: np.ndarray) -> np.ndarray:
    return np.clip(np.round((n + 1.0) * 127.5), 0, 255).astype(np.uint8)


def decode_normals(n8: np.ndarray) -> np.ndarray:
    return n8.astype(np.float32) / 127.5 - 1.0


def write_sample(out_dir, rgb: np.ndarray, labels: Dict, lidar: Dict, meta: Dict) -> Dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = {}
    png.write(out / "rgb.png", rgb.astype(np.uint8))
    files["rgb"] = "rgb.png"
    png.write(out / "depth.png", encode_depth(labels["depth"]))
    files["depth"] = "depth.png"
    png.write(out / "semantic.png", labels["semantic"].astype(np.uint8))
    files["semantic"] = "semantic.png"
    png.write(out / "instance.png", labels["instance"].astype(np.uint16))
    files["instance"] = "instance.png"
    png.write(out / "normals.png", encode_normals(labels["normals"]))
    files["normals"] = "normals.png"
    masks = labels["paintable"].astype(np.uint8) | (labels["coated"].astype(np.uint8) << 1)
    png.write(out / "masks.png", masks)
    files["masks"] = "masks.png"
    np.savez_compressed(out / "lidar.npz", points=lidar["points"], instance=lidar["instance"],
                        range_image=lidar["range_image"], class_image=lidar["class_image"])
    files["lidar"] = "lidar.npz"
    if "isaac_depth" in labels and labels["isaac_depth"] is not None:
        png.write(out / "isaac_depth.png", encode_depth(labels["isaac_depth"]))
        files["isaac_depth"] = "isaac_depth.png"
    meta = dict(meta)
    meta["artifacts"] = {k: {"path": v, "sha256": sha256_file(out / v), "bytes": (out / v).stat().st_size}
                         for k, v in files.items()}
    meta["encodings"] = ENCODINGS
    write_json(out / "meta.json", meta)
    return meta
