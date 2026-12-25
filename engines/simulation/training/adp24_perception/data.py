"""tf.data input pipeline for AD-P24 synthetic samples (dataset schema v1.1)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np

from adp24.classes import NUM_CLASSES
from adp24.sample.writer import DEPTH_SCALE_M

TARGET_KEYS = ("semantic", "depth", "normals", "paintable", "coated", "valid", "standoff", "incidence")


def read_split(manifest_dir, split: str, data_root=None) -> List[str]:
    manifest_dir = Path(manifest_dir)
    root = Path(data_root) if data_root else manifest_dir.parent
    f = manifest_dir / "splits" / ("%s.jsonl" % split)
    out = []
    for line in f.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(str(root / json.loads(line)["path"]))
    return out


def _resize(img: np.ndarray, size: Tuple[int, int], nearest: bool) -> np.ndarray:
    from PIL import Image
    h, w = size
    if img.ndim == 2:
        mode = None
        im = Image.fromarray(img)
    else:
        im = Image.fromarray(img)
    return np.array(im.resize((w, h), Image.NEAREST if nearest else Image.BILINEAR))


def load_sample(sample_dir: str, size: Tuple[int, int]) -> Dict[str, np.ndarray]:
    from PIL import Image
    d = Path(sample_dir)
    meta = json.loads((d / "meta.json").read_text())
    rgb = np.array(Image.open(d / "rgb.png").convert("RGB"))
    sem = np.array(Image.open(d / "semantic.png"))
    dep16 = np.array(Image.open(d / "depth.png")).astype(np.uint16)
    nor = np.array(Image.open(d / "normals.png").convert("RGB"))
    msk = np.array(Image.open(d / "masks.png"))
    h, w = size
    rgb = _resize(rgb, size, nearest=False)
    sem = _resize(sem, size, nearest=True)
    dep = _resize(dep16.astype(np.int32).astype(np.float32), size, nearest=True) * DEPTH_SCALE_M
    nor = _resize(nor, size, nearest=True).astype(np.float32) / 127.5 - 1.0
    nn = np.linalg.norm(nor, axis=-1, keepdims=True)
    nor = np.where(nn > 0.5, nor / np.maximum(nn, 1e-6), 0.0)
    msk = _resize(msk, size, nearest=True)
    sr = meta["surface_relationship"]
    return {
        "rgb": rgb.astype(np.uint8),
        "semantic": np.clip(sem, 0, NUM_CLASSES - 1).astype(np.int32),
        "depth": dep.astype(np.float32),
        "normals": nor.astype(np.float32),
        "paintable": (msk & 1).astype(np.float32),
        "coated": ((msk >> 1) & 1).astype(np.float32),
        "valid": (dep > 0).astype(np.float32),
        "standoff": np.float32(sr["standoff_m"]),
        "incidence": np.float32(sr["incidence_deg"]),
    }


def make_dataset(paths: List[str], size: Tuple[int, int], batch: int, training: bool, seed: int = 0,
                 augment: Dict = None):
    import tensorflow as tf
    h, w = size

    def _load(p):
        s = load_sample(p.decode() if isinstance(p, bytes) else str(p), size)
        return (s["rgb"], s["semantic"], s["depth"], s["normals"], s["paintable"], s["coated"], s["valid"],
                s["standoff"], s["incidence"])

    types = (tf.uint8, tf.int32, tf.float32, tf.float32, tf.float32, tf.float32, tf.float32, tf.float32, tf.float32)

    def _tf_load(p):
        out = tf.numpy_function(_load, [p], types)
        shapes = [(h, w, 3), (h, w), (h, w), (h, w, 3), (h, w), (h, w), (h, w), (), ()]
        for t, s in zip(out, shapes):
            t.set_shape(s)
        x = out[0]
        y = dict(zip(TARGET_KEYS, out[1:]))
        return x, y

    def _augment(x, y):
        aug = augment or {}
        x = tf.cast(x, tf.float32) / 255.0
        if aug.get("hflip", 0) > 0:
            flip = tf.random.uniform(()) < aug["hflip"]

            def do_flip():
                yy = {k: (tf.reverse(v, axis=[1]) if len(v.shape) >= 2 else v) for k, v in y.items()}
                yy["normals"] = yy["normals"] * tf.constant([-1.0, 1.0, 1.0])   # optical x flips
                return tf.reverse(x, axis=[1]), yy
            x, y = tf.cond(flip, do_flip, lambda: (x, y))
        if aug.get("brightness", 0) > 0:
            x = tf.image.random_brightness(x, aug["brightness"])
        if aug.get("contrast", 0) > 0:
            x = tf.image.random_contrast(x, 1 - aug["contrast"], 1 + aug["contrast"])
        if aug.get("noise_std", 0) > 0:
            x = x + tf.random.normal(tf.shape(x), stddev=aug["noise_std"])
        return tf.clip_by_value(x * 255.0, 0, 255), y

    ds = tf.data.Dataset.from_tensor_slices(paths)
    if training:
        ds = ds.shuffle(len(paths), seed=seed, reshuffle_each_iteration=True)
    ds = ds.map(_tf_load, num_parallel_calls=tf.data.AUTOTUNE, deterministic=not training)
    if training:
        ds = ds.map(_augment, num_parallel_calls=tf.data.AUTOTUNE)
    else:
        ds = ds.map(lambda x, y: (tf.cast(x, tf.float32), y))
    return ds.batch(batch, drop_remainder=training).prefetch(tf.data.AUTOTUNE)


def class_weights(paths: List[str], size, safety_min: float = 2.0, max_files: int = 2000) -> np.ndarray:
    from PIL import Image
    from adp24.classes import SAFETY_CRITICAL
    counts = np.zeros(NUM_CLASSES, np.float64)
    for p in paths[:max_files]:
        sem = np.array(Image.open(Path(p) / "semantic.png"))
        counts += np.bincount(sem.ravel(), minlength=NUM_CLASSES)[:NUM_CLASSES]
    freq = counts / max(1.0, counts.sum())
    present = freq > 0
    med = np.median(freq[present]) if present.any() else 1.0
    w = np.where(present, med / np.maximum(freq, 1e-12), 1.0)
    w = np.clip(w, 0.1, 20.0)
    for c in SAFETY_CRITICAL:
        w[c] = max(w[c], safety_min)
    w[0] = min(w[0], 0.5)   # void
    return w.astype(np.float32)
