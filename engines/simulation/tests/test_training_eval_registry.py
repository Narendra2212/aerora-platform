import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[1]
tf = pytest.importorskip("tensorflow")


def test_model_outputs_and_no_actuator_heads():
    from adp24.config import load_config
    from training.adp24_perception.model import build_model
    cfg = load_config(REPO / "configs/training/smoke.yaml")
    tf.keras.utils.set_random_seed(0)
    m = build_model(cfg)
    out = m(np.zeros((2, 96, 160, 3), np.float32), training=False)
    assert set(out) == {"semantic", "depth", "normals", "paintable", "coated", "standoff", "incidence"}
    assert out["semantic"].shape == (2, 96, 160, 12) and out["depth"].shape == (2, 96, 160)
    assert np.allclose(np.linalg.norm(out["normals"].numpy(), axis=-1), 1, atol=1e-3)
    from training.adp24_perception.model import UnitNormal
    z = UnitNormal()(tf.zeros((1, 2, 2, 3))).numpy()            # degenerate input -> valid unit normal
    assert np.allclose(z[..., 2], -1.0) and np.allclose(np.linalg.norm(z, axis=-1), 1.0)
    assert (out["depth"].numpy() > 0).all()


@pytest.mark.slow
def test_train_evaluate_export_register(small_run, tmp_path):
    root, rid = small_run
    ds = root / rid / "dataset"
    py = sys.executable
    r = subprocess.run([py, "-m", "training.adp24_perception.train", "--config", "configs/training/smoke.yaml",
                        "--dataset", str(ds), "--data-root", str(root), "--out", str(tmp_path / "m"),
                        "--run-id", "adp24_train_20260101_000001", "--epochs", "1"], cwd=str(REPO),
                       capture_output=True, text=True, timeout=1800)
    assert "TRAIN_STATUS=PASS" in r.stdout, r.stdout[-2000:] + r.stderr[-3000:]
    meta = json.loads((tmp_path / "m/model_meta.json").read_text())
    assert meta["lifecycle_stage"] == "development" and meta["flight_use_approved"] is False
    assert meta["ai_direct_motor_control"] is False and meta["dataset_id"].startswith("adp24_ds_")
    split = "test" if (ds / "splits/test.jsonl").read_text().strip() else "val"
    r = subprocess.run([py, "-m", "evaluation.evaluate", "--model", str(tmp_path / "m"), "--dataset", str(ds),
                        "--data-root", str(root), "--split", split, "--out", str(tmp_path / "e"),
                        "--run-id", "adp24_evaluate_20260101_000001"], cwd=str(REPO), capture_output=True, text=True,
                       timeout=1800)
    assert "EVAL_STATUS=PASS" in r.stdout, r.stdout[-2000:] + r.stderr[-3000:]
    rep = json.loads((tmp_path / "e/evaluation_report.json").read_text())
    assert rep["approved"] is False and "promotion_gates" in rep
    assert (tmp_path / "e/targeted_env_override.yaml").is_file()
    # the targeted override must be a valid environment override for the generator
    from adp24.config import load_config
    from adp24.sample.generate import load_cfgs
    from adp24.scene.randomize import sample_scene
    c = load_cfgs(env_override=load_config(tmp_path / "e/targeted_env_override.yaml"))
    sample_scene(c["environment"], 1)
    r = subprocess.run([py, "-m", "deployment.export_tflite", "--model", str(tmp_path / "m"), "--dataset", str(ds),
                        "--data-root", str(root), "--out", str(tmp_path / "x"), "--calib-samples", "4",
                        "--bench-runs", "2"], cwd=str(REPO), capture_output=True, text=True, timeout=1800)
    assert "EXPORT_STATUS=PASS" in r.stdout, r.stdout[-2000:] + r.stderr[-3000:]
    ex = json.loads((tmp_path / "x/export_report.json").read_text())
    assert ex["variants"]["fp32"]["parity"]["semantic"]["argmax_agreement"] > 0.999
    assert ex["jetson"]["latency"] == "TO BE MEASURED"
    reg = tmp_path / "reg.json"
    rr = [py, "registry/model_registry.py"]
    assert subprocess.run(rr + ["register", "--model-meta", str(tmp_path / "m/model_meta.json"), "--evaluation",
                                str(tmp_path / "e/evaluation_report.json"), "--export", str(tmp_path / "x/export_report.json"),
                                "--registry", str(reg)], cwd=str(REPO), capture_output=True).returncode == 0
    mid = meta["model_id"]
    bad = subprocess.run(rr + ["promote", "--model-id", mid, "--to", "flight", "--approved-by", "X Y", "--note", "n",
                               "--registry", str(reg)], cwd=str(REPO), capture_output=True, text=True)
    assert bad.returncode != 0 and "REFUSED" in (bad.stdout + bad.stderr)
    noname = subprocess.run(rr + ["promote", "--model-id", mid, "--to", "evaluated", "--approved-by", "", "--note", "n",
                                  "--registry", str(reg)], cwd=str(REPO), capture_output=True, text=True)
    assert noname.returncode != 0
    if not rep["eligible_for_candidate_review"]:
        c = subprocess.run(rr + ["promote", "--model-id", mid, "--to", "candidate", "--approved-by", "Test Person",
                                 "--note", "n", "--registry", str(reg)], cwd=str(REPO), capture_output=True, text=True)
        assert c.returncode != 0 and "gates not passed" in (c.stdout + c.stderr)
