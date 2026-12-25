import json
import shutil
from pathlib import Path

import numpy as np
import pytest

from adp24.config import load_config
from adp24.dataset.build import build_dataset, scene_split, split_key
from adp24.qa.qa import run_qa
from adp24.sample import png
from adp24.sample.writer import decode_depth, decode_normals, encode_depth, encode_normals

REPO = Path(__file__).resolve().parents[1]
QA = load_config(REPO / "configs/phase2/qa.yaml")


def test_png_codec_roundtrip():
    rng = np.random.default_rng(0)
    for a in (rng.integers(0, 255, (17, 23, 3), dtype=np.uint8), rng.integers(0, 255, (9, 11), dtype=np.uint8),
              rng.integers(0, 65535, (8, 5), dtype=np.uint16)):
        assert np.array_equal(png.decode(png.encode(a)), a)
    from PIL import Image
    import io
    a = rng.integers(0, 65535, (8, 5), dtype=np.uint16)
    assert np.array_equal(np.array(Image.open(io.BytesIO(png.encode(a)))).astype(np.uint16), a)


def test_depth_and_normal_encoding():
    d = np.array([[0.0, 0.1, 1.2345, 100.0]], np.float32)
    assert np.abs(decode_depth(encode_depth(d)) - d).max() <= 0.001 + 1e-6
    n = np.array([[[0, 0, -1], [0.6, 0, -0.8]]], np.float32)
    assert np.abs(decode_normals(encode_normals(n)) - n).max() < 0.01


def test_generated_samples_match_schema(small_run):
    jsonschema = pytest.importorskip("jsonschema")
    root, rid = small_run
    schema = json.loads((REPO / "simulation/common/schemas/dataset_sample.schema.json").read_text())
    old = json.loads((REPO / "simulation/common/schemas/dataset_manifest.schema.json").read_text())
    metas = sorted((root / rid / "samples").glob("*/meta.json"))
    assert len(metas) >= 30
    for m in metas[:10]:
        d = json.loads(m.read_text())
        jsonschema.validate(d, schema)
        core = {k: d[k] for k in old["required"]}
        if d["simulator"] == "isaac_sim":
            jsonschema.validate(core, old)                       # Isaac samples remain v1.0-valid
        else:                                                    # documented: v1.0 consumers reject geometric samples
            with pytest.raises(jsonschema.ValidationError):
                jsonschema.validate(core, old)
            jsonschema.validate(dict(core, simulator="isaac_sim"), old)   # ...only because of the simulator enum
        assert d["physical_verification"]["sensor_calibration"] is False
        assert d["vehicle_state"]["paint_system"]["spraying"] is False


def test_qa_accepts_clean_and_rejects_corrupt(small_run, tmp_path):
    root, rid = small_run
    run = tmp_path / rid
    shutil.copytree(root / rid, run)
    for f in ("accepted_index.jsonl", "qa_report.json"):
        (run / f).unlink()
    samples = sorted((run / "samples").iterdir())
    (samples[0] / "depth.png").write_bytes((samples[0] / "depth.png").read_bytes()[:-20])      # truncated
    m = json.loads((samples[1] / "meta.json").read_text())
    del m["vehicle_state"]
    (samples[1] / "meta.json").write_text(json.dumps(m))                                          # incomplete
    png.write(samples[2] / "rgb.png", np.zeros((180, 320, 3), np.uint8))                         # blank (sha fixed below)
    m2 = json.loads((samples[2] / "meta.json").read_text())
    from adp24.config import sha256_file
    m2["artifacts"]["rgb"].update(sha256=sha256_file(samples[2] / "rgb.png"), bytes=(samples[2] / "rgb.png").stat().st_size)
    (samples[2] / "meta.json").write_text(json.dumps(m2))
    rep = run_qa(run, QA)
    rej = {r["sample_id"]: r["reasons"] for r in rep["rejected_samples"]}
    assert any(x.startswith("Q04") for x in rej[samples[0].name])
    assert any(x.startswith("Q02") for x in rej[samples[1].name])
    assert any(x.startswith("Q13") for x in rej[samples[2].name])
    for s in samples[:3]:                       # moved, not deleted
        assert not s.exists() and (run / "rejected" / s.name / "rejection.json").is_file()
    assert rep["accepted"] == len(samples) - 3


def test_dataset_splits_are_scene_level_and_immutable(small_run, tmp_path):
    root, rid = small_run
    m = build_dataset(root, [rid], tmp_path / "ds", "adp24_ds_t1", QA["splits"])
    rows = {}
    for sp in ("train", "val", "test"):
        for line in (tmp_path / ("ds/splits/%s.jsonl" % sp)).read_text().splitlines():
            r = json.loads(line)
            rows.setdefault(r["scene_id"], set()).add(sp)
    assert all(len(v) == 1 for v in rows.values())           # no scene in two splits
    assert scene_split("seed:5", QA["splits"]) == scene_split("seed:5", QA["splits"])
    assert split_key({"scene_id": "x", "scene_params": {"seed": 5}}) == "seed:5"
    # a previous manifest whose test keys now land in train must be refused
    fake_prev = {"dataset_id": "prev", "test_scene_ids": [], "test_split_keys": [
        split_key(json.loads(l)) for l in (root / rid / "accepted_index.jsonl").read_text().splitlines()][:3]}
    if m["counts"].get("train"):
        with pytest.raises(RuntimeError, match="immutable test set"):
            build_dataset(root, [rid], tmp_path / "ds2", "adp24_ds_t2", QA["splits"], previous_manifest=fake_prev)


def test_preview_contact_sheet(small_run, tmp_path):
    from adp24.qa.preview import write_preview
    root, rid = small_run
    s = sorted((root / rid / "samples").iterdir())[:2]
    write_preview(s, tmp_path / "p.png", width=120)
    assert png.read(tmp_path / "p.png").shape[0] > 100
