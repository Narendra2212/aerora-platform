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
