"""Worker idle auto-stop watchdog (remote/adp24_idle_watchdog.sh) with a fake `shutdown`."""
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None or shutil.which("pgrep") is None,
                                reason="needs bash + pgrep (Linux worker)")
WD = Path(__file__).resolve().parents[1] / "remote" / "adp24_idle_watchdog.sh"


def _env(t, **conf):
    (t / "bin").mkdir(exist_ok=True)
    (t / "bin" / "shutdown").write_text('#!/bin/sh\necho "$@" > "%s"\n' % (t / "shutdown_called"))
    (t / "bin" / "shutdown").chmod(0o755)
    (t / "dir").mkdir(exist_ok=True)
    c = dict(ENABLED=1, IDLE_MIN=30, MAX_UPTIME_H=72, GPU_BUSY_PCT=10, BUCKET="", DRY_RUN=0)
    c.update(conf)
    (t / "dir" / "autostop.conf").write_text("".join("%s=%s\n" % kv for kv in c.items()))
    return dict(os.environ, PATH="%s:%s" % (t / "bin", os.environ["PATH"]), ADP24_AUTOSTOP_DIR=str(t / "dir"),
                ADP24_AUTOSTOP_STATE=str(t / "state"))


def _run(env):
    return subprocess.run(["bash", str(WD)], env=env, capture_output=True, text=True, timeout=60)


def _idle_since(t, minutes):
    (t / "state").mkdir(exist_ok=True)
    (t / "state" / "last_busy").write_text(str(int(time.time()) - minutes * 60))


def test_recent_activity_does_not_stop(tmp_path):
    env = _env(tmp_path)
    _run(env)                                            # first run after boot records activity
    _idle_since(tmp_path, 10)
    _run(env)
    assert not (tmp_path / "shutdown_called").exists()


def test_idle_beyond_limit_stops(tmp_path):
    env = _env(tmp_path)
    _idle_since(tmp_path, 40)
    _run(env)
    assert "AD-P24 auto-stop: idle" in (tmp_path / "shutdown_called").read_text()
    assert "idle for 40 min" in (tmp_path / "dir" / "autostop.log").read_text()


def test_keepalive_and_dry_run_prevent_stop(tmp_path):
    env = _env(tmp_path)
    _idle_since(tmp_path, 40)
    (tmp_path / "dir" / "keepalive_until").write_text(str(int(time.time()) + 3600))
    _run(env)
    assert not (tmp_path / "shutdown_called").exists()
    (tmp_path / "dir" / "keepalive_until").write_text("0")
    _idle_since(tmp_path, 40)                                    # keepalive run reset last_busy; restore
    r = _run(dict(env, ADP24_AUTOSTOP_DRY_RUN="1"))
    assert "WOULD_STOP" in r.stdout and not (tmp_path / "shutdown_called").exists()


def test_busy_task_keeps_worker_up_until_uptime_cap(tmp_path):
    env = _env(tmp_path)
    _idle_since(tmp_path, 40)
    p = subprocess.Popen(["bash", "-c", "exec -a adp24_task.sh sleep 30"])
    try:
        time.sleep(0.3)
        _run(env)
        assert not (tmp_path / "shutdown_called").exists()            # busy -> stays up
        env = _env(tmp_path, MAX_UPTIME_H=0)                           # hard cap reached
        _run(env)
        assert "MAX_UPTIME_H=0" in (tmp_path / "shutdown_called").read_text()
    finally:
        p.kill()


def test_disabled(tmp_path):
    env = _env(tmp_path, ENABLED=0)
    _idle_since(tmp_path, 400)
    _run(env)
    assert not (tmp_path / "shutdown_called").exists()
