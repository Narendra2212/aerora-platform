"""Export an AD-P24 perception model to TFLite (fp32 / fp16 / int8) and benchmark on this host's CPU.

    python -m deployment.export_tflite --model <model dir> --dataset <manifest dir> [--data-root R] --out <dir>

Writes <out>/{model_fp32,model_fp16,model_int8}.tflite + export_report.json with size, CPU latency
and output parity versus the Keras model. CPU latency on the worker is NOT Jetson latency:
Jetson-class (TensorRT / TFLite GPU delegate) latency and memory remain TO BE MEASURED on target.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from adp24.config import git_commit, utc_iso, write_json  # noqa: E402


def _bench(path: Path, sample: np.ndarray, runs: int):
    import tensorflow as tf
    it = tf.lite.Interpreter(model_path=str(path), num_threads=4)
    it.allocate_tensors()
    inp = it.get_input_details()[0]
    x = sample.astype(inp["dtype"]) if inp["dtype"] == np.float32 else \
        np.clip(np.round(sample / inp["quantization"][0] + inp["quantization"][1]), -128, 255).astype(inp["dtype"])
    it.set_tensor(inp["index"], x)
    it.invoke()
    t = []
    for _ in range(runs):
        s = time.perf_counter()
        it.set_tensor(inp["index"], x)
        it.invoke()
        t.append(time.perf_counter() - s)
    outs = {}
    for d in it.get_output_details():
        v = it.get_tensor(d["index"]).astype(np.float32)
        if d["quantization"][0]:
            v = (v - d["quantization"][1]) * d["quantization"][0]
        outs[d["name"]] = v
    return {"latency_ms_mean": 1000 * float(np.mean(t)), "latency_ms_p90": 1000 * float(np.percentile(t, 90))}, outs


def _match(keras_out: dict, tfl: dict):
    """Map TFLite outputs to Keras outputs by shape + value similarity (names differ after conversion)."""
    res = {}
    used = set()
    for k, v in keras_out.items():
        best, err = None, None
        for n, t in tfl.items():
            if n in used or t.shape != v.shape:
                continue
            e = float(np.mean(np.abs(t - v)))
            if err is None or e < err:
                best, err = n, e
        if best is not None:
            used.add(best)
            res[k] = {"tflite_tensor": best, "mean_abs_diff": err}
            if k == "semantic":
                res[k]["argmax_agreement"] = float((tfl[best].argmax(-1) == v.argmax(-1)).mean())
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True)
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--data-root", default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--calib-samples", type=int, default=64)
    ap.add_argument("--bench-runs", type=int, default=20)
    ap.add_argument("--skip-int8", action="store_true")
    a = ap.parse_args(argv)
    import tensorflow as tf
    from training.adp24_perception.data import load_sample, read_split
    from training.adp24_perception.model import CUSTOM_OBJECTS

    mdir, out = Path(a.model), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    meta = json.loads((mdir / "model_meta.json").read_text())
    cfg = meta["training_config"]
    size = (cfg["input"]["height"], cfg["input"]["width"])
    model = tf.keras.models.load_model(mdir / "model.keras", custom_objects=CUSTOM_OBJECTS)
    calib = read_split(a.dataset, "train", a.data_root)[:a.calib_samples]
    test = (read_split(a.dataset, "test", a.data_root) or calib)[:1]
    sample = load_sample(test[0], size)["rgb"][None].astype(np.float32)
    keras_out = {k: v.numpy() for k, v in model(sample, training=False).items()}

    def rep():
        for p in calib:
            yield [load_sample(p, size)["rgb"][None].astype(np.float32)]

    variants = {"fp32": {}, "fp16": {"opt": True, "types": [tf.float16]}}
    if not a.skip_int8 and calib:
        variants["int8"] = {"opt": True, "rep": True}
    report = {"model_id": meta["model_id"], "created_utc": utc_iso(), "git_commit": git_commit(),
              "tensorflow": tf.__version__, "host_cpu_benchmark_only": True, "variants": {}}
    for name, v in variants.items():
        conv = tf.lite.TFLiteConverter.from_keras_model(model)
        if v.get("opt"):
            conv.optimizations = [tf.lite.Optimize.DEFAULT]
        if v.get("types"):
            conv.target_spec.supported_types = v["types"]
        if v.get("rep"):
            conv.representative_dataset = rep
        try:
            blob = conv.convert()
        except Exception as e:
            report["variants"][name] = {"status": "FAIL_CONVERT", "error": repr(e)[:500]}
            continue
        path = out / ("model_%s.tflite" % name)
        path.write_bytes(blob)
        lat, outs = _bench(path, sample, a.bench_runs)
        report["variants"][name] = dict(status="OK", file=path.name, bytes=len(blob), **lat,
                                        parity=_match(keras_out, outs))
    report["jetson"] = {"latency": "TO BE MEASURED", "memory": "TO BE MEASURED",
                        "note": "Benchmark on the target Jetson (TensorRT / TFLite GPU delegate) before any candidate promotion."}
    write_json(out / "export_report.json", report)
    ok = all(r.get("status") == "OK" for r in report["variants"].values())
    print("EXPORT_STATUS=%s %s" % ("PASS" if ok else "PARTIAL",
                                    {k: (r.get("bytes"), round(r.get("latency_ms_mean", 0), 2)) for k, r in report["variants"].items()}))
    return 0 if report["variants"].get("fp32", {}).get("status") == "OK" else 1


if __name__ == "__main__":
    sys.exit(main())
