import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: long-running (training / missions); deselect with -m 'not slow'")


@pytest.fixture(scope="session")
def cfgs():
    from adp24.sample.generate import load_cfgs
    return load_cfgs()


@pytest.fixture(scope="session")
def small_run(tmp_path_factory, cfgs):
    """A small QA'd geometric run (scenes x 2 frames, quarter resolution)."""
    root = tmp_path_factory.mktemp("runs")
    rid = "adp24_synthetic_20260101_000001"
    r = subprocess.run([sys.executable, "-m", "adp24.pipeline.run", "all", "--runs-root", str(root), "--run-id", rid,
                        "--scenes", "16", "--seed", "3", "--workers", "2", "--render-scale", "0.25",
                        "--frames-per-scene", "2"], cwd=str(REPO), capture_output=True, text=True, timeout=900)
    assert "PIPELINE_STATUS=PASS" in r.stdout, r.stdout[-3000:] + r.stderr[-3000:]
    return root, rid


@pytest.fixture()
def mock_aws(tmp_path):
    """Fake AWS CLI + fake worker (SSM payloads execute locally)."""
    t = tmp_path
    (t / "bin").mkdir()
    (t / "bin" / "aws").write_text('#!/usr/bin/env bash\nexec "%s" "%s" "$@"\n' % (sys.executable, REPO / "tests/mock/fake_aws.py"))
    (t / "bin" / "aws").chmod(0o755)
    b = t / "s3" / "aerora-adp24-273709947018-us-east-1"
    p1 = b / "simulation/phase1/adp24_phase1_20260930_095714"
    p1.mkdir(parents=True)
    from pxr import Usd, UsdGeom
    s = Usd.Stage.CreateNew(str(p1 / "adp24_phase1.usda"))
    UsdGeom.SetStageUpAxis(s, "Z")
    w = UsdGeom.Xform.Define(s, "/World")
    s.SetDefaultPrim(w.GetPrim())
    for p in ("/World/Ground", "/World/IndustrialWall"):
        UsdGeom.Cube.Define(s, p)
    UsdGeom.Xform.Define(s, "/World/AD_P24")
    s.GetRootLayer().Save()
    (p1 / "manifest.json").write_text('{"validated": true}')
    venv = t / "worker" / "venvs" / "adp24-tf" / "bin"
    venv.mkdir(parents=True)
    os.symlink(sys.executable, venv / "python")
    isaac = t / "isaac"
    isaac.mkdir()
    (isaac / "python.sh").write_text('#!/usr/bin/env bash\n[ "$1" = "--no-ros-env" ] && shift\nexec "%s" "$@"\n' % sys.executable)
    (isaac / "python.sh").chmod(0o755)
    (isaac / "VERSION").write_text("6.1.0-mock\n")
    env = dict(os.environ, PATH="%s:%s" % (t / "bin", os.environ["PATH"]), MOCK_S3_ROOT=str(t / "s3"),
               MOCK_SSM_STATE=str(t / "ssm"), ADP24_WORKER_BASE=str(t / "worker"), ADP24_BASE=str(t / "worker"),
               ADP24_ISAAC=str(isaac), ADP24_POLL_S="0.05", ADP24_SKIP_SYSTEMD="1",
               ADP24_PERSIST=str(t / "ebs_not_persisted"), ADP24_AUTOSTOP_DIR=str(t / "autostop"),
               ADP24_VENV=str(t / "worker" / "venvs" / "adp24-tf"))
    return {"root": t, "env": env, "bucket": b}


def ctl(env, *args, timeout=900):
    r = subprocess.run([sys.executable, str(REPO / "tools/adp24ctl.py"), *args], capture_output=True, text=True,
                       env=env, cwd=str(REPO), timeout=timeout)
    import json
    try:
        return r.returncode, json.loads(r.stdout)
    except ValueError:
        raise AssertionError("ctl output not JSON: %s %s" % (r.stdout[-2000:], r.stderr[-2000:]))


@pytest.fixture()
def run_ctl():
    return ctl
