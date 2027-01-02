import pytest
from starlette.testclient import TestClient

from aerora.api import create_app
from aerora.hub import Hub
from aerora.seed import seed_if_empty

BOT = {"Authorization": "Bearer agent-token"}


@pytest.fixture
def app(store, fake):
    seed_if_empty(store)
    return create_app(store, Hub(store, fake), "ui-token", "agent-token", 8000)


def test_sign_in_and_roles(app):
    with TestClient(app, base_url="http://127.0.0.1:8000") as c:
        assert c.get("/").status_code == c.get("/api/overview").status_code == 401
        assert c.get("/?t=wrong").status_code == 403
        run = c.post("/api/runs", headers=BOT, json={"connector": "fake", "tool": "change", "args": {"size": 1}}).json()
        assert run["status"] == "pending" and run["requested_by"] == "agent:claude"
        url = f"/api/runs/{run['id']}/decide"
        assert c.post(url, headers=BOT, json={"approve": True}).status_code == 403
        assert c.post("/api/boards/fabricate", headers=BOT, json={"path": "x"}).status_code == 403
        assert c.post("/api/items/REQ-001/status", headers=BOT, json={"status": "approved"}).status_code == 409
        assert c.get("/?t=ui-token").status_code == 200  # signs the window in
        assert c.post(url, json={"approve": True}, headers={"Origin": "http://evil.example"}).status_code == 403
        assert c.post("/api/team", headers=BOT, json={"name": "x", "role": "admin", "password": "123456789012"}).status_code == 403
        assert c.post(url, headers=BOT, json={"approve": True}).status_code == 403  # the agent token wins over a cookie
        assert c.post(url, json={"approve": False}).json()["status"] == "rejected"
        assert c.get("/api/overview", headers={"Host": "evil.example"}).status_code == 403
        assert c.get("/static/..%2fapi.py").status_code == 404


def test_every_page_has_data(app):
    with TestClient(app, base_url="http://127.0.0.1:8000") as c:
        c.get("/?t=ui-token")
        o = c.get("/api/overview").json()
        assert o["issues"][0]["data"]["severity"] == "critical" and o["audit_broken_at"] is None and len(o["dgca"]) == 14
        for path in ("meta", "items?kind=task", "items/ISS-001", "connectors", "runs", "boards", "dgca", "repos", "audit", "automation", "weight", "bom", "progress", "alerts", "team",
                     "design", "analysis", "bench", "purchasing", "production", "fleet", "builds", "security", "agents", "tools"):
            assert c.get(f"/api/{path}").status_code == 200, path
        assert c.get("/api/items/NO-1").status_code == 404
        assert c.post("/api/items", json={"kind": "task"}).status_code == 404
        assert c.post("/api/items", json=[1]).status_code == 400


def test_engineeringos_registry_and_workflow_api(app, store):
    with TestClient(app, base_url="http://127.0.0.1:8000") as c:
        c.get("/?t=ui-token")
        overview = c.get("/api/engineeringos").json()
        assert {connector["id"] for connector in overview["connectors"]} == {"fake", "aerora"}
        assert all("state" in connector and "tools" in connector for connector in overview["connectors"])
        registry = c.get("/api/engineeringos/agents").json()
        assert registry["agent_count"] == 51 and len(registry["in_app_roles"]) == 6
        templates = c.get("/api/engineeringos/workflow-templates").json()
        template = templates[0]
        payload = {"template_id": template["id"], "human_owner": "human:test", "baseline": {"commit": "abc123"},
                   "inputs": {name: f"fixture-{name}" for name in template["required_inputs"]}}
        response = c.post("/api/engineeringos/workflows", json=payload)
        assert response.status_code == 200
        run = response.json()
        assert len(run["task_ids"]) == len(template["steps"])
        assert c.post(f"/api/engineeringos/workflows/{run['id']}/execute", headers=BOT, json={}).status_code == 403
        execute = c.post(f"/api/engineeringos/workflows/{run['id']}/execute", json={})
        assert execute.status_code == 409 and "Turn on Aerora Agents" in execute.json()["error"]
        evidence = store.add_evidence("human:test", "log.csv", "Workflow source evidence")
        task_id = run["task_ids"][0]
        attached = c.post(f"/api/engineeringos/tasks/{task_id}/evidence", json={"evidence_ref": evidence["ref"]})
        assert attached.status_code == 200
        assert c.get(f"/api/engineeringos/tasks/{task_id}").json()["evidence"][0]["evidence_ref"] == evidence["ref"]
        posted_event = c.post(f"/api/engineeringos/tasks/{task_id}/events", json={"event_id": "api-event-1", "event_type": "progress", "payload": {"note": "source inspected"}})
        assert posted_event.status_code == 200
        assert c.get(f"/api/engineeringos/tasks/{task_id}/events").json()[0]["event_id"] == "api-event-1"
        assert c.get("/api/engineeringos/workflows/" + run["id"]).json()["id"] == run["id"]


def test_specialist_token_binds_task_mutations_and_can_be_revoked(app, store):
    with TestClient(app, base_url="http://127.0.0.1:8000") as c:
        c.get("/?t=ui-token")
        template = c.get("/api/engineeringos/workflow-templates").json()[0]
        response = c.post("/api/engineeringos/workflows", json={
            "template_id": template["id"], "human_owner": "human:test", "baseline": {"design": "rev-1"},
            "inputs": {name: f"fixture-{name}" for name in template["required_inputs"]},
        })
        assert response.status_code == 200
        task_id = response.json()["task_ids"][0]
        task = store.rows("SELECT id,accountable_agent FROM engineering_tasks WHERE id=?", task_id)[0]
        issued = c.post(f"/api/engineeringos/agents/{task['accountable_agent']}/token", json={})
        assert issued.status_code == 200
        token = issued.json()["token"]
        token_id = issued.json()["token_id"]
        assert token not in str(c.get("/api/engineeringos/agents/tokens").json())

        spoofed = c.post(f"/api/engineeringos/tasks/{task['id']}/lease", headers=BOT, json={"agent": task["accountable_agent"]})
        assert spoofed.status_code == 409
        claimed = c.post(f"/api/engineeringos/tasks/{task['id']}/lease", headers={"Authorization": f"Bearer {token}", "X-Agent": "attacker"}, json={})
        assert claimed.status_code == 200 and claimed.json()["lease_owner"] == task["accountable_agent"]

        revoked = c.request("DELETE", f"/api/engineeringos/agents/tokens/{token_id}", json={})
        assert revoked.status_code == 200
        denied = c.post(f"/api/engineeringos/tasks/{task['id']}/lease", headers={"Authorization": f"Bearer {token}"}, json={})
        assert denied.status_code == 409
