"""
Drives the real Invoke-ADP24Phase2Step1.ps1 through Preflight -> Capture -> Fix -Commit
against a mock worker (fake aws CLI that executes SSM payloads locally, fake python.sh,
test-double Step 1 script). Skipped when PowerShell (pwsh) is not installed.
Proves orchestration, Base64/SSM payload handling, S3 log parsing, local source
reconciliation and gated commit. It does NOT prove anything about Isaac Sim.
"""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("pxr")
PWSH = shutil.which("pwsh") or ("/opt/pwsh/pwsh" if Path("/opt/pwsh/pwsh").exists() else None)
if not PWSH:  # pragma: no cover
    pytest.skip("pwsh not installed", allow_module_level=True)

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent
FIXTURE = HERE / "fixtures" / "fake_phase2_step1_sensorized.py"
BUCKET = "aerora-adp24-273709947018-us-east-1"
P1 = "simulation/phase1/adp24_phase1_20260930_095714/"


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout


@pytest.fixture()
def env(tmp_path):
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    shutil.copytree(TOOLS, repo / "tools" / "phase2", ignore=shutil.ignore_patterns("tests", "__pycache__"))
    (repo / "simulation" / "isaac" / "scripts").mkdir(parents=True)
    (repo / "simulation" / "isaac" / "scripts" / "adp24_scene.py").write_text('root = "/World/AD-P24"  # stale local\n')
    (repo / "configs").mkdir()
    (repo / "configs" / "project.yaml").write_text("project:\n  aircraft: AD-P24\n")
    git(repo, "init", "-q"); git(repo, "config", "user.email", "t@t"); git(repo, "config", "user.name", "t")
    git(repo, "add", "-A"); git(repo, "commit", "-qm", "base")

    s3 = tmp_path / "s3" / BUCKET
    (s3 / P1).mkdir(parents=True)
    (s3 / P1 / "adp24_phase1.usda").write_bytes(b"#usda 1.0\n" + b" " * (6849 - 10))
    (s3 / P1 / "manifest.json").write_text(json.dumps({
        "run_id": "adp24_phase1_20260930_095714", "artifact": "adp24_phase1.usda",
        "artifact_size_bytes": 6849, "validated": True, "default_prim": "/World/AD_P24"}))
    (s3 / "simulation/runs/20260929_194453").mkdir(parents=True)
    (s3 / "simulation/runs/20260929_194453/adp24_phase1.usda").write_bytes(b"#usda 1.0\n\n")

    isaac = tmp_path / "isaac"; isaac.mkdir()
    (isaac / "python.sh").write_text('#!/usr/bin/env bash\n[ "${1:-}" = "--no-ros-env" ] && shift\nexec %s "$@"\n' % sys.executable)
    (isaac / "python.sh").chmod(0o755)
    (isaac / "VERSION").write_text("6.1.0-mock\n")
    wroot = tmp_path / "wroot"
    ws = wroot / "simulation" / "isaac" / "scripts"; ws.mkdir(parents=True)
    shutil.copy(FIXTURE, ws / "phase2_step1_sensorized.py")
    (ws / "adp24_scene.py").write_text('root = "/World/AD_P24"  # fixed on worker\n')
    cache = tmp_path / "cache"
    (cache / "runs" / "adp24_phase2_step1_sensorized").mkdir(parents=True)
    (cache / "runs" / "adp24_phase2_step1_sensorized" / "failure.json").write_text("{}")

    b = tmp_path / "bin"; b.mkdir()
    (b / "aws").write_text('#!/bin/sh\nexec %s %s "$@"\n' % (sys.executable, HERE / "mock" / "fake_aws.py"))
    (b / "aws").chmod(0o755)
    e = dict(os.environ, PATH="%s:%s" % (b, os.environ["PATH"]), MOCK_S3_ROOT=str(tmp_path / "s3"),
             MOCK_SSM_STATE=str(tmp_path / "ssm"), ADP24_ISAAC=str(isaac), ADP24_ROOT=str(wroot),
             ADP24_CACHE=str(cache), ADP24_EVIDENCE_ROOT=str(tmp_path / "evidence"))
    return {"repo": repo, "env": e, "s3": s3, "wstep1": ws / "phase2_step1_sensorized.py"}


def ps(env, *args):
    r = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File",
                        str(env["repo"] / "tools" / "phase2" / "Invoke-ADP24Phase2Step1.ps1"), *args],
                       capture_output=True, text=True, env=env["env"], timeout=600)
    return r.returncode, r.stdout + r.stderr


def test_full_flow_preflight_capture_fix_commit(env):
    rc, out = ps(env, "-Mode", "Preflight")
    assert rc == 0, out[-3000:]
    assert "size match" in out and "True" in out and "NOT ENABLED" in out

    rc, out = ps(env, "-Mode", "Capture")
    assert rc == 0, out[-4000:]
    m = re.search(r"-Mode Fix -CaptureId (\d{8}_\d{6})", out)
    assert m, out[-3000:]
    cap = m.group(1)
    assert "CREATEATTRIBUTE_STR_TYPE" in out
    assert re.search(r"SSM CommandId\s+[0-9a-f-]{36}", out)
    local_step1 = env["repo"] / "simulation" / "isaac" / "scripts" / "phase2_step1_sensorized.py"
    assert local_step1.read_bytes() == FIXTURE.read_bytes()            # pulled from worker, unmodified
    assert "LOCAL != WORKER" in out                                    # stale adp24_scene.py flagged
    assert "/World/AD-P24" in (env["repo"] / "simulation/isaac/scripts/adp24_scene.py").read_text()  # not overwritten
    capdir = env["repo"] / "reports" / "phase2_step1" / ("capture_" + cap)
    for f in ("capture_status.json", "phase1_check.json", "createattr_proposed.diff",
              "ssm_capture_payload.json", "ssm_capture_result.json", "remote_capture.log",
              "s3_simulation_listing.txt"):
        assert (capdir / f).is_file(), f
    assert "simulation/runs/20260929_194453/adp24_phase1.usda" in (capdir / "s3_simulation_listing.txt").read_text()

    git(env["repo"], "add", "-A"); git(env["repo"], "commit", "-qm", "capture evidence")
    rc, out = ps(env, "-Mode", "Fix", "-CaptureId", cap, "-Commit")
    assert rc == 0, out[-5000:]
    assert re.search(r"ADP24_FIX_STATUS\s+PASS", out)
    assert "_adp24_sdf_type(" in local_step1.read_text()              # local mirrors patched worker
    assert local_step1.read_bytes() == env["wstep1"].read_bytes()
    runs = list((env["s3"] / "simulation" / "phase2" / "step1").iterdir())
    assert len(runs) == 1 and (runs[0] / "_VALIDATED.json").is_file()
    rid = runs[0].name
    assert (env["repo"] / "reports" / "phase2_step1" / rid / "validation" / "validation_report.md").is_file()
    log = git(env["repo"], "log", "--oneline", "-n", "1")
    assert "validated run " + rid in log
    files = git(env["repo"], "show", "--name-only", "--pretty=format:", "HEAD").split()
    assert "simulation/isaac/scripts/phase2_step1_sensorized.py" in files
    assert all(f.startswith(("simulation/isaac/scripts/", "tools/phase2", "reports/phase2_step1/")) for f in files)


def test_wrong_account_is_refused(env):
    env["env"]["MOCK_ACCOUNT"] = "111111111111"
    rc, out = ps(env, "-Mode", "Preflight")
    assert rc != 0 and "Wrong AWS account" in out


def test_admin_profile_is_refused(env):
    rc, out = ps(env, "-Mode", "Preflight", "-AwsProfile", "aws-admin")
    assert rc != 0 and "Refusing to run with the aws-admin profile" in out


def test_fix_refuses_without_matching_capture_signature(env, tmp_path):
    cap = env["repo"] / "reports" / "phase2_step1" / "capture_20260101_000000"
    cap.mkdir(parents=True)
    (cap / "capture_status.json").write_text(json.dumps({
        "repro_signature": "OTHER_TRACEBACK", "step1_sha256": "x", "scan_sites": []}))
    rc, out = ps(env, "-Mode", "Fix", "-CaptureId", "20260101_000000")
    assert rc != 0 and "Refusing to patch" in out
