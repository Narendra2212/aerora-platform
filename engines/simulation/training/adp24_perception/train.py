"""Train the AD-P24 multi-task perception model.

    python -m training.adp24_perception.train --config configs/training/perception_multitask.yaml \
        --dataset <manifest dir> [--data-root <root>] --out <model dir> --run-id <id> [--epochs N] [--max-steps N]

Outputs (<out>):
  model.keras                 best checkpoint by validation loss (Keras v3 format)
  saved_model/                inference SavedModel (input float32 0..255 RGB, NHWC)
  checkpoints/                tf.train checkpoints (resume)
  training_log.jsonl          per-epoch losses + validation metrics
  model_meta.json             model ID/version, git commit, dataset, config, framework, seed, hardware, metrics
  model_card.md               human-readable card incl. limitations and promotion status
Status of every model produced here: DEVELOPMENT. Not a flight model.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import platform
import sys
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from adp24.config import config_hash, git_commit, load_config, utc_iso, write_json  # noqa: E402
from adp24.metrics import MetricAccumulator  # noqa: E402


def _hardware(tf) -> dict:
    gpus = tf.config.list_physical_devices("GPU")
    info = {"platform": platform.platform(), "python": platform.python_version(), "gpus": [g.name for g in gpus]}
    try:
        info["gpu_details"] = [tf.config.experimental.get_device_details(g) for g in gpus]
    except Exception:
        pass
    return info


def evaluate_model(model, ds, depth_cap, max_batches=None):
    acc = MetricAccumulator(depth_cap)
    per = []
    for i, (x, y) in enumerate(ds):
        if max_batches and i >= max_batches:
            break
        p = model(x, training=False)
        yn = {k: v.numpy() for k, v in y.items()}
        pn = {k: v.numpy() for k, v in p.items()}
        per += acc.update(yn, pn)
    return acc.result(), per


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True)
    ap.add_argument("--dataset", required=True, help="dataset manifest dir (dataset_manifest.json, splits/)")
    ap.add_argument("--data-root", default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--epochs", type=int, default=None)
    ap.add_argument("--max-steps", type=int, default=None)
    ap.add_argument("--batch-size", type=int, default=None)
    a = ap.parse_args(argv)

    import tensorflow as tf
    from training.adp24_perception.data import class_weights, make_dataset, read_split
    from training.adp24_perception.losses import multitask_loss
    from training.adp24_perception.model import build_model

    cfg = load_config(a.config)
    tc = cfg["train"]
    if a.epochs:
        tc["epochs"] = a.epochs
    if a.max_steps:
        tc["max_steps"] = a.max_steps
    if a.batch_size:
        tc["batch_size"] = a.batch_size
    tf.keras.utils.set_random_seed(int(tc["seed"]))
    if tc.get("deterministic_ops"):
        tf.config.experimental.enable_op_determinism()
    if tc.get("mixed_precision"):
        tf.keras.mixed_precision.set_global_policy("mixed_float16")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((Path(a.dataset) / "dataset_manifest.json").read_text())
    size = (cfg["input"]["height"], cfg["input"]["width"])
    train_p = read_split(a.dataset, "train", a.data_root)
    val_p = read_split(a.dataset, "val", a.data_root) or read_split(a.dataset, "test", a.data_root)
    if not train_p:
        print("TRAIN_STATUS=FAIL_EMPTY_TRAIN_SPLIT")
        return 2
    bs = int(tc["batch_size"])
    if len(train_p) < bs:
        bs = len(train_p)
    cw = class_weights(train_p, size, float(tc.get("safety_class_min_weight", 2.0)))
    tr = make_dataset(train_p, size, bs, True, int(tc["seed"]), tc.get("augment"))
    va = make_dataset(val_p, size, bs, False) if val_p else None
    model = build_model(cfg)
    steps_per_epoch = max(1, len(train_p) // bs)
    total = steps_per_epoch * int(tc["epochs"])
    if tc.get("max_steps"):
        total = min(total, int(tc["max_steps"]))
    sched = tf.keras.optimizers.schedules.CosineDecay(float(tc["learning_rate"]) * 0.01, max(1, total),
                                                      warmup_target=float(tc["learning_rate"]),
                                                      warmup_steps=min(int(tc.get("warmup_steps", 0)), total // 2))
    opt = tf.keras.optimizers.AdamW(sched, weight_decay=float(tc.get("weight_decay", 0.0)))
    weights = cfg["loss_weights"]
    cw_t = tf.constant(cw)
    ckpt = tf.train.Checkpoint(model=model, optimizer=opt)
    mgr = tf.train.CheckpointManager(ckpt, str(out / "checkpoints"), max_to_keep=3)
    if mgr.latest_checkpoint:
        ckpt.restore(mgr.latest_checkpoint)
        print("RESUMED_FROM=%s" % mgr.latest_checkpoint)

    @tf.function
    def train_step(x, y):
        with tf.GradientTape() as tape:
            p = model(x, training=True)
            p = {k: tf.cast(v, tf.float32) for k, v in p.items()}
            loss, parts = multitask_loss(y, p, weights, cw_t)
        g = tape.gradient(loss, model.trainable_variables)
        g, _ = tf.clip_by_global_norm(g, 5.0)
        opt.apply_gradients(zip(g, model.trainable_variables))
        return loss, parts

    @tf.function
    def val_step(x, y):
        p = model(x, training=False)
        p = {k: tf.cast(v, tf.float32) for k, v in p.items()}
        return multitask_loss(y, p, weights, cw_t)

    best = math.inf
    step = int(opt.iterations.numpy())
    log_f = open(out / "training_log.jsonl", "a", encoding="utf-8")
    t0 = time.time()
    epoch = 0
    best_metrics = {}
    while step < total:
        epoch += 1
        tl, n = 0.0, 0
        for x, y in tr:
            loss, parts = train_step(x, y)
            tl += float(loss)
            n += 1
            step += 1
            if not np.isfinite(float(loss)):
                print("TRAIN_STATUS=FAIL_NAN_LOSS step=%d" % step)
                return 3
            if step >= total:
                break
        rec = {"epoch": epoch, "step": step, "train_loss": tl / max(1, n), "elapsed_s": round(time.time() - t0, 1)}
        if va is not None:
            vl, vn = 0.0, 0
            for x, y in va:
                l, _ = val_step(x, y)
                vl += float(l)
                vn += 1
            rec["val_loss"] = vl / max(1, vn)
            metrics, _ = evaluate_model(model, va, cfg["eval"]["depth_cap_m"])
            rec["val_metrics"] = {k: v for k, v in metrics.items() if not isinstance(v, dict)}
            score = rec["val_loss"]
        else:
            score = rec["train_loss"]
        mgr.save()
        if score < best:
            best = score
            best_metrics = rec.get("val_metrics", {})
            model.save(out / "model.keras")
            rec["best"] = True
        log_f.write(json.dumps(rec) + "\n")
        log_f.flush()
        print("EPOCH %d step=%d train=%.4f val=%s" % (epoch, step, rec["train_loss"], rec.get("val_loss")), flush=True)
    log_f.close()
    from training.adp24_perception.model import CUSTOM_OBJECTS
    best_model = tf.keras.models.load_model(out / "model.keras", custom_objects=CUSTOM_OBJECTS)
    best_model.export(str(out / "saved_model"))
    meta = {
        "model_id": "%s_%s" % (cfg.get("model_name", "adp24_perception_mt"), a.run_id),
        "model_name": cfg.get("model_name"), "model_version": cfg.get("model_version"),
        "run_id": a.run_id, "created_utc": utc_iso(), "git_commit": git_commit(),
        "dataset_id": manifest["dataset_id"], "dataset_runs": manifest.get("runs"),
        "dataset_counts": manifest.get("counts"), "training_config": cfg, "training_config_sha256": config_hash(cfg),
        "framework": {"tensorflow": tf.__version__, "numpy": np.__version__}, "seed": int(tc["seed"]),
        "hardware": _hardware(tf), "steps": step, "epochs_run": epoch, "train_seconds": round(time.time() - t0, 1),
        "class_weights": cw.tolist(), "best_val_metrics": best_metrics, "parameters": int(model.count_params()),
        "input": {"shape": [1, size[0], size[1], 3], "dtype": "float32", "range": "0..255 RGB"},
        "inference_latency": "TO BE MEASURED (deployment/export_tflite.py; Jetson benchmark pending)",
        "memory": "TO BE MEASURED", "deployment_target": "jetson-class (not yet benchmarked)",
        "known_failure_cases": "see evaluation/failure_cases.json after evaluation",
        "lifecycle_stage": "development", "flight_use_approved": False, "ai_direct_motor_control": False,
    }
    write_json(out / "model_meta.json", meta)
    _card(out / "model_card.md", meta)
    print("TRAIN_STATUS=PASS MODEL_ID=%s BEST_SCORE=%.4f" % (meta["model_id"], best))
    return 0


def _card(path: Path, m: dict):
    bm = m.get("best_val_metrics") or {}
    lines = ["# Model card: %s" % m["model_id"], "",
             "**Lifecycle stage: DEVELOPMENT.** Not evaluated on real-world data. Not approved for flight. "
             "Outputs are perception estimates only; the model has no actuator outputs.", "",
             "| Field | Value |", "|---|---|",
             "| Version | %s |" % m["model_version"], "| Git commit | %s |" % m["git_commit"],
             "| Dataset | %s (%s) |" % (m["dataset_id"], m["dataset_counts"]),
             "| Framework | TensorFlow %s |" % m["framework"]["tensorflow"], "| Seed | %s |" % m["seed"],
             "| Parameters | %d |" % m["parameters"], "| Input | %s |" % m["input"],
             "| Hardware | %s |" % (m["hardware"].get("gpus") or "CPU"),
             "| Latency / memory | TO BE MEASURED |", "",
             "## Validation metrics (synthetic val split)", ""]
    lines += ["- %s: %s" % (k, ("%.4f" % v) if isinstance(v, float) else v) for k, v in sorted(bm.items())] or ["- none"]
    lines += ["", "## Limitations", "- Trained on synthetic data only; sim-to-real gap unmeasured.",
              "- Person class learned from geometric proxies: NOT a safety function.",
              "- Promotion to 'candidate' requires evaluation gates AND recorded human approval (registry)."]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
