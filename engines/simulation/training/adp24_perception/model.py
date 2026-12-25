"""AD-P24 multi-task perception network (Keras functional, TFLite/TensorRT-friendly ops only).

Encoder: MobileNetV2-style inverted residual blocks (Conv2D, DepthwiseConv2D, BatchNorm, ReLU6).
Decoder: FPN-lite top-down path (bilinear upsample + concat + separable conv) to 1/4 resolution.
Heads (dense, full resolution via bilinear upsampling):
  semantic   logits (C)        surface / obstacle / person segmentation
  depth      metres (>0)        exp(clip(log-depth))
  normals    unit vector (3)    camera optical frame
  paintable  logit (1)          paintable surface mask
  coated     logit (1)          already-coated region (coverage)
Global heads (pooled 1/32 features): standoff_m (softplus), incidence_deg (sigmoid * 90).

The network produces perception only. It has no actuator outputs and is never connected to motor
control (project rule: AI must not directly control motors).
"""
from __future__ import annotations

from typing import Dict

import tensorflow as tf
from tensorflow.keras import layers

from adp24.classes import NUM_CLASSES


@tf.keras.utils.register_keras_serializable(package="adp24")
class DepthFromLog(layers.Layer):
    """metres = exp(clip(x, ln 0.1, ln 110)) on channel 0."""
    def call(self, t):
        return tf.exp(tf.clip_by_value(t[..., 0], -2.3, 4.7))


@tf.keras.utils.register_keras_serializable(package="adp24")
class UnitNormal(layers.Layer):
    """Unit normal; a (near-)zero raw vector falls back to (0,0,-1) = facing the camera.
    (l2_normalize returns ~0 for ~0 input, which is not a valid normal - found by test 2026-10-09.)"""
    def call(self, t):
        n = tf.sqrt(tf.reduce_sum(tf.square(t), axis=-1, keepdims=True))
        fallback = tf.zeros_like(t) + tf.constant([0.0, 0.0, -1.0], dtype=t.dtype)
        return tf.where(n > 1e-4, t / tf.maximum(n, 1e-4), fallback)


@tf.keras.utils.register_keras_serializable(package="adp24")
class Channel0(layers.Layer):
    def call(self, t):
        return t[..., 0]


@tf.keras.utils.register_keras_serializable(package="adp24")
class Scale(layers.Layer):
    def __init__(self, factor=1.0, **kw):
        super().__init__(**kw)
        self.factor = float(factor)

    def call(self, t):
        return t[:, 0] * self.factor

    def get_config(self):
        return dict(super().get_config(), factor=self.factor)


CUSTOM_OBJECTS = {"DepthFromLog": DepthFromLog, "UnitNormal": UnitNormal, "Channel0": Channel0, "Scale": Scale}


BN_MOMENTUM = 0.9   # 0.99 (Keras default) left running stats unconverged at small batch / few steps:
                    # measured train-vs-inference mIoU gap 0.19 vs 0.04 on the training split itself.


def _bn(name):
    return layers.BatchNormalization(momentum=BN_MOMENTUM, name=name)


def _cbr(x, f, k=3, s=1, name=None):
    x = layers.Conv2D(f, k, strides=s, padding="same", use_bias=False, name=name and name + "_conv")(x)
    x = _bn(name and name + "_bn")(x)
    return layers.ReLU(6.0, name=name and name + "_relu")(x)


def _inverted_residual(x, f, stride, expansion, name):
    cin = x.shape[-1]
    h = _cbr(x, cin * expansion, 1, name=name + "_exp")
    h = layers.DepthwiseConv2D(3, strides=stride, padding="same", use_bias=False, name=name + "_dw")(h)
    h = _bn(name + "_dw_bn")(h)
    h = layers.ReLU(6.0, name=name + "_dw_relu")(h)
    h = layers.Conv2D(f, 1, padding="same", use_bias=False, name=name + "_proj")(h)
    h = _bn(name + "_proj_bn")(h)
    if stride == 1 and cin == f:
        h = layers.Add(name=name + "_add")([x, h])
    return h


def _sep(x, f, name):
    x = layers.SeparableConv2D(f, 3, padding="same", use_bias=False, name=name + "_sep")(x)
    x = _bn(name + "_bn")(x)
    return layers.ReLU(6.0, name=name + "_relu")(x)


def build_model(cfg: Dict) -> tf.keras.Model:
    global BN_MOMENTUM
    BN_MOMENTUM = float(cfg["model"].get("bn_momentum", BN_MOMENTUM))
    H, W = cfg["input"]["height"], cfg["input"]["width"]
    mc = cfg["model"]
    wm = float(mc.get("width_multiplier", 1.0))
    inp = layers.Input((H, W, 3), name="rgb")                       # float 0..255
    x = layers.Rescaling(1.0 / 127.5, offset=-1.0, name="normalize")(inp)
    x = _cbr(x, int(32 * wm), 3, 2, name="stem")                       # 1/2
    skips = []
    for si, (f, n, s) in enumerate(mc["stages"]):
        f = max(8, int(f * wm))
        for bi in range(int(n)):
            x = _inverted_residual(x, f, s if bi == 0 else 1, int(mc["expansion"]), "s%d_b%d" % (si, bi))
        skips.append(x)
    # skips: strides 2,4,8,16,32 (stage 0 keeps 1/2)
    df = int(mc["decoder_filters"])
    top = _cbr(skips[-1], df, 1, name="lat4")
    g = layers.GlobalAveragePooling2D(name="gap")(skips[-1])
    for i in (3, 2, 1):
        lat = _cbr(skips[i], df, 1, name="lat%d" % i)
        top = layers.UpSampling2D(2, interpolation="bilinear", name="up%d" % i)(top)
        top = layers.Concatenate(name="cat%d" % i)([top, lat])
        top = _sep(top, df, "dec%d" % i)
    if mc.get("dropout", 0):
        top = layers.Dropout(float(mc["dropout"]), name="drop")(top)

    def head(ch, name):
        h = _sep(top, df // 2, name + "_h")
        h = layers.Conv2D(ch, 1, padding="same", name=name + "_logits")(h)
        return layers.UpSampling2D(4, interpolation="bilinear", name=name)(h)

    sem = head(NUM_CLASSES, "semantic")
    dep_raw = head(1, "depth_raw")
    depth = DepthFromLog(name="depth")(dep_raw)
    nor_raw = head(3, "normals_raw")
    normals = UnitNormal(name="normals")(nor_raw)
    paint = Channel0(name="paintable")(head(1, "paintable_raw"))
    coated = Channel0(name="coated")(head(1, "coated_raw"))
    gd = layers.Dense(64, activation="relu", name="global_fc")(g)
    standoff = layers.Dense(1, activation="softplus", name="standoff_fc")(gd)
    standoff = layers.Reshape((), name="standoff")(standoff)
    inc = layers.Dense(1, activation="sigmoid", name="incidence_fc")(gd)
    inc = Scale(90.0, name="incidence")(inc)
    return tf.keras.Model(inp, {"semantic": sem, "depth": depth, "normals": normals, "paintable": paint,
                                "coated": coated, "standoff": standoff, "incidence": inc},
                          name=cfg.get("model_name", "adp24_perception_mt"))
