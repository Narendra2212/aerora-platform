"""The EngineeringOS web API, MCP tools, hook log and separate monitor: who may do what, and that nothing leaks.

SIMULATED / MOCK INTEGRATION TEST where a connector is used: it is tests/fake_mcp.py.
"""
import asyncio
import json
import re
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from aerora import agent_server
from aerora.api import create_app
from aerora.engineeringos import EngineeringSupervisor, sanitize
from aerora.hub import Hub, load_connectors
from aerora.seed import seed_if_empty
from aerora.store import RuleError, Store
from test_engineering_recovery import CAD, CTO, ME, finish, make

ROOT, BOT = Path(__file__).parents[1], {"Authorization": "Bearer agent-token"}
TASK = {"title": "Mass", "objective": "Read the mass", "accountable_agent": "fusion-cad", "human_owner": "human:owner", "baseline": {"fusion_design": "v12"},
        "contract": {"inputs": {}, "assumptions": [], "acceptance": ["kg"], "verification": "independent", "outputs": ["report"], "tool_allowlist": ["fake"], "risk": "write", "budget": {"usd": 1}, "timeout_seconds": 600, "approvals": [], "rollback": "None"}}


@pytest.fixture
def web(store, ws, fake):
    shutil.copytree(ROOT / ".claude" / "agents", ws / ".claude" / "agents")
    seed_if_empty(store)
    with TestClient(create_app(store, Hub(store, fake), "ui-token", "agent-token", 8000), base_url="http://127.0.0.1:8000") as c:
        c.get("/?t=ui-token")
        yield c


def token(web, name):
    return {"Authorization": f"Bearer {web.post(f'/api/engineeringos/agents/{name}/token', json={}).json()['token']}"}


def test_every_path_of_the_dashboard_exists_in_the_api(web):
    """A button may not be shown without a working action behind it."""
    js = (ROOT / "src/aerora/web/engineering.js").read_text(encoding="utf-8")
    used = set(re.findall(r'eos\((?:"|`)([^"`]*)(?:"|`)', js)) | {"/tasks/${id}/" + s for s in re.findall(r'step\("(\w+)"', js)} | {"/tasks/${id}/" + s for s in re.findall(r'noteStep\("[^"]+", "[^"]+", "(?:[^"\\]|\\.)*", "(\w+)"', js)}
    assert len(used) > 25
    unknown = []
    for path in used:
        url = "/api/engineeringos" + re.sub(r"\$\{[^}]*\}+", "1", path).split("?")[0]
        r = [web.request(m, url, json={}) for m in ("GET", "POST", "PATCH", "DELETE")]
        # A missing route answers 404 without an explanation or 405; a route that exists names what it did not find or needs.
        if all(x.status_code in (404, 405) and not x.headers["content-type"].startswith("application/json") for x in r):
            unknown.append(path)
    assert unknown == []
    assert web.get("/static/engineering.js").status_code == 200


def test_the_overview_shows_real_state(web):
    o = web.get("/api/engineeringos").json()
    assert o["tasks"] == [] and o["counts"]["verified"] == 0 and len(o["workflow_templates"]) == 14 and len(o["gates"]) == 9 and o["execution"]["auto_dispatch"] is False
    fleet = web.get("/api/engineeringos/fleet").json()
    assert len(fleet) == 51 and {a["status"] for a in fleet} == {"not available"} and not any(a["runtime_verified"] for a in fleet)
    fake, = [c for c in o["connectors"] if c["id"] == "fake"]
    assert fake["health"] == "not checked" and fake["last_successful_run"] is None
    got = web.post("/api/engineeringos/connectors/fake/check", json={}).json()
    assert got["state"] == "reachable" and len(got["tools"]) >= 4
    open_items = {r["item"]: r for r in web.get("/api/engineeringos/requirements").json() if not r["resolved"]}
    assert {v["value"] for v in open_items["Maximum take-off mass"]["values"]} == {"24 kg", "25 kg"} and {"cg_limits", "hil_limits"} <= set(open_items)


def test_a_person_runs_a_task_by_hand_from_start_to_verified(web, ws):
    t = web.post("/api/engineeringos/tasks", json=TASK | {"human_owner": "human:someone"}).json()
    url = f"/api/engineeringos/tasks/{t['id']}"
    assert web.post(f"{url}/manual", json={"note": "In Fusion itself"}).json()["manual"]
    started = web.post(f"{url}/events", json={"event_id": "1", "event_type": "started", "payload": {}})
    assert started.json()["accepted"] and web.get(url).json()["lease_until"] is None  # a person sends no heartbeat
    (ws / "mass.txt").write_text("1.2 kg")
    ev = web.post("/api/evidence", json={"path": "mass.txt", "title": "Mass"}).json()
    web.post(f"{url}/evidence", json={"evidence_ref": ev["ref"]})
    web.post(f"{url}/events", json={"event_id": "2", "event_type": "completed", "payload": {"result_summary": "1.2 kg", "acceptance_results": [{"criterion": "kg", "result": "pass"}], "evidence_ids": [ev["ref"]], "artifact_hashes": [ev["data"]["sha256"]]}})
    assert web.get(url).json()["status"] == "review_required"
    me = web.get("/api/meta").json()["actor"]
    own = web.post("/api/engineeringos/reviews", json={"task_id": t["id"], "reviewer": me, "note": ""})
    assert own.status_code == 409 and "somebody else" in own.text  # the person who did the work cannot review it
    review = web.post("/api/engineeringos/reviews", json={"task_id": t["id"], "reviewer": "independent-verifier", "note": ""}).json()
    done = web.post(f"/api/engineeringos/reviews/{review['id']}/decide", json={"result": "verified", "evidence": [ev["ref"]], "note": "Checked"}, headers=token(web, "independent-verifier"))
    assert done.status_code == 200 and web.get(url).json()["status"] == "verified"
    kinds = [e["event_type"] for e in web.get(f"/api/engineeringos/timeline?task={t['id']}&type=completed,verification_completed").json()]
    assert sorted(kinds) == ["completed", "verification_completed"]


def test_agents_cannot_use_the_actions_of_people(web):
    t = web.post("/api/engineeringos/tasks", json=TASK).json()
    cto, cad = token(web, "aerora-cto"), token(web, "fusion-cad")
    base = "/api/engineeringos"
    refused = [("/supervisor/control", {"action": "stop"}), ("/execution/settings", {"auto_dispatch": True}), ("/agents/fusion-cad/token", {}), ("/requirements/resolve", {"item": "Maximum take-off mass", "value": "25 kg", "decision_ref": "DEC-001"}),
               ("/sources", {"name": "fusion_design", "revision": "v99"}), (f"/tasks/{t['id']}/reconcile", {"outcome": "no_effect"}), (f"/tasks/{t['id']}/manual", {"note": "x"}), (f"/tasks/{t['id']}/rebaseline", {"baseline": {"fusion_design": "v13"}}), ("/cto", {"text": "go"})]
    for who in (cto, cad, BOT):
        for path, body in refused:
            r = web.post(base + path, json=body, headers=who)
            assert r.status_code in (403, 409), (path, r.status_code, r.text)
    for who in (cad, BOT):
        assert web.post(f"{base}/tasks", json=TASK, headers=who).status_code in (403, 409)
    assert web.get(f"{base}/supervisor").json()["wanted"] == "running"
    # The name in a header is only a label. It never gives the identity of a registered agent.
    spoof = web.post(f"{base}/tasks/{t['id']}/lease", json={}, headers=BOT | {"X-Agent": "fusion-cad"})
    assert spoof.status_code in (403, 409) and web.get(f"{base}/tasks/{t['id']}").json()["status"] == "queued"
    assert web.post(f"{base}/tasks/{t['id']}/lease", json={}, headers=cad).status_code == 200
    run = web.post("/api/runs", json={"connector": "fake", "tool": "change", "args": {"size": 1}, "reason": "Try it", "task_id": t["id"]}, headers=cad).json()
    assert run["status"] == "pending" and run["requested_by"] == CAD
    for who in (cto, cad, BOT):
        assert web.post(f"/api/runs/{run['id']}/decide", json={"approve": True}, headers=who).status_code == 403
    for row in web.get(f"{base}/agents/tokens").json():
        r = web.request("DELETE", f"{base}/agents/tokens/{row['token_id']}", json={})
        assert r.status_code == 200, r.text
    web.cookies.clear()
    assert {web.get(f"{base}/tasks", headers=who).status_code for who in (cto, cad)} == {401}


def test_secrets_stay_out_of_events_and_views(web, store):
    t = web.post("/api/engineeringos/tasks", json=TASK).json()
    cad = token(web, "fusion-cad")
    web.post(f"/api/engineeringos/tasks/{t['id']}/lease", json={}, headers=cad)
    secret = "sk-ant-" + "a" * 40
    web.post(f"/api/engineeringos/tasks/{t['id']}/events", json={"event_id": "s", "event_type": "progress", "payload": {"note": f"I used {secret}", "api_key": "hunter2hunter2", "nested": [{"password": "correct horse"}]}}, headers=cad)
    text = web.get(f"/api/engineeringos/tasks/{t['id']}").text + web.get("/api/engineeringos/timeline").text + json.dumps(store.rows("SELECT * FROM engineering_events"))
    assert not any(s in text for s in (secret, "hunter2hunter2", "correct horse")) and "progress" in text
    assert cad["Authorization"].split()[1] not in json.dumps(store.rows("SELECT * FROM engineering_agent_tokens"))
    assert sanitize({"note": "the keyboard is fine"}) == {"note": "the keyboard is fine"}


def test_a_requirement_is_settled_only_with_a_decision_record(store):
    seed_if_empty(store)
    sv = EngineeringSupervisor(store)
    g = sv.governance
    tid = make(sv, requires=["Maximum take-off mass"])
    sv.tick()
    assert sv.get(tid)["status"] == "waiting_for_input" and "Maximum take-off mass" in sv.get(tid)["blocked_reason"]
    d = store.create(ME, "decision", "Which mass counts", data={"choice": "25 kg"})
    with pytest.raises(RuleError, match="status decided"):
        g.resolve(ME, "Maximum take-off mass", "25 kg", d["ref"])
    with pytest.raises(RuleError, match="Only a person"):
        g.resolve(CTO, "Maximum take-off mass", "25 kg", d["ref"])
    with pytest.raises(RuleError, match="recorded values"):
        g.resolve(ME, "Maximum take-off mass", "26 kg", d["ref"])
    with pytest.raises(RuleError, match="does not exist yet"):
        g.resolve(ME, "cg_limits", "1", d["ref"])
    store.set_status(ME, d["ref"], "decided")
    g.resolve(ME, "Maximum take-off mass", "25 kg", d["ref"])
    sv.tick()
    assert sv.get(tid)["status"] == "queued" and all(len(r["values"]) for r in g.requirements() if r["item"] == "Maximum take-off mass")


def test_connector_state_says_only_what_was_seen(store, ws, tmp_path, fake):
    cfg = load_connectors(ws, tmp_path)
    assert all(not cfg[c]["enabled"] for c in ("ros2", "gazebo", "airflow", "structures"))
    gone = {"gone": fake["fake"] | {"label": "Gone", "command": "no-such-program-here"}, "unset": fake["fake"] | {"label": "Unset", "args": ["%AERORA_NO_SUCH_VARIABLE%\\x.exe"]}}
    hub = Hub(store, fake | gone)
    sv = EngineeringSupervisor(store, connectors=hub.known)
    state = {c["id"]: c for c in sv.governance.connectors(hub)}
    assert state["gone"]["health"] == "not ready" and "no-such-program-here" in state["gone"]["health_error"] and "AERORA_NO_SUCH_VARIABLE" in state["unset"]["health_error"]
    for cid, why in (("gone", "Program not found"), ("unset", "environment variable is not set"), ("fake", None)):
        tid = make(sv, f"Use {cid}", tool_allowlist=["fusion"])
        t = sv.get(tid)
        t["contract"]["tool_allowlist"] = [cid]
        store.db.execute("UPDATE engineering_tasks SET contract=? WHERE id=?", (json.dumps(t["contract"]), tid))
        sv.tick()
        t = sv.get(tid)
        assert (t["status"] == "blocked" and why in t["blocked_reason"]) if why else t["status"] == "queued"


def test_the_hook_log_is_read_once_and_never_counts_as_a_result(store, ws):
    script = ws / "scripts" / "engineering_agent_monitor.py"
    script.parent.mkdir()
    shutil.copy(ROOT / "scripts" / script.name, script)

    def hook(**e):
        subprocess.run([sys.executable, script], input=json.dumps(e), text=True, check=True, cwd=ws.parent)
    sv = EngineeringSupervisor(store)
    hook(hook_event_name="SubagentStart", session_id="s", agent_id="a", agent_type="fusion-cad", transcript_path="/secret/path", prompt="private words")
    hook(hook_event_name="SubagentStop", session_id="s", agent_id="a", agent_type="fusion-cad", last_assistant_message="private words")
    log = ws / ".aerora" / "engineering-agent-events.jsonl"
    assert "private words" not in log.read_text() and "/secret/path" not in log.read_text()
    with log.open("a") as f:
        f.write("not json\n{\"event\": \"SubagentStart\"")  # a broken line, and one that is still being written
    assert sv.monitor.ingest_hooks() == 2 and sv.monitor.ingest_hooks() == 0
    with log.open("a") as f:
        f.write(f', "event_id": "x", "agent_type": "kicad-layout", "timestamp_utc": "{datetime.now(UTC).isoformat()}"}}\n')
    assert EngineeringSupervisor(store).monitor.ingest_hooks() == 1  # also after a restart
    copy = log.read_text()
    log.write_text("")
    sv.monitor.ingest_hooks()
    log.write_text(copy)
    assert sv.monitor.ingest_hooks() == 0  # the same lines again are not new events
    assert {e["event_type"] for e in sv.monitor.timeline(agent="fusion-cad")} and not store.rows("SELECT * FROM engineering_tasks WHERE status='verified'")


def test_the_separate_monitor_process_works_on_the_same_database(ws, tmp_path):
    db = tmp_path / "apart.db"
    store = Store(db, ws)
    sv = EngineeringSupervisor(store)
    first = make(sv, "First", tool_allowlist=[])
    second = make(sv, "Second", deps=[first], tool_allowlist=[])
    finish(sv, store, first)
    p = subprocess.Popen([sys.executable, "-m", "aerora.engineeringos_daemon", "--workspace", str(ws), "--db", str(db), "--poll-seconds", "1"], stdout=subprocess.PIPE, text=True)
    try:
        end = time.time() + 15
        while (sv.status()["state"] != "running" or sv.get(second)["status"] != "queued") and time.time() < end:
            time.sleep(0.1)
        assert sv.get(second)["status"] == "queued" and sv.status()["host"] == "daemon" and sv.status()["state"] == "running"

        async def other():
            return await EngineeringSupervisor(store).start()
        assert not asyncio.run(other())  # two monitors never work at the same time
    finally:
        p.kill()
        p.wait()


def test_mcp_tools_send_what_the_api_expects(web, monkeypatch):
    """Each MCP tool runs against the real API with a real specialist token."""
    who = {"h": {}}

    def call(method, path, body=None, params=None):
        r = web.request(method, f"/api{path}" if not path.startswith("/api") else path, json=body, params=params, headers=who["h"])
        if r.status_code >= 400:
            raise RuleError(r.json()["error"])
        return r.text
    monkeypatch.setattr(agent_server, "_call", call)
    cto, cad, ver = (token(web, n) for n in ("aerora-cto", "fusion-cad", "independent-verifier"))
    who["h"] = cto
    t = json.loads(agent_server.engineeringos_create_task("Mass", "Read the mass", "fusion-cad", "human:owner", {"fusion_design": "v12"}, TASK["contract"] | {"budget": {"usd": 0}, "tool_allowlist": ["fusion"]}))
    assert t["created_by"] == CTO and "fusion" in agent_server.engineeringos_impact("fusion_design") or t["id"] in agent_server.engineeringos_impact("fusion_design")
    assert json.loads(agent_server.engineeringos_report())["counts"]["queued"] == 1
    agent_server.engineeringos_steer_task(t["id"], "pause", "Wait")
    assert json.loads(agent_server.engineeringos_steer_task(t["id"], "resume", "Go on"))["status"] == "queued"
    with pytest.raises(RuleError):
        agent_server.engineeringos_claim_task(t["id"])  # the CTO does not do the work itself
    who["h"] = cad
    agent_server.engineeringos_claim_task(t["id"])
    agent_server.engineeringos_heartbeat_task(t["id"])
    with pytest.raises(RuleError):
        agent_server.engineeringos_create_task("More", "More", "fusion-cad", "human:owner", {"x": "1"}, TASK["contract"])
    agent_server.engineeringos_report_task_event(t["id"], "c1", "completed", {"result_summary": "1.2 kg"})
    who["h"] = cto
    agent_server.engineeringos_assign_review(t["id"], "independent-verifier", "Check")
    review = next(r for r in json.loads(agent_server.engineeringos_reviews()) if r["task_id"] == t["id"])
    with pytest.raises(RuleError):
        agent_server.engineeringos_submit_review(review["id"], "insufficient_evidence", [], "No file")
    who["h"] = ver
    agent_server.engineeringos_submit_review(review["id"], "insufficient_evidence", [], "No file")
    who["h"] = cto
    assert json.loads(agent_server.engineeringos_recommend_release("cad-approval", [t["id"]], "Not ready"))["status"] == "awaiting_decision"
