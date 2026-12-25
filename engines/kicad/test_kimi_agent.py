"""Regression test: a call blocked for failing twice must reach the model as BLOCKED,
never as the previous tool's data. Drives the agent's real main() with fakes, so no
KiCad, Konnect or AWS is needed. Runs as a child process to keep the fakes isolated."""
import subprocess
import sys
from pathlib import Path


def test_blocked_call_is_reported_as_blocked():
    here = Path(__file__).parent
    out = subprocess.run([sys.executable, str(here / "_fake_drive.py"), str(here / "kimi_konnect_agent.py")],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert "BLOCKED_DUPLICATE_FAILURE" in out.stdout
    assert "GOOD-TOOL-DATA" not in out.stdout
