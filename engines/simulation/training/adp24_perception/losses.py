"""Masked multi-task losses for the AD-P24 perception model."""
from __future__ import annotations

from typing import Dict

import tensorflow as tf


def _masked_mean(x, m):
    return tf.reduce_sum(x * m) / tf.maximum(tf.reduce_sum(m), 1.0)


def multitask_loss(y: Dict, p: Dict, weights: Dict, class_w: tf.Tensor):
    valid = y["valid"]
    # semantic: weighted CE over all pixels (void included, down-weighted)
    ce = tf.keras.losses.sparse_categorical_crossentropy(y["semantic"], p["semantic"], from_logits=True)
    pw = tf.gather(class_w, y["semantic"])
    l_sem = tf.reduce_sum(ce * pw) / tf.maximum(tf.reduce_sum(pw), 1.0)
    # depth: L1 on log depth over valid pixels
    l_dep = _masked_mean(tf.abs(tf.math.log(tf.maximum(p["depth"], 1e-3)) - tf.math.log(tf.maximum(y["depth"], 1e-3))), valid)
    # normals: 1 - cos over valid pixels
    cos = tf.reduce_sum(p["normals"] * y["normals"], axis=-1)
    l_nor = _masked_mean(1.0 - cos, valid)
    # masks: BCE over valid pixels
    l_pai = _masked_mean(tf.nn.sigmoid_cross_entropy_with_logits(labels=y["paintable"], logits=p["paintable"]), valid)
    l_coa = _masked_mean(tf.nn.sigmoid_cross_entropy_with_logits(labels=y["coated"], logits=p["coated"]), valid)
    # global regressions (Huber)
    l_std = tf.reduce_mean(tf.keras.losses.huber(y["standoff"][:, None], p["standoff"][:, None], delta=0.5))
    l_inc = tf.reduce_mean(tf.keras.losses.huber(y["incidence"][:, None] / 90.0, p["incidence"][:, None] / 90.0, delta=0.1))
    parts = {"semantic": l_sem, "depth": l_dep, "normals": l_nor, "paintable": l_pai, "coated": l_coa,
             "standoff": l_std, "incidence": l_inc}
    total = tf.add_n([weights.get(k, 0.0) * v for k, v in parts.items()])
    return total, parts
