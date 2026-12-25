import json
import shutil
import sys
from pathlib import Path

import pytest

from aerora.store import Store

ROOT = Path(__file__).parents[1]


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    shutil.copytree(ROOT / "config", root / "config")
    (root / "hardware").mkdir()
    (root / "log.csv").write_text("thrust,60\n")
    return root


@pytest.fixture
def store(ws, tmp_path):
    return Store(tmp_path / "t.db", ws)


@pytest.fixture
def fake(tmp_path):
    return {"fake": {"label": "Fake", "command": sys.executable, "timeout": 10,
                     "args": [str(Path(__file__).parent / "fake_mcp.py"), str(tmp_path / "calls")],
                     "policy": {"read": ["get_*"], "critical": ["erase", "crash"]}}}
