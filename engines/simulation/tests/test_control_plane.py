"""Control plane (tools/adp24ctl.py) + worker task runner (remote/adp24_task.sh) + MCP, end to end on a
mock AWS whose SSM executes payloads locally. Proves gating and S3 layout, not real AWS behaviour."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None,
                                reason="mock worker needs bash + POSIX symlinks (runs on Linux CI / the worker)")

REPO = Path(__file__).resolve().parents[1]


def test_task_runner_syntax():
    for f in ("remote/adp24_task.sh", "simulation/gazebo/run_planning_mission.sh"):
        assert subprocess.run(["bash", "-n", str(REPO / f)]).returncode == 0


def test_preflight_and_refusals(mock_aws, run_ctl):
    env = mock_aws["env"]
    rc, out = run_ctl(env, "preflight")
    assert rc == 0 and out["ok"] and out["phase1_checkpoint"]["present"] and out["step1_gate"]["validated"] is False
    rc, out = run_ctl(dict(env, AERORA_AWS_PROFILE="aws-admin"), "preflight")
    assert rc == 2 and "aws-admin" in out["error"]
    rc, out = run_ctl(dict(env, MOCK_ACCOUNT="111111111111"), "preflight")
    assert rc == 2 and "account" in out["error"]
    rc, out = run_ctl(dict(env, MOCK_PING="ConnectionLost"), "run", "worker_inventory")
    assert rc == 2 and "PingStatus" in out["error"]
    rc, out = run_ctl(env, "run", "rm_everything")
    assert rc == 2
    rc, out = run_ctl(env, "run", "step2", "COUNT=2;reboot")
    assert rc == 2 and "bad parameter" in out["error"]


def test_release_is_immutable_and_lf(mock_aws, run_ctl, tmp_path):
    env = mock_aws["env"]
    rc, out = run_ctl(env, "release")
    assert rc == 0 and out["s3"].endswith(".tar.gz")
    import tarfile
    with tarfile.open(out["tarball"]) as tf:
        names = tf.getnames()
        assert "remote/adp24_task.sh" in names and "RELEASE_ID" in names and "adp24/scene/randomize.py" in names
        assert b"\r\n" not in tf.extractfile("remote/adp24_task.sh").read()
        assert "configs/phase2/environment.yaml.json" in names
    sys.path.insert(0, str(REPO / "tools"))


def test_step1_gate_controls_publication(mock_aws, run_ctl):
    env, b = mock_aws["env"], mock_aws["bucket"]
    rc, out = run_ctl(env, "run", "step2", "COUNT=2", "SEED=1")
    assert out["ADP24_TASK_STATUS"] == "GATED_STEP1_NOT_VALIDATED"
    assert not (b / "simulation/phase2/step2").exists()
    assert "reports/phase2_step2/" in out["S3_RESULT_PREFIX"]
    # once Step 1 is validated, Step 2 publishes under simulation/phase2/step2/
    # F21 regression: a marker whose validation report FAILED must not open the gate
    bad = b / "simulation/phase2/step1/adp24_phase2_step1_20261009_200039"
    (bad / "validation").mkdir(parents=True)
    (bad / "_VALIDATED.json").write_text("{}")
    (bad / "validation" / "validation_report.json").write_text('{"status": "FAIL"}')
    rc, out = run_ctl(env, "gate")
    assert out["validated"] is False and out["rejected_markers"] == ["adp24_phase2_step1_20261009_200039"]
    rc, out = run_ctl(env, "run", "step2", "COUNT=2", "SEED=1")
    assert out["ADP24_TASK_STATUS"] == "GATED_STEP1_NOT_VALIDATED"
    v = b / "simulation/phase2/step1/adp24_phase2_step1_20261009_000000"
    (v / "validation").mkdir(parents=True)
    (v / "_VALIDATED.json").write_text("{}")
    (v / "validation" / "validation_report.json").write_text('{"status": "PASS"}')
    rc, out = run_ctl(env, "run", "step2", "COUNT=2", "SEED=1")
    assert rc == 0 and out["ADP24_TASK_STATUS"] == "PASS" and "/simulation/phase2/step2/" in out["S3_RESULT_PREFIX"]
    run = out["S3_RESULT_PREFIX"].split("aerora-adp24-273709947018-us-east-1/")[1]
    assert (b / run / "run_manifest.json").is_file()
    assert not any((b / "simulation/phase1").rglob("*step2*"))


def test_pipeline_smoke_publishes_dataset(mock_aws, run_ctl):
    env, b = mock_aws["env"], mock_aws["bucket"]
    rc, out = run_ctl(env, "run", "pipeline", "SCENES=6", "SEED=4", "BACKEND=geometric", "WORKERS=2",
                      "RENDER_SCALE=0.25", "FRAMES=2", "--attach", "--smoke")
    assert rc == 0 and out["ADP24_TASK_STATUS"] == "PASS", out
    pre = out["S3_RESULT_PREFIX"].split("aerora-adp24-273709947018-us-east-1/")[1]
    assert pre.startswith("experiments/smoke/pipeline/")
    assert (b / pre / "_VALIDATED.json").is_file() and (b / pre / "manifests/dataset_manifest.json").is_file()
    assert not (b / "synthetic/validated").exists()            # smoke never lands in training data
    run_id = out["run_id"]
    assert (b / "validation/synthetic" / run_id / "qa_report.json").is_file()
    assert (REPO / "reports/tasks" / run_id / "task.log").is_file()


def test_mcp_server_protocol(mock_aws):
    env = mock_aws["env"]
    lines = [json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}), "not json at all",
             json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
             json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "aerora_status", "arguments": {}}}),
             json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                         "params": {"name": "adp24_run_task", "arguments": {"task": "nope"}}})]
    r = subprocess.run([sys.executable, "-m", "aerora_mcp.server"], input="\n".join(lines) + "\n", capture_output=True,
                       text=True, env=env, cwd=str(REPO), timeout=300)
    resp = {j["id"]: j for j in map(json.loads, r.stdout.splitlines())}
    assert resp[1]["result"]["serverInfo"]["version"] == "0.3.1"
    names = {t["name"] for t in resp[2]["result"]["tools"]}
    assert {"aerora_status", "adp24_run_task", "adp24_task_status", "aws_artifacts"} <= names
    st = json.loads(resp[3]["result"]["content"][0]["text"])
    assert st["ok"] is True
    assert resp[4]["result"]["isError"] is True


def test_mcp_server_requests_run_concurrently(monkeypatch):
    """F26: the old server read one stdin line, ran it to completion, then read the next - so a single
    slow call (a non-detached task polling SSM for up to an hour) silently queued every other call,
    however fast or read-only, behind it until it finished. Each request now runs on its own thread."""
    import importlib
    server = importlib.import_module("aerora_mcp.server")

    order, lock = [], threading.Lock()

    def fake_dispatch(name, args):
        if name == "slow":
            time.sleep(0.5)
        with lock:
            order.append(name)
        return {"name": name}

    monkeypatch.setattr(server, "_dispatch", fake_dispatch)

    def line(i, name):
        return json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                           "params": {"name": name, "arguments": {}}})

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        t_slow = threading.Thread(target=server._handle_and_reply, args=(line(1, "slow"),))
        t_slow.start()
        time.sleep(0.05)                                        # the slow call is issued first ...
        t_fast = threading.Thread(target=server._handle_and_reply, args=(line(2, "fast"),))
        t_fast.start()
        t_fast.join(timeout=5)
        t_slow.join(timeout=5)

    assert order == ["fast", "slow"]                             # ... but finishes second: no queuing
    ids = [json.loads(l)["id"] for l in out.getvalue().splitlines()]
    assert ids.index(2) < ids.index(1)                           # fast's response was written first


def test_isaac_backup_and_restore_keep_permissions(mock_aws, run_ctl):
    """F15: the Isaac install lives on instance-store NVMe. Backup must be restorable with exec bits."""
    env, root = mock_aws["env"], mock_aws["root"]
    isaac = root / "isaac"
    (isaac / "kit").mkdir()
    (isaac / "kit" / "kit").write_text("#!/bin/sh\necho kit\n")
    (isaac / "kit" / "kit").chmod(0o755)
    os.symlink("kit/kit", isaac / "kit_link")
    rc, out = run_ctl(env, "run", "backup_worker", "ISAAC_INSTALL=1")
    assert rc == 0 and out["ADP24_TASK_STATUS"] == "PASS", out
    tars = list((mock_aws["bucket"] / "automation/worker_backup/isaac").glob("*.tar"))
    assert len(tars) == 1
    ws = root / "worker" / "workspace" / "adp24-sim" / "simulation" / "isaac" / "scripts"
    ws.mkdir(parents=True)
    (ws / "phase2_step1_sensorized.py").write_text("# step1\n")
    rc, out = run_ctl(env, "run", "backup_worker")
    wsb = out["BACKUP_PREFIX"].split("aerora-adp24-273709947018-us-east-1/")[1] + "workspace.tgz"
    # simulate instance stop: NVMe wiped (Isaac, workspace, isaac-cache)
    shutil.move(str(isaac), str(root / "isaac_wiped"))
    shutil.move(str(root / "worker" / "workspace"), str(root / "workspace_wiped"))
    rc, out = run_ctl(env, "run", "restore_isaac")                # no WORKSPACE_BACKUP -> must refuse
    assert out["ADP24_TASK_STATUS"] == "FAIL_WORKSPACE_MISSING"
    rc, out = run_ctl(env, "run", "restore_isaac", "WORKSPACE_BACKUP=" + wsb)
    assert rc == 0 and out["ADP24_TASK_STATUS"] == "PASS", out
    assert os.access(isaac / "python.sh", os.X_OK) and os.access(isaac / "kit" / "kit", os.X_OK)
    assert os.path.islink(isaac / "kit_link")
    assert (ws / "phase2_step1_sensorized.py").read_text() == "# step1\n"
    p1 = root / "worker" / "isaac-cache" / "runs" / "adp24_phase1_20260930_095714" / "adp24_phase1.usda"
    assert p1.is_file() and not os.access(p1, os.W_OK) or os.geteuid() == 0
    rc, out = run_ctl(env, "run", "restore_isaac")                # idempotent when present
    assert out["ADP24_TASK_STATUS"] == "PASS"


def test_worker_start_stop_waits_for_ssm(mock_aws, run_ctl):
    env = dict(mock_aws["env"], MOCK_EC2_STATE="stopped")
    (mock_aws["root"] / "ssm").mkdir(exist_ok=True)
    (mock_aws["root"] / "ssm" / "ec2_state").write_text("stopped")
    rc, out = run_ctl(env, "worker", "state")
    assert out["state"] == "stopped" and out["worker_ping"] == "NotRegistered"
    rc, out = run_ctl(env, "run", "worker_inventory")
    assert rc == 2 and "PingStatus" in out["error"]
    rc, out = run_ctl(env, "worker", "start")
    assert rc == 0 and out["state"] == "running" and out["ready"] is True
    rc, out = run_ctl(env, "run", "worker_inventory")
    assert out["ADP24_TASK_STATUS"] == "PASS"
    rc, out = run_ctl(env, "worker", "stop")
    assert rc == 0 and out["state"] == "stopped"
    rc, out = run_ctl(dict(env, AERORA_AWS_PROFILE="aws-admin"), "worker", "start")
    assert rc == 2 and "aws-admin" in out["error"]
    rc, out = run_ctl(env, "run", "step2", "ADP24_ISAAC=/tmp/x")
    assert rc == 2 and "reserved" in out["error"]


def test_mcp_run_task_defaults_to_detached_even_when_cli_doesnt(mock_aws, run_ctl):
    """F26: worker_inventory's own CLI default is attached (TASKS["worker_inventory"] = (600, False)) -
    confirmed here directly through the CLI - but adp24_run_task over MCP must still default to
    detach=True regardless of the task, so a call never blocks the single MCP round trip on SSM."""
    env = mock_aws["env"]
    rc, out = run_ctl(env, "run", "worker_inventory")
    assert rc == 0 and out["ADP24_TASK_STATUS"] == "PASS" and out["detached"] is False   # CLI: attached
    req = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                      "params": {"name": "adp24_run_task", "arguments": {"task": "worker_inventory"}}})
    r = subprocess.run([sys.executable, "-m", "aerora_mcp.server"], input=req + "\n", capture_output=True,
                       text=True, env=env, cwd=str(REPO), timeout=300)
    resp = json.loads(r.stdout.strip())
    body = json.loads(resp["result"]["content"][0]["text"])
    assert body["detached"] is True and body["state"] == "DETACHED"                     # MCP: detached


def test_step1_v2_validates_but_never_publishes_test_pattern(mock_aws, run_ctl):
    """Full step1 task on the mock worker. The test-pattern backend passes the validator but must NOT
    publish (only Isaac RTX output may become the validated Step 1 artifact)."""
    env, b = mock_aws["env"], mock_aws["bucket"]
    baseline = b / "simulation/phase1/adp24_phase1_20260930_095714/adp24_phase1.usda"
    before = baseline.read_bytes()
    rc, out = run_ctl(dict(env, ADP24_ISAAC=str(mock_aws["root"] / "none")), "run", "step1")   # no Isaac Sim
    assert out["ADP24_TASK_STATUS"] == "ABORTED_NEEDS_RESTORE"
    (mock_aws["root"] / "worker" / "workspace").mkdir(parents=True)
    rc, out = run_ctl(env, "run", "restore_isaac")
    assert out["ADP24_TASK_STATUS"] == "PASS", out
    rc, out = run_ctl(env, "run", "step1", "RGB_BACKEND=test_pattern", "FRAMES=1")
    assert out["ADP24_TASK_STATUS"] == "FAIL_NOT_PUBLISHABLE_BACKEND", out
    log = (REPO / "reports/tasks" / out["run_id"] / "task.log").read_text()
    assert "VALIDATION_STATUS_STDOUT=PASS VALIDATION_STATUS_REPORT=PASS RGB_BACKEND=test_pattern_NOT_FOR_PUBLICATION" in log
    assert "SCENE=adp24_phase1_r2 SHA256=" in log                  # the corrected scene, from the release
    lineage = json.loads((b / "reports/phase2_step1" / out["run_id"] / "validation/run_manifest.json").read_text())["lineage"]
    assert lineage["phase1_baseline_run_id"] == "adp24_phase1_r2" and "#sha256=" in lineage["phase1_baseline_s3"]
    assert baseline.read_bytes() == before
    assert not (b / "simulation/phase2/step1").exists()
    assert (b / "reports/phase2_step1" / out["run_id"] / "validation/validation_report.json").is_file()
    rc, out = run_ctl(env, "gate")
    assert out["validated"] is False
    rc, out = run_ctl(env, "run", "step1", "RGB_BACKEND=isaac")      # mock has no isaacsim -> honest FAIL
    assert out["ADP24_TASK_STATUS"] == "FAIL_VALIDATION"
    assert not (b / "simulation/phase2/step1").exists()


def test_step1_refuses_a_changed_scene(mock_aws, run_ctl):
    env, root = mock_aws["env"], mock_aws["root"]
    run_ctl(env, "run", "worker_inventory")                         # puts a release on the mock worker
    rel = next(p for p in (root / "worker" / "releases").iterdir() if (p / "RELEASE_ID").is_file())
    scene = rel / "simulation/isaac/scenes/adp24_phase1_r2/adp24_phase1.usda"
    scene.write_text(scene.read_text() + "\n")
    r = subprocess.run(["bash", "remote/adp24_task.sh", "step1", "adp24_step1_20260101_000000"], cwd=str(rel),
                       env=env, capture_output=True, text=True, timeout=300)
    assert "ADP24_TASK_STATUS=ABORTED_SCENE_CHECKSUM" in r.stdout, r.stdout + r.stderr


def test_persist_isaac_survives_stop(mock_aws, run_ctl):
    """persist_isaac moves Isaac/workspace/cache onto 'EBS'; after a simulated stop (NVMe wiped) the next
    task relinks and restore_isaac has nothing to download."""
    env, root, b = mock_aws["env"], mock_aws["root"], mock_aws["bucket"]
    base, ebs = root / "worker", root / "ebs"
    shutil.move(str(root / "isaac"), str(base / "isaac-sim"))
    (base / "isaac-sim" / "kit").mkdir()
    (base / "isaac-sim" / "kit" / "kit").write_text("#!/bin/sh\n")
    (base / "isaac-sim" / "kit" / "kit").chmod(0o755)
    (base / "workspace" / "adp24-sim").mkdir(parents=True)
    (base / "workspace" / "adp24-sim" / "marker.txt").write_text("ws\n")
    env = dict(env, ADP24_ISAAC=str(base / "isaac-sim"), ADP24_PERSIST=str(ebs), ADP24_ASSUME_EBS="1",
               ADP24_PERSIST_MARGIN_GB="0")
    rc, out = run_ctl(env, "run", "persist_isaac")
    assert rc == 0 and out["ADP24_TASK_STATUS"] == "PASS", out
    for it in ("isaac-sim", "workspace", "isaac-cache", "evidence"):
        assert os.path.islink(base / it) and os.readlink(base / it) == str(ebs / it)
    assert os.access(ebs / "isaac-sim" / "kit" / "kit", os.X_OK)
    assert (ebs / "isaac-cache/runs/adp24_phase1_20260930_095714/adp24_phase1.usda").is_file()
    # simulated stop: instance store comes back empty (task logs under runs/ are lost too)
    for p in list(base.iterdir()):
        if p.name != "venvs":
            shutil.rmtree(p) if (p.is_dir() and not p.is_symlink()) else p.unlink()
    rc, out = run_ctl(env, "run", "restore_isaac")              # no WORKSPACE_BACKUP needed any more
    assert rc == 0 and out["ADP24_TASK_STATUS"] == "PASS", out
    log = (REPO / "reports/tasks" / out["run_id"] / "task.log").read_text()
    assert "WORKER_PERSISTENCE=PERSISTED" in log and "ISAAC=present" in log and "WORKSPACE=present" in log
    assert "PHASE1_BASELINE=present" in log and "Restoring" not in log
    assert (base / "workspace" / "adp24-sim" / "marker.txt").read_text() == "ws\n"
    rc, out = run_ctl(env, "run", "persist_isaac")              # idempotent
    assert out["ADP24_TASK_STATUS"] == "PASS"


def test_autostop_requires_verified_stop_behaviour(mock_aws, run_ctl):
    env, root = mock_aws["env"], mock_aws["root"]
    rc, out = run_ctl(env, "run", "install_autostop", "CONFIRMED_STOP_BEHAVIOR=stop")      # cannot be passed by hand
    assert rc == 2 and "must be run via" in out["error"]
    rc, out = run_ctl(env, "run", "install_autostop")          # F27: not even without that param - never run directly
    assert rc == 2 and "must be run via" in out["error"]
    assert "install_autostop" not in __import__("aerora_mcp.server", fromlist=["TASK_NAMES"]).TASK_NAMES
    rc, out = run_ctl(dict(env, MOCK_SHUTDOWN_BEHAVIOR="terminate"), "autostop")
    assert rc == 2 and "TERMINATE" in out["error"]
    rc, out = run_ctl(dict(env, MOCK_SHUTDOWN_BEHAVIOR="denied"), "autostop")
    assert rc == 2 and "never installed unverified" in out["error"]
    assert not (root / "autostop" / "autostop.conf").exists()
    rc, out = run_ctl(env, "autostop", "IDLE_MIN=5")                                         # below the 10-min floor
    assert out["ADP24_TASK_STATUS"].startswith("ABORTED_BAD_ARG")
    rc, out = run_ctl(env, "autostop", "IDLE_MIN=45", "MAX_UPTIME_H=12")
    assert rc == 0 and out["ADP24_TASK_STATUS"] == "PASS" and out["verified_shutdown_behavior"] == "stop", out
    conf = (root / "autostop" / "autostop.conf").read_text()
    assert "IDLE_MIN=45" in conf and "MAX_UPTIME_H=12" in conf and "DRY_RUN=0" in conf
    log = (REPO / "reports/tasks" / out["run_id"] / "task.log").read_text()
    assert "AUTOSTOP_SELFTEST=PASS" in log
    rc, out = run_ctl(env, "keepalive", "HOURS=8")
    assert out["ADP24_TASK_STATUS"] == "PASS"
    assert int((root / "autostop" / "keepalive_until").read_text()) > 0
    rc, out = run_ctl(env, "keepalive", "HOURS=100")
    assert out["ADP24_TASK_STATUS"].startswith("ABORTED_BAD_ARG")


def test_cost_report(mock_aws, run_ctl):
    env = mock_aws["env"]
    rc, out = run_ctl(env, "cost")
    assert rc == 0 and out["worker"]["state"] == "running" and 0.9 < out["worker"]["uptime_h"] < 1.1
    assert out["worker"]["est_session_usd"] > 0 and out["ebs"]["provisioned_gb"] == 146
    assert "not permitted" in out["month_to_date_usd"]["note"] and "simulation/phase1" in out["s3"]["largest_prefixes_gb"]
    rc, out = run_ctl(dict(env, MOCK_CE="ok"), "cost")
    assert out["month_to_date_usd"]["total"] == 13.2
    rc, out = run_ctl(env, "preflight")
    assert out["worker_cost"]["state"] == "running"
