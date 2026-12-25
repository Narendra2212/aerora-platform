"""
Validator tests: the gate must FAIL the buggy (exit-0) run, PASS the patched run,
and catch stale, blank and missing sensor data.
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("pxr")

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent
FIXTURE = HERE / "fixtures" / "fake_phase2_step1_sensorized.py"
PATCHER = TOOLS / "patch_createattribute.py"
VALIDATOR = TOOLS / "validate_phase2_step1.py"


def run_fixture(tmp_path, script):
    env = dict(os.environ, ADP24_CACHE=str(tmp_path / "cache"))
    start = time.time()
    r = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, env=env)
    log = tmp_path / "run.log"
    log.write_text(r.stdout + r.stderr, encoding="utf-8")
    return r.returncode, log, tmp_path / "cache" / "runs" / "adp24_phase2_step1_sensorized", start


def validate(run_dir, log, out, start, script):
    r = subprocess.run([sys.executable, str(VALIDATOR), "--run-dir", str(run_dir), "--log", str(log),
                        "--out-dir", str(out), "--run-id", "test_run", "--script", str(script),
                        "--git-commit", "testsha", "--run-start", str(start), "--no-simapp-fallback"],
                       capture_output=True, text=True)
    rep = json.loads((out / "validation_report.json").read_text())
    return r, rep


def patched_copy(tmp_path):
    s = tmp_path / "step1.py"
    shutil.copy(FIXTURE, s)
    r = subprocess.run([sys.executable, str(PATCHER), "--apply", "--file", str(s),
                        "--backup-suffix", ".orig"], capture_output=True, text=True)
    assert r.returncode == 0 and "CREATEATTRIBUTE_SITES_WRAPPED=1" in r.stdout, r.stdout
    return s


def test_buggy_run_exits_zero_but_gate_fails(tmp_path):
    rc, log, run_dir, start = run_fixture(tmp_path, FIXTURE)
    assert rc == 0  # Kit-like behaviour: exit code is not evidence
    assert "Prim.CreateAttribute(Prim, str, str)" in log.read_text()
    r, rep = validate(run_dir, log, tmp_path / "v", start, FIXTURE)
    assert r.returncode == 1 and rep["status"] == "FAIL"
    blocking = set(rep["blocking_failures"])
    assert "V15" in blocking          # traceback in log
    assert "V02" in blocking          # USD never saved -> missing
    assert "VALIDATION_STATUS=FAIL" in r.stdout


def test_patched_run_passes_with_full_lineage(tmp_path):
    script = patched_copy(tmp_path)
    rc, log, run_dir, start = run_fixture(tmp_path, script)
    assert rc == 0 and "PHASE2_STEP1_SENSORIZED_COMPLETE" in log.read_text()
    r, rep = validate(run_dir, log, tmp_path / "v", start, script)
    assert r.returncode == 0, r.stdout
    assert rep["status"] == "PASS" and rep["blocking_failures"] == []
    ids = {c["id"]: c for c in rep["checks"]}
    for cid in ("V01", "V02", "V03", "V04", "V05", "V06", "V07", "V08", "V09", "V10", "V11", "V12", "V14", "V15"):
        assert ids[cid]["status"] == "PASS", (cid, ids[cid])
    assert ids["V11"]["evidence"]["results"][0]["median_m"] == 2.0
    assert set(ids["V15"]["evidence"]["sensor_sentinels"]) == {
        "RGB_CAMERA_SENSOR=CREATED", "DEPTH_SENSOR=CREATED", "LIDAR_SENSOR=CREATED"}
    m = json.loads((tmp_path / "v" / "run_manifest.json").read_text())
    assert m["aircraft"] == "AD-P24" and m["usd_vehicle_prim"] == "/World/AD_P24"
    assert m["artifact"]["default_prim"] == "/World/AD_P24"
    assert m["code"]["git_commit"] == "testsha" and len(m["code"]["script_sha256"]) == 64
    assert m["lineage"]["phase1_baseline_run_id"] == "adp24_phase1_20260930_095714"
    assert all(v is False for v in m["verification"].values())
    assert m["release_status"] == "simulation_artifact_only"
    assert all(len(f["sha256"]) == 64 for f in m["files"])


def test_stale_files_and_blank_rgb_fail(tmp_path):
    script = patched_copy(tmp_path)
    _, log, run_dir, start = run_fixture(tmp_path, script)
    for f in (run_dir / "frames").glob("rgb_*.npy"):
        np.save(f, np.zeros((720, 1280, 3), np.uint8))  # blank frames
    old = run_dir / "frames" / "depth_0000.npy"
    os.utime(old, (start - 3600, start - 3600))           # pre-run artifact
    _, rep = validate(run_dir, log, tmp_path / "v", start, script)
    assert {"V10", "V14"} <= set(rep["blocking_failures"])


def test_missing_lidar_data_fails_even_with_lidar_prim(tmp_path):
    script = patched_copy(tmp_path)
    _, log, run_dir, start = run_fixture(tmp_path, script)
    for f in (run_dir / "frames").glob("lidar_*.npy"):
        f.unlink()
    _, rep = validate(run_dir, log, tmp_path / "v", start, script)
    ids = {c["id"]: c for c in rep["checks"]}
    assert ids["V07"]["status"] == "PASS"   # structure exists...
    assert "V12" in rep["blocking_failures"]  # ...but no data -> sensor not proven


def test_missing_log_is_blocking(tmp_path):
    script = patched_copy(tmp_path)
    _, _, run_dir, start = run_fixture(tmp_path, script)
    r = subprocess.run([sys.executable, str(VALIDATOR), "--run-dir", str(run_dir), "--out-dir",
                        str(tmp_path / "v"), "--run-id", "t", "--no-simapp-fallback"],
                       capture_output=True, text=True)
    rep = json.loads((tmp_path / "v" / "validation_report.json").read_text())
    assert r.returncode == 1 and "V15" in rep["blocking_failures"]


def test_float32_clipping_is_not_a_false_warning(tmp_path):
    script = patched_copy(tmp_path)
    _, log, run_dir, start = run_fixture(tmp_path, script)
    _, rep = validate(run_dir, log, tmp_path / "v", start, script)
    warned = [c["evidence"].get("path") for c in rep["checks"] if c["id"] == "V06w"]
    assert "/World/AD_P24/Sensors/RGBCamera" not in warned      # float32(0.1) within tolerance
    assert "/World/AD_P24/Sensors/DepthCamera" in warned        # USD default near=1.0 m is a real gap


def test_simapp_fallback_keeps_real_exit_code(tmp_path):
    """F21 regression: Kit's SimulationApp.close() ends the process with exit 0. On the worker this turned
    VALIDATION_STATUS=FAIL into VALIDATION_RC=0 and a failed run was published. The validator must exit
    with its real code on the SimulationApp path."""
    fake = tmp_path / "fake_kit"
    (fake / "pxr").mkdir(parents=True)
    (fake / "pxr" / "__init__.py").write_text('raise ImportError("pxr needs Kit (test double)")\n')
    (fake / "isaacsim").mkdir()
    (fake / "isaacsim" / "__init__.py").write_text(
        "import os, sys\n"
        "class SimulationApp:\n"
        "    def __init__(self, cfg):\n"
        "        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))\n"
        "        sys.path[:] = [p for p in sys.path if os.path.abspath(p or '.') != here]\n"
        "        sys.modules.pop('pxr', None)\n"
        "    def close(self):\n"
        "        os._exit(0)   # what Kit does\n")
    run_dir = tmp_path / "empty_run"
    run_dir.mkdir()
    env = dict(os.environ, PYTHONPATH=str(fake) + os.pathsep + os.environ.get("PYTHONPATH", ""))
    r = subprocess.run([sys.executable, str(TOOLS / "validate_phase2_step1.py"), "--run-dir", str(run_dir),
                        "--out-dir", str(tmp_path / "out"), "--run-id", "adp24_phase2_step1_20261013_000000"],
                       capture_output=True, text=True, env=env, timeout=300)
    assert "VALIDATOR_NOTE=pxr imported via SimulationApp fallback" in r.stdout, r.stdout + r.stderr
    assert "VALIDATION_STATUS=FAIL" in r.stdout
    assert r.returncode == 1, "exit code must reflect FAIL even when Kit's close() would exit 0"
