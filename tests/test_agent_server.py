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


def test_engineeringos_mcp_task_mutations_use_bound_identity(monkeypatch):
    calls = []
    monkeypatch.setattr(agent_server, "_call", lambda method, path, body=None, params=None: calls.append((method, path, body)) or "{}")
    agent_server.engineeringos_claim_task("ENG-123", 90)
    agent_server.engineeringos_heartbeat_task("ENG-123")
    agent_server.engineeringos_report_task_event("ENG-123", "event-1", "progress", {"note": "checking"})
    agent_server.engineeringos_attach_task_evidence("ENG-123", "EVD-123")
    assert calls == [
        ("POST", "/engineeringos/tasks/ENG-123/lease", {"lease_seconds": 90}),
        ("POST", "/engineeringos/tasks/ENG-123/lease", {"heartbeat": True}),
        ("POST", "/engineeringos/tasks/ENG-123/events", {"event_id": "event-1", "event_type": "progress", "payload": {"note": "checking"}}),
        ("POST", "/engineeringos/tasks/ENG-123/evidence", {"evidence_ref": "EVD-123", "role": "output"}),
    ]


def test_local_mcp_server_uses_person_issued_specialist_token(tmp_path, monkeypatch):
    monkeypatch.setenv("AERORA_DATA", str(tmp_path))
    monkeypatch.delenv("AERORA_URL", raising=False)
    monkeypatch.setenv("AERORA_TOKEN", "bound-specialist-token")
    (tmp_path / "agent.json").write_text('{"port": 8000, "token": "shared-cto-token"}', encoding="utf-8")
    seen = {}

    def request(method, url, **kwargs):
        seen.update(kwargs["headers"])
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(httpx, "request", request)
    agent_server._call("GET", "/engineeringos")
    assert seen["Authorization"] == "Bearer bound-specialist-token"
