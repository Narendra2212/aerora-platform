"""Purchasing, production, fleet, code builds, software security and adding tools."""
import asyncio
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from aerora import fleet, gates, production
from aerora.hub import Hub, load_connectors
from aerora.security import read_file
from aerora.services import Services
from aerora.store import RuleError
from test_workflows import ME, finish, setup

SECOND = "human:second"


# ---- purchasing ----

@pytest.fixture
def parts(store):
    a = store.create(ME, "part", "Regulator", data={"manufacturer": "TI", "mpn": "LM5164DDAR", "quantity": 2, "unit_cost_inr": 100})["ref"]
    b = store.create(ME, "part", "No number", data={"quantity": 1})["ref"]
    sup = store.create(ME, "supplier", "Mouser")["ref"]
    return a, b, sup


def rupees(ws):
    p = ws / "config" / "purchasing.json"
    p.write_text(json.dumps(json.loads(p.read_text()) | {"rates_to_inr": {"INR": 1, "USD": 80}, "rates_date": f"{dt.date.today()}"}))


def raw(price, stock, who="mouser", **more):
    return {"distributor": who, "distributor_part_number": "x", "identity": {"manufacturer": "Texas Instruments", "manufacturer_part_number": "LM5164DDAR"}, "unit_price": price, "currency": "USD",
            "quantity_available": stock, "minimum_order_quantity": 1, "purchasable_quantity": 10, "lifecycle": "Active"} | more


def test_live_prices_pick_a_real_offer(store, ws, parts):
    rupees(ws)
    offers = {"digikey": {"results": [raw(1.0, 0, "digikey")]}, "mouser": {"results": [raw(2.5, 500)]}}
    _, hub = setup(store, suppliers=lambda t, a: {"sources": offers})
    run = asyncio.run(finish(hub, "update_live_prices", {"aircraft": 5}))
    assert run["status"] == "done", run["result"]
    d = store.get(parts[0])["data"]
    assert d["offer"]["distributor"] == "mouser" and d["unit_cost_inr"] == 200  # the cheaper offer has no stock
    assert hub.connectors["suppliers"].calls[0][1]["request"]["items"][0]["quantity"] == 10
    offers["mouser"]["results"] = [raw(2.5, 500, lifecycle="Obsolete")]
    asyncio.run(finish(hub, "update_live_prices"))
    assert "obsolete" in store.items("issue")[0]["title"]


def test_no_rate_means_no_rupee_price(store, parts):
    _, hub = setup(store, suppliers=lambda t, a: {"sources": {"mouser": {"results": [raw(2.5, 500)]}}})
    run = asyncio.run(finish(hub, "update_live_prices"))
    assert run["status"] == "done" and parts[0] in run["result"].split("no_rupee_price")[1]
    assert store.get(parts[0])["data"]["unit_cost_inr"] == 100


def test_order_to_stock(store, parts):
    sv, _ = setup(store)
    a, _, sup = parts
    p = sv.purchasing
    assert next(s for s in p.shortages(3) if s["ref"] == a)["buy"] == 6
    po = p.order(ME, sup, [{"part": a, "quantity": 6}])["ref"]
    assert store.get(po)["data"]["total_inr"] == 600
    with pytest.raises(RuleError, match="approved supplier"):
        store.set_status(ME, po, "approved")
    store.set_status(ME, sup, "approved")
    with pytest.raises(RuleError, match="must be approved"):
        store.set_status(ME, po, "ordered")
    store.set_status(ME, po, "approved")
    store.set_status(ME, po, "ordered")
    assert not [s for s in p.shortages(3) if s["ref"] == a]
    with pytest.raises(RuleError, match="only 6"):
        p.receive(ME, po, {a: 7})
    ins, = p.receive(ME, po, {a: 4})["inspections"]
    assert store.get(po)["status"] == "part_received" and "on_hand" not in store.get(a)["data"]
    store.update(ME, ins, data={"accepted_quantity": 3, "inspector": "me", "result": "one bent pin"})
    store.set_status(ME, ins, "passed")
    assert store.get(a)["data"]["on_hand"] == 3 and store.items("defect")[0]["data"]["quantity"] == 1
    assert p.close_short(ME, po)["status"] == "received"
    with pytest.raises(RuleError, match="only 3"):
        p.take(ME, a, -4, "build")
    assert p.take(ME, a, -2, "build")["data"]["on_hand"] == 1
    files = p.document(ME, po)["files"]
    assert {Path(f).suffix for f in files} >= {".pdf", ".docx"} and all((store.workspace / f).stat().st_size for f in files)


def test_system_fields_cannot_be_typed(store, parts):
    with pytest.raises(RuleError):
        store.update(ME, parts[0], data={"on_hand": 99})


# ---- production ----

def test_work_order_is_signed_in_order(store):
    win = store.create(ME, "work_instruction", "Fit the arm", "1. Fit the arm\n2. Check it [second person]\n3. Torque [measure]", {"revision": "A"})["ref"]
    with pytest.raises(RuleError, match="not an approved"):
        production.start(store, ME, win)
    store.set_status(ME, win, "approved")
    wo = production.start(store, ME, win)["ref"]
    with pytest.raises(RuleError, match="Only a person"):
        production.sign(store, "agent:claude", wo, 1)
    with pytest.raises(RuleError, match="Step 1 is next"):
        production.sign(store, ME, wo, 2)
    production.sign(store, ME, wo, 1)
    with pytest.raises(RuleError, match="second person"):
        production.sign(store, ME, wo, 2)
    production.sign(store, SECOND, wo, 2)
    old = store.create(ME, "instrument", "Wrench", data={"serial_number": "W", "calibration_due": "2020-01-01"})["ref"]
    with pytest.raises(RuleError, match="calibration ended"):
        production.sign(store, ME, wo, 3, "5 Nm", old)
    with pytest.raises(RuleError, match="not signed"):
        store.set_status(ME, wo, "complete")
    store.update(ME, old, data={"calibration_due": "2999-01-01"})
    production.sign(store, ME, wo, 3, "5 Nm", old)
    assert store.set_status(ME, wo, "complete")["status"] == "complete"


# ---- fleet ----

@pytest.fixture
def craft(store):
    ref = store.create(ME, "aircraft", "V1", data={"serial_number": "V1"})["ref"]
    store.db.execute("UPDATE items SET status='in_service' WHERE ref=?", (ref,))
    return ref


def test_hours_make_maintenance_due_once(store, craft):
    bat = store.create(ME, "battery", "Pack", data={"serial_number": "P", "cycles_before": 9, "max_cycles": 10})["ref"]
    store.create(ME, "flight", "Test", data={"aircraft": craft, "battery": bat, "duration_min": 660, "date": f"{dt.date.today()}"})
    a, = fleet.overview(store)["aircraft"]
    assert a["hours"] == 11 and [s["state"] for s in a["schedule"] if s["name"].startswith("Propeller")] == ["due"]
    assert "10 cycles, limit 10" in fleet.overview(store)["batteries"][0]["problems"]
    made, = fleet.plan(store, "system:fleet")["opened"]
    assert not fleet.plan(store, "system:fleet")["opened"] and gates.open_work(store, craft)
    with pytest.raises(RuleError, match="Only a person"):
        fleet.finish(store, "agent:claude", made, {})
    done = fleet.finish(store, ME, made, {"work_done": "checked", "done_by": "me"})
    assert done["data"]["hours_at_work"] == 11
    assert fleet.overview(store)["aircraft"][0]["schedule"][0]["state"] == "ok"


# ---- builds ----

def repo(ws, *steps, files=None):
    path = ws.parent / "code"
    path.mkdir()
    for name, text in (files or {"a.txt": "x"}).items():
        (path / name).write_text(text)
    for args in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"]):
        subprocess.run(["git", *args], cwd=path, check=True)
    (ws / "config" / "repos.json").write_text(json.dumps([{"name": "Code", "path": "../code", "area": "gcs", "commands": {"test": {"label": "Test", "timeout_min": 0.02, "steps": [list(s) for s in steps]}}}]))
    return path


def test_build_keeps_a_log_and_reports_a_failure(store, ws, monkeypatch):
    monkeypatch.setenv("MY_SECRET_KEY", "hidden")
    path = repo(ws, ["${python}", "-c", "import os,sys; print(os.environ.get('MY_SECRET_KEY')); sys.exit(os.path.exists('bad'))"])
    sv, hub = setup(store)
    run = asyncio.run(finish(hub, "build_code", {"repository": "Code", "command": "test"}))
    assert run["status"] == "done", run["result"]
    last = sv.builder.last()["Code|test"]
    assert last["passed"] and not last["local_changes"] and "hidden" not in (ws / last["log"]).read_text()
    (path / "bad").write_text("")
    run = asyncio.run(finish(hub, "build_code", {"repository": "Code", "command": "test"}))
    assert run["status"] == "failed" and "code 1" in run["result"] and store.items("issue")[0]["data"]["area"] == "gcs"
    assert sv.builder.last()["Code|test"]["local_changes"]


def test_a_build_that_hangs_is_ended(store, ws):
    repo(ws, ["${python}", "-c", "import time; time.sleep(60)"])
    _, hub = setup(store)
    assert "a timeout" in asyncio.run(finish(hub, "build_code", {"repository": "Code", "command": "test"}))["result"]


# ---- software security ----

def test_lock_files_are_read():
    assert read_file("requirements.txt", "httpx==1.0  # x\nfoo>=2\n-r other\n")[0] == {"type": "pypi", "name": "httpx", "version": "1.0", "from": "requirements.txt"}
    npm = read_file("package-lock.json", json.dumps({"packages": {"": {}, "node_modules/@a/b": {"version": "1.2.3", "license": "MIT"}}}))
    assert npm[0]["name"] == "@a/b" and npm[0]["licence"] == "MIT"
    cm = read_file("CMakeLists.txt", "CPMAddPackage(\n  NAME expat\n  GITHUB_REPOSITORY libexpat/libexpat\n  GIT_TAG main\n)\n")
    assert cm[0]["name"] == "libexpat/libexpat" and cm[0]["moving"]


def test_component_lists_and_vulnerabilities(store, ws):
    repo(ws, files={"requirements.txt": "badlib==1.0\naerora-private==1\n"})
    sv, hub = setup(store)
    p = next(p for p in sv.security.build_sbom(ME)["products"] if p["product"] == "Code")
    bom = json.loads((ws / p["file"]).read_text())
    assert bom["bomFormat"] == "CycloneDX" and p["components"] == 2
    sent = []

    def osv(req):
        q = json.loads(req.content)["queries"]
        sent.extend(q)
        return httpx.Response(200, json={"results": [{"vulns": [{"id": "OSV-1"}]} if x["package"]["name"] == "badlib" else {} for x in q]})
    sv.security.http = lambda: httpx.AsyncClient(transport=httpx.MockTransport(osv))
    run = asyncio.run(finish(hub, "check_vulnerabilities"))
    assert run["status"] == "done", run["result"]
    assert "aerora-private" not in json.dumps(sent) and any("badlib 1.0" in i["title"] for i in store.items("issue"))


def signed(store, ws, tmp_path):
    hub = Hub(store, {})
    sv = Services(store, hub, tmp_path)
    (ws / "fw.elf").write_bytes(b"\x7fELF")
    ev = store.add_evidence(ME, "fw.elf", "Firmware")
    rel = store.create(ME, "release", "R1", data={"version": "1", "area": "firmware"}, links=[ev["ref"]])["ref"]
    store.db.execute("UPDATE items SET status='released' WHERE ref=?", (rel,))
    run = asyncio.run(finish(hub, "sign_release", {"release": rel}))
    assert run["status"] == "done", run["result"]
    return sv, rel, ev


def test_signed_release(store, ws, tmp_path):
    sv, rel, ev = signed(store, ws, tmp_path)
    assert sv.security.verify(rel)["valid"]
    sv.security.require_signed(rel, ev["data"]["sha256"])
    with pytest.raises(RuleError, match="not part of"):
        sv.security.require_signed(rel, "0" * 64)
    manifest = ws / "reports" / "releases" / rel / "manifest.json"
    body = manifest.read_bytes()
    manifest.write_bytes(body.replace(b'"version": "1"', b'"version": "2"'))
    with pytest.raises(RuleError, match="signature"):
        sv.security.verify(rel)
    manifest.write_bytes(body)
    (ws / "fw.elf").write_bytes(b"changed")
    assert not sv.security.verify(rel)["valid"]
    if sys.platform != "win32":
        assert (tmp_path / "release-signing.key").stat().st_mode & 0o77 == 0


# ---- adding tools ----

def test_add_a_tool_and_its_rules(store, ws, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    server = {"id": "extra", "label": "Extra", "command": sys.executable, "args": [str(Path(__file__).parent / "fake_mcp.py"), str(tmp_path / "calls")]}

    async def go():
        hub = Hub(store, load_connectors(ws, data))
        tools = Services(store, hub, data).tools
        await tools.add(ME, server)
        assert {t["risk"] for t in await hub.tools("extra")} == {"write"}
        with pytest.raises(RuleError, match="no tool"):
            await tools.rules(ME, "extra", {"nothing": "read"})
        name = next(t["name"] for t in await hub.tools("extra") if t["name"].startswith("get_"))
        await tools.rules(ME, "extra", {name: "read"})
        assert {t["name"] for t in await hub.tools("extra") if t["risk"] == "read"} == {name}
        for bad in ({"id": "kicad"}, {"id": "aerora"}, {"id": "x2", "args": ["--token=abc"]}, {"id": "x3", "env_from": ["sk-abc=1"]}, {"id": "x4", "command": "", "url": "http://example.com/mcp"}):
            with pytest.raises(RuleError):
                await tools.add(ME, server | bad)
        with pytest.raises(RuleError, match="only be set here"):
            await tools.rules(ME, "kicad", {})
        await tools.configure(ME, "debugger", {"enabled": True})
        assert load_connectors(ws, data)["debugger"]["enabled"] and "flash_program" in load_connectors(ws, data)["debugger"]["policy"]["critical"]
        await tools.remove(ME, "extra")
        assert "extra" not in hub.connectors and "extra" not in load_connectors(ws, data)
        await hub.close()
    asyncio.run(go())
