import smtplib
import ssl
import time

import httpx
import pytest
from starlette.testclient import TestClient

from aerora.alerts import Alerts
from aerora.api import create_app
from aerora.hub import Hub
from aerora.services import Services
from aerora.store import RuleError
from aerora.team import certificate

ME = "human:me"
GOOD = "a long password 1"


@pytest.fixture
def net(store, fake):
    sv = Services(store, Hub(store, fake))
    for name, role in (("vera", "viewer"), ("eng", "engineer"), ("app", "approver"), ("adm", "admin")):
        sv.team.save(ME, name, role, GOOD)
    app = create_app(store, sv.hub, "", "", 8443, sv, ["plant", "10.0.0.5"])

    def client(name=None):
        c = TestClient(app, base_url="https://plant:8443")
        if name:
            assert c.post("/api/sign-in", json={"name": name, "password": GOOD}).status_code == 200
        return c
    return sv, client


def test_empty_tokens_and_wrong_hosts_get_nothing(net):
    sv, client = net
    c = client()
    assert c.get("/").status_code == 200 and c.get("/api/overview").json()["sign_in"]
    assert c.get("/?t=").status_code == 200 and c.get("/api/meta").status_code == 401
    assert c.get("/api/meta", headers={"Authorization": "Bearer "}).status_code == 401
    assert c.get("/api/meta", headers={"Host": "evil.example"}).status_code == 403
    assert c.post("/api/sign-in", json={"name": "x", "password": "y" * 5000}).status_code == 413


def test_each_role_can_do_only_its_part(net, store):
    sv, client = net
    viewer, engineer, approver, admin = map(client, ("vera", "eng", "app", "adm"))
    new = {"kind": "requirement", "title": "R"}
    assert viewer.get("/api/items").status_code == 200 and viewer.post("/api/items", json=new).status_code == 403
    assert viewer.get("/api/connectors/fake/tools").status_code == 409
    ref = engineer.post("/api/items", json=new).json()["ref"]
    assert engineer.post(f"/api/items/{ref}/status", json={"status": "approved"}).status_code == 409
    run = engineer.post("/api/runs", json={"connector": "fake", "tool": "change", "args": {"size": 1}}).json()
    assert run["requested_by"] == "member:eng"
    assert engineer.post(f"/api/runs/{run['id']}/decide", json={"approve": True}).status_code == 403
    assert approver.post(f"/api/runs/{run['id']}/decide", json={"approve": False}).json()["decided_by"] == "human:app"
    assert approver.post(f"/api/items/{ref}/status", json={"status": "approved"}).status_code == 200
    for path in ("team", "alerts"):
        assert approver.get(f"/api/{path}").status_code == 403 and admin.get(f"/api/{path}").status_code == 200
    assert "password" not in str(admin.get("/api/team").json()["people"])
    assert admin.post("/api/items", json=new, headers={"Origin": "https://evil.example"}).status_code == 403


def test_agent_token_never_approves_and_sessions_end(net):
    sv, client = net
    admin, bot = client("adm"), client()
    bot.headers["Authorization"] = "Bearer " + admin.post("/api/team/adm/token", json={}).json()["token"]
    run = bot.post("/api/runs", json={"connector": "fake", "tool": "change", "args": {"size": 1}}).json()
    assert run["requested_by"] == "agent:adm/claude" and bot.post(f"/api/runs/{run['id']}/decide", json={"approve": True}).status_code == 403
    assert bot.get("/api/team").status_code == 403
    sv.team.save(ME, "adm", "admin", GOOD + "2")
    assert admin.get("/api/meta").status_code == 401
    sv.team.remove(ME, "adm")
    assert bot.get("/api/meta").status_code == 401


def test_guessing_passwords_is_stopped(net):
    sv, client = net
    c = client()
    answers = [c.post("/api/sign-in", json={"name": "adm", "password": "wrong"}).json()["error"] for _ in range(6)]
    assert "wrong" in answers[4] and "Too many" in answers[5]
    assert c.post("/api/sign-in", json={"name": "adm", "password": GOOD}).status_code == 409


def test_files_stay_in_their_folders(net, ws):
    sv, client = net
    c = client("eng")
    up = c.post("/api/upload?name=../../a b.csv", content=b"MPN,Stock\n").json()["path"]
    assert up.startswith("reports/uploads/") and (ws / up).read_bytes() == b"MPN,Stock\n" and c.get("/api/files", params={"path": up}).content == b"MPN,Stock\n"
    assert c.post("/api/upload?name=a.exe", content=b"x").status_code == 409
    for path in ("config/connectors.json", "../t.db", "reports/../config/repos.json"):
        assert c.get("/api/files", params={"path": path}).status_code == 409


def test_certificate_is_reused_and_covers_the_names(tmp_path):
    cert, key, mark = certificate(tmp_path, ["plant", "10.0.0.5"])
    assert certificate(tmp_path, ["plant"])[2] == mark and certificate(tmp_path, ["other"])[2] != mark
    ssl.create_default_context(cafile=str(cert)).load_cert_chain(cert, key)


def test_alerts_are_off_by_default_and_hold_no_details(store, monkeypatch):
    sent = []

    class Answer:
        raise_for_status = staticmethod(lambda: None)
    monkeypatch.setattr(httpx, "post", lambda url, **k: sent.append((url, k["content"].decode())) or Answer)
    a = Alerts(store)
    run = {"id": 7, "risk": "critical", "connector": "fusion", "tool": "secret_tool", "args": {"x": "secret"}, "requested_by": "agent:claude"}
    a.on_run("approval", run)
    assert not sent and a._thread is None
    with pytest.raises(RuleError, match="Only a person"):
        a.save("agent:claude", {"phone": True})
    topic = a.save(ME, {"phone": True})["ntfy_topic"]
    a.on_run("failed", run)
    a.on_run("failed", run | {"requested_by": "workflow:run-3"})
    time.sleep(0.5)
    assert len(sent) == 1 and topic in sent[0][0] and "secret" not in sent[0][1]
    monkeypatch.setenv("AERORA_SMTP_PASSWORD", "pw")
    monkeypatch.setattr(smtplib, "SMTP_SSL", lambda *a, **k: (_ for _ in ()).throw(OSError("no route")))
    a.save(ME, {"email": True, "email_to": "a@example.com", "smtp_host": "h", "smtp_user": "b@example.com"})
    with pytest.raises(RuntimeError, match="no route"):
        a.deliver("default", "x")
    assert len(sent) == 2  # the phone alert still went out
