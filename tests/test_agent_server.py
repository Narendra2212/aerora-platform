import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from aerora import agent_server


def test_agent_sees_why_it_was_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("AERORA_DATA", str(tmp_path))
    with pytest.raises(ToolError, match="not running"):
        agent_server.overview()
    (tmp_path / "agent.json").write_text('{"port": 1, "token": "t"}')
    with pytest.raises(ToolError, match="not running"):
        agent_server.overview()
    monkeypatch.setattr(httpx, "request", lambda *a, **k: httpx.Response(409, json={"error": "Only a person can do this"}))
    with pytest.raises(ToolError, match="Only a person"):
        agent_server.set_status("REQ-001", "approved")


def test_engineeringos_mcp_reads_use_persistent_api(monkeypatch):
    calls = []
    monkeypatch.setattr(agent_server, "_call", lambda method, path, body=None, params=None: calls.append((method, path)) or "{}")
    agent_server.engineeringos_status()
    agent_server.engineeringos_tasks()
    agent_server.engineeringos_task("ENG-123")
    agent_server.engineeringos_task_events("ENG-123")
    assert calls == [("GET", "/engineeringos"), ("GET", "/engineeringos/tasks"),
                     ("GET", "/engineeringos/tasks/ENG-123"), ("GET", "/engineeringos/tasks/ENG-123/events")]
