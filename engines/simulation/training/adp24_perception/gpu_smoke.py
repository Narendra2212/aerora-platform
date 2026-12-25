"""TensorFlow GPU smoke test for the worker venv. Exit 0 only if a GPU matmul runs and is correct."""
import argparse
import json
import sys
import time


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--allow-cpu", action="store_true")
    a = ap.parse_args(argv)
    res = {"status": "ERROR"}
    try:
        import numpy as np
        import tensorflow as tf
        gpus = tf.config.list_physical_devices("GPU")
        res.update(tensorflow=tf.__version__, gpus=[g.name for g in gpus],
                   build=dict(tf.sysconfig.get_build_info()))
        try:
            res["gpu_details"] = [tf.config.experimental.get_device_details(g) for g in gpus]
        except Exception as e:  # pragma: no cover
            res["gpu_details_error"] = repr(e)
        dev = "/GPU:0" if gpus else "/CPU:0"
        a_ = np.random.default_rng(0).standard_normal((2048, 2048)).astype(np.float32)
        with tf.device(dev):
            t = time.time()
            r = tf.matmul(a_, a_).numpy()
            res["matmul_seconds"] = round(time.time() - t, 4)
        res["matmul_max_abs_err"] = float(np.abs(r - a_ @ a_).max())
        ok = res["matmul_max_abs_err"] < 1e-1
        res["device"] = dev
        res["status"] = ("GPU_OK" if gpus else "CPU_ONLY") if ok else "MATMUL_WRONG"
    except Exception as e:
        res["error"] = repr(e)
    with open(a.out, "w") as f:
        json.dump(res, f, indent=2, default=str)
    print(json.dumps(res, indent=2, default=str))
    print("GPU_SMOKE_STATUS=%s" % res["status"])
    return 0 if res["status"] == "GPU_OK" or (a.allow_cpu and res["status"] == "CPU_ONLY") else 1


if __name__ == "__main__":
    sys.exit(main())
