"""What EngineeringOS does when something breaks. The numbers are those of the recovery list in docs/ENGINEERINGOS_TEST_REPORT.md.

SIMULATED / MOCK INTEGRATION TEST: tests/fake_mcp.py and stubs stand in for the engineering programs.
"""
import asyncio
import json
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from aerora.engineeringos import EngineeringSupervisor
from aerora.hub import Hub
from aerora.services import Services
from aerora.store import RuleError, Store
from stubs import Stub

ME, CTO, CAD = "human:test", "agent:engineeringos/aerora-cto", "agent:engineeringos/fusion-cad"


def make(sv, title="Work", agent="fusion-cad", deps=(), baseline=None, **more):
    contract = {"inputs": {}, "assumptions": [], "acceptance": ["It is shown"], "verification": "independent", "outputs": ["report"], "tool_allowlist": ["fake", "fusion"], "risk": "critical", "budget": {"usd": 1, "retries": 1},
                "timeout_seconds": 600, "approvals": [], "rollback": "Use a copy"} | more
    return sv.create(ME, title=title, objective=f"{title} on the exact revision", accountable_agent=agent, human_owner=ME, baseline=baseline or {"fusion_design": "v12"}, dependencies=deps, contract=contract)["id"]


def finish(sv, store, tid, name="log.csv", agent="fusion-cad", status="verified"):
    """Start, report with evidence, and review by a person."""
    who = f"agent:engineeringos/{agent}"
    if sv.get(tid)["status"] in ("queued", "blocked"):
        sv.ingest(who, tid, f"{tid}-{sv.get(tid)['attempt']}-s", "started")
    ev = store.add_evidence(ME, name, "Result")
    sv.ingest(who, tid, f"{tid}-{sv.get(tid)['attempt']}-c", "completed", {"acceptance_results": [{"criterion": "It is shown", "result": "pass"}], "evidence_ids": [ev["ref"]], "artifact_hashes": [ev["data"]["sha256"]]})
    sv.decide_review(ME, sv.request_review(ME, tid, ME)["id"], status, [ev["ref"]], "Checked")
    return ev["ref"]


def services(store, connectors):
    hub = Hub(store, connectors)
    return Services(store, hub), hub


# 1. Application restart during an active task, and 2. worker crash
def test_restart_keeps_the_task_and_does_not_run_it_twice(store, ws, tmp_path):
    sv = EngineeringSupervisor(store)
    tid = make(sv)
    sv.claim(CAD, tid, "fusion-cad")
    sv.heartbeat(CAD, tid, "fusion-cad")
    store.db.close()
    again = Store(tmp_path / "t.db", ws)
    new = EngineeringSupervisor(again)
    assert new.get(tid)["status"] == "running" and new.get(tid)["lease_owner"] == "fusion-cad"
    with pytest.raises(RuleError, match="leased by"):
        new.claim(CAD, tid, "fusion-cad")
    new.tick()
    assert new.get(tid)["status"] == "running"  # the specialist works in its own process and may still be alive
    assert new.heartbeat(CAD, tid, "fusion-cad")["status"] == "running"


def test_a_dead_monitor_is_not_called_running_and_another_takes_over(store):
    async def go():
        one, two = EngineeringSupervisor(store, poll_seconds=1), EngineeringSupervisor(store, poll_seconds=1, standby=True, host="daemon")
        assert await one.start() and not await two.start()
        assert one.status()["state"] == "running"
        one._task.cancel()  # the process dies: the system frees its lock, and nobody writes "stopped"
        one._release_process_lock()
        for _ in range(40):
            await asyncio.sleep(0.1)
            if store.setting("engineeringos.supervisor")["host"] == "daemon":
                break
        assert two.status()["state"] == "running" and two.status()["host"] == "daemon"
        two._task.cancel()
        two._release_process_lock()
        s = store.setting("engineeringos.supervisor")
        store.save_setting("engineeringos.supervisor", s | {"heartbeat_at": (datetime.now(UTC) - timedelta(minutes=5)).isoformat()})
        assert two.status()["state"] == "not_running" and not two.status()["alive"]
    asyncio.run(go())


def test_a_person_steers_the_monitor_and_an_agent_cannot(store):
    async def go():
        sv = EngineeringSupervisor(store, poll_seconds=60)
        await sv.start()
        for who in (CTO, "agent:claude", "member:bob"):
            with pytest.raises(RuleError, match="Only a person"):
                sv.control(who, "stop")
        seen = []
        for act in ("pause", "resume", "stop", "start"):
            sv.control(ME, act)
            await asyncio.sleep(0.15)
            seen.append(sv.status()["state"])
        await sv.stop()
        return seen + [sv.status()["state"]]
    assert asyncio.run(go()) == ["paused", "running", "stopped", "running", "stopped"]


# 3. Duplicate events and 4. events out of order
def test_repeated_and_late_events(store):
    sv = EngineeringSupervisor(store)
    tid, other = make(sv), make(sv, "Other", tool_allowlist=[])
    done = {"result_summary": "x"}
    assert sv.ingest(CAD, tid, "a", "completed", done)["accepted"]
    assert sv.get(tid)["status"] == "queued"  # "completed" before "started" is kept, and changes nothing
    sv.ingest(CAD, tid, "b", "started")
    assert sv.ingest(CAD, tid, "b", "started") == {"accepted": False, "event_id": "b"}
    with pytest.raises(RuleError, match="already used"):
        sv.ingest(CAD, other, "b", "started")
    sv.ingest(CAD, tid, "c", "failed", {"reason": "The design did not open"})
    sv.ingest(CAD, tid, "d", "completed", done)
    assert sv.get(tid)["status"] == "failed" and "Late event" in str(sv.events(tid)[-1]["payload"])
    with pytest.raises(RuleError, match="future"):
        sv.ingest(CAD, tid, "e", "progress", {}, (datetime.now(UTC) + timedelta(hours=2)).isoformat())
    with pytest.raises(RuleError, match="kept for the platform"):
        sv.ingest(CAD, tid, "run-1:done", "progress")


# 5. Expired lease
def test_an_expired_lease_is_unknown_and_needs_a_person(store):
    sv = EngineeringSupervisor(store)
    tid = make(sv)
    sv.claim(CAD, tid, "fusion-cad")
    store.db.execute("UPDATE engineering_tasks SET lease_until='2020-01-01T00:00:00+00:00' WHERE id=?", (tid,))
    assert sv.tick()["expired_leases"] == [tid] and sv.tick()["expired_leases"] == []
    with pytest.raises(RuleError, match="is unknown"):
        sv.claim(CAD, tid, "fusion-cad")
    for act in (lambda: sv.retry(ME, tid), lambda: sv.cancel(ME, tid)):
        with pytest.raises(RuleError, match="[Rr]econcile"):
            act()
    with pytest.raises(RuleError, match="Only a person"):
        sv.reconcile(CTO, tid, "no_effect")
    with pytest.raises(RuleError, match="require current evidence"):
        sv.reconcile(ME, tid, "effect_confirmed", ["EVD-404"], [])
    assert sv.reconcile(ME, tid, "still_unknown", note="Fusion is closed")["status"] == "requires_reconciliation"
    t = sv.reconcile(ME, tid, "no_effect", note="Version 12 is unchanged")
    assert t["status"] == "queued" and t["attempt"] == 2 and any(e["event_type"] == "reconciled" for e in sv.events(tid, internal=True))


# 6. and 7. A connector that gives no answer before or after a change, with a real MCP server process
@pytest.mark.parametrize("tool,args", [("crash", {}), ("erase", {})])
def test_connector_failure_is_recorded_as_what_it_is(store, fake, tool, args):
    async def go():
        sv, hub = services(store, fake)
        e = sv.engineeringos
        tid = make(e)
        e.claim(CAD, tid, "fusion-cad")
        e.heartbeat(CAD, tid, "fusion-cad")
        run = await hub.request(CAD, "fake", tool, args, "Try it", tid)
        assert run["status"] == "pending" and e.get(tid)["status"] == "awaiting_approval"
        hub.decide(ME, run["id"], True, tool)
        await asyncio.wait(list(hub._tasks.values()))
        out = hub.run(run["id"])["status"], e.get(tid)["status"]
        e.tick()
        await hub.close()
        return out, [f["rule"] for f in e.monitor.open()], len(hub.runs())
    out, rules, runs = asyncio.run(go())
    # An error answer means that the tool refused. A lost connection means that nobody knows.
    assert out == (("unknown", "unknown") if tool == "crash" else ("failed", "running")) and runs == 1
    assert ("unknown_outcome" in rules) == (tool == "crash")


def test_a_call_cut_off_by_a_crash_makes_the_task_unknown_after_the_restart(store):
    sv, hub = services(store, {})
    tid = make(sv.engineeringos)
    sv.engineeringos.claim(CAD, tid, "fusion-cad")
    store.db.execute("INSERT INTO runs(connector,tool,args,risk,status,reason,requested_by,created_at,task_id) VALUES('fusion','set_parameter','{}','write','running','x',?,?,?)", (CAD, datetime.now(UTC).isoformat(), tid))
    sv, hub = services(store, {})  # the restart
    sv.execution.recover()
    assert hub.runs()[0]["status"] == "unknown" and sv.engineeringos.get(tid)["status"] == "unknown"


# 8. Partial workflow failure and 9. agent crash
def test_one_failed_step_stops_what_builds_on_it_and_nothing_else(store):
    sv = EngineeringSupervisor(store)
    first, free = make(sv, "First"), make(sv, "Free", "kicad-layout", tool_allowlist=["kicad"])
    second = make(sv, "Second", deps=[first])
    sv.ingest(CAD, first, "1", "started")
    sv.ingest(CAD, first, "2", "failed", {"reason": "crash"})
    sv.tick()
    assert [sv.get(t)["status"] for t in (first, second, free)] == ["failed", "blocked", "queued"]
    assert {"failed_task", "dead_dependency"} <= {f["rule"] for f in sv.monitor.open()}
    assert sv.retry(ME, first)["attempt"] == 2
    sv.ingest(CAD, first, "3", "started")
    sv.ingest(CAD, first, "4", "failed", {"reason": "crash"})
    with pytest.raises(RuleError, match="used its 1 retries"):
        sv.retry(CTO, first)
    assert sv.retry(ME, first)["attempt"] == 3
    finish(sv, store, first)
    sv.tick()
    assert sv.get(second)["status"] == "queued" and not any(f["rule"] in ("failed_task", "dead_dependency") for f in sv.monitor.open())


# 10. Database interruption
def test_an_interrupted_write_leaves_no_half_state_and_the_monitor_goes_on(store, monkeypatch):
    sv = EngineeringSupervisor(store)
    tid = make(sv)
    real = store.log

    def broken(actor, action, *a, **k):
        if action == "engineering-task-state":
            raise sqlite3.OperationalError("disk I/O error")
        return real(actor, action, *a, **k)
    monkeypatch.setattr(store, "log", broken)
    with pytest.raises(sqlite3.OperationalError):
        sv.claim(CAD, tid, "fusion-cad")
    t = sv.get(tid)
    assert t["status"] == "queued" and not t["lease_owner"] and [e["event_type"] for e in sv.events(tid, internal=True)] == ["created"]
    second = make(sv, "Second", deps=[tid])
    assert "dependencies" in sv.tick()["errors"]  # reported, and the other checks still ran
    assert any(f["rule"] == "monitor_error" for f in sv.monitor.open())
    monkeypatch.setattr(store, "log", real)
    assert not sv.tick()["errors"] and sv.get(second)["status"] == "blocked" and not any(f["rule"] == "monitor_error" for f in sv.monitor.open())


def test_an_old_database_is_upgraded_and_keeps_its_records(ws, tmp_path):
    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.executescript("""CREATE TABLE engineering_tasks(id TEXT PRIMARY KEY, objective TEXT NOT NULL, accountable_agent TEXT NOT NULL, requesting_agent TEXT NOT NULL, human_owner TEXT NOT NULL, status TEXT NOT NULL,
        baseline TEXT NOT NULL, dependencies TEXT NOT NULL DEFAULT '[]', contract TEXT NOT NULL DEFAULT '{}', revision INTEGER NOT NULL DEFAULT 1, lease_owner TEXT, lease_until TEXT, heartbeat_at TEXT, created_by TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE runs(id INTEGER PRIMARY KEY, connector TEXT, tool TEXT, args TEXT, risk TEXT, status TEXT, reason TEXT, requested_by TEXT, decided_by TEXT, result TEXT, created_at TEXT, finished_at TEXT);
        INSERT INTO runs(connector,tool,args,risk,status,requested_by,created_at) VALUES('kicad','get_x','{}','read','done','human:a','2026-01-01T00:00:00+00:00');""")
    db.execute("INSERT INTO engineering_tasks(id,objective,accountable_agent,requesting_agent,human_owner,status,baseline,contract,created_by,created_at,updated_at) VALUES('ENG-OLD','Old work','fusion-cad','aerora-cto','human:a','completed','{\"x\":\"1\"}',?,'human:a','2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00')",
               (json.dumps({"budget": {"usd": 0}, "tool_allowlist": [], "risk": "read", "timeout_seconds": 60, "acceptance": ["x"]}),))
    db.commit()
    db.close()
    for _ in range(2):  # a second start must change nothing more
        store = Store(path, ws)
        t = EngineeringSupervisor(store).get("ENG-OLD")
        assert t["status"] == "verified" and t["title"] == "Old work" and t["attempt"] == 1 and store.rows("SELECT tool,task_id FROM runs") == [{"tool": "get_x", "task_id": None}]
        EngineeringSupervisor(store).tick()
        store.db.close()


# 11. Out-of-date work
def test_a_new_source_revision_reaches_everything_that_rests_on_it(store, ws):
    sv = EngineeringSupervisor(store)
    cad = make(sv, "CAD")
    sv.ingest(CAD, cad, "s", "started")
    (ws / "arm.step").write_text("v12")
    model = sv.artifacts.register(CAD, name="arm", revision="v12", type="cad_model", path="arm.step", task_id=cad)
    assert model["status"] == "proposed"
    finish(sv, store, cad)
    assert sv.artifacts.get(model["id"])["status"] == "current"
    fea = make(sv, "FEA", "structural-fea", [cad], {"arm": "v12"}, tool_allowlist=["structures"])
    sv.ingest("agent:engineeringos/structural-fea", fea, "f", "started")
    (ws / "fea.txt").write_text("margin 0.4")
    result = sv.artifacts.register("agent:engineeringos/structural-fea", name="arm-fea", revision="1", type="simulation_result", path="fea.txt", task_id=fea, inputs=[model["id"]])
    finish(sv, store, fea, "fea.txt", "structural-fea")
    report = make(sv, "Report", "technical-publications", [fea], {"template": "1"}, tool_allowlist=[])
    assert [t["id"] for t in sv.artifacts.impact("arm")["tasks"] if t["direct"]] == [fea] and len(sv.artifacts.impact("arm")["tasks"]) == 2
    (ws / "arm2.step").write_text("v13")
    sv.artifacts.register(ME, name="arm", revision="v13", type="cad_model", path="arm2.step")
    sv.tick()
    assert sv.artifacts.get(model["id"])["status"] == "superseded" and sv.artifacts.get(result["id"])["status"] == "stale"
    assert "v13" in sv.get(fea)["stale_reason"] and sv.get(report)["status"] == "blocked" and not sv.get(cad)["stale_reason"]
    with pytest.raises(RuleError, match="out of date"):
        sv.rebaseline(ME, fea, {"arm": "v12"})
    t = sv.rebaseline(ME, fea, {"arm": "v13"})
    assert t["status"] == "queued" and t["baseline"] == {"arm": "v13"} and not t["stale_reason"] and t["evidence"]
    with pytest.raises(RuleError, match="different contents"):
        sv.artifacts.register(ME, name="arm", revision="v13", type="cad_model", path="arm.step")


def test_evidence_that_changes_after_the_review_is_noticed(store, ws):
    sv = EngineeringSupervisor(store)
    tid = make(sv)
    finish(sv, store, tid)
    assert not sv.tick()["errors"] and not sv.get(tid)["stale_reason"]
    (ws / "log.csv").write_text("thrust,99\n")
    sv.tick()
    assert "changed after it was recorded" in sv.get(tid)["stale_reason"]


# 12. Failed verification
def test_a_failed_review_sends_the_work_back_and_keeps_the_history(store):
    sv = EngineeringSupervisor(store)
    tid = make(sv)
    finish(sv, store, tid, status="rejected")
    sv.tick()
    assert sv.get(tid)["status"] == "review_required" and "failed_verification" in {f["rule"] for f in sv.monitor.open()}
    t = sv.request_revision(CTO, tid, "Show the load case")
    assert t["attempt"] == 2 and "Show the load case" in t["contract"]["revision_notes"][0] and sv.detail(tid)["reviews"][0]["status"] == "rejected"


def test_an_author_or_the_cto_cannot_verify(store):
    sv = EngineeringSupervisor(store)
    tid = make(sv)
    sv.ingest(CAD, tid, "s", "started")
    sv.ingest(CAD, tid, "c", "completed", {})
    for who in ("fusion-cad", "aerora-cto", "nobody"):
        with pytest.raises(RuleError):
            sv.request_review(ME, tid, who)
    sv.tick()
    review, = sv.reviews("queued")
    assert review["reviewer"] == ME  # critical work goes to the person who owns it
    for who in (CTO, CAD, "human:other", "agent:test"):
        with pytest.raises(RuleError, match="assigned independent reviewer"):
            sv.decide_review(who, review["id"], "verified", ["EVD-001"])
    with pytest.raises(RuleError, match="requires evidence"):
        sv.decide_review(ME, review["id"], "verified", [])


# 13. Unauthorized tool calls
def test_the_hub_refuses_calls_outside_a_task(store):
    async def go():
        sv, hub = services(store, {})
        hub.connectors |= {k: Stub(k, lambda n, a: "ok") for k in ("fusion", "kicad", "debugger")}
        e = sv.engineeringos
        read, idle = make(e, risk="read", tool_allowlist=["fusion:get_design_info"]), make(e, "Idle", tool_allowlist=["fusion"])
        e.claim(CAD, read, "fusion-cad")
        for who, cid, tool, tid, why in [
            (CAD, "fusion", "get_design_info", None, "Name the EngineeringOS task"), (CAD, "fusion", "get_design_info", idle, "Claim it"), (CAD, "fusion", "get_body_info", read, "not in this task's tool list"),
            (CAD, "kicad", "get_project_info", read, "not in this task's tool list"), ("agent:engineeringos/kicad-layout", "fusion", "get_design_info", read, "not assigned"), (CTO, "fusion", "create_box", None, "delegates changes"),
            ("agent:claude", "fusion", "get_design_info", read, "own identity"), (ME, "debugger", "arm_motors", None, "not allowed"), (ME, "debugger", "takeoff", None, "not allowed"), (ME, "debugger", "flash_program", None, "flash_board"),
        ]:
            with pytest.raises(RuleError, match=why):
                await hub.request(who, cid, tool, {}, "Try it", tid)
        assert not hub.runs() and not any(c.calls for c in hub.connectors.values() if isinstance(c, Stub))
        assert (await hub.request(CAD, "fusion", "get_design_info", {}, "Look", read))["status"] in ("running", "done")
        # An unknown tool counts as a change, so it waits for a person even in a task that allows it.
        assert (await hub.request(ME, "fusion", "something_new", {}, "Try it"))["status"] == "pending"
        await hub.close()
    asyncio.run(go())


# 14. Unauthorized approval
def test_only_a_person_approves_and_a_changed_source_withdraws_the_right(store):
    async def go():
        sv, hub = services(store, {})
        hub.connectors["fusion"] = Stub("fusion", lambda n, a: "ok")
        e = sv.engineeringos
        tid = make(e)
        e.claim(CAD, tid, "fusion-cad")
        run = await hub.request(CAD, "fusion", "set_parameter", {}, "Longer arm", tid)
        for who in (CTO, CAD, "agent:claude", "member:bob", "viewer:eve"):
            with pytest.raises(RuleError, match="Only a person"):
                hub.decide(who, run["id"], True)
        e.artifacts.set_source(ME, "fusion_design", "v13")
        with pytest.raises(RuleError, match="changed after this was asked"):
            hub.decide(ME, run["id"], True)
        sv.execution.cancel(ME, tid, "New revision")
        assert hub.run(run["id"])["status"] == "rejected" and not hub.connectors["fusion"].calls
        await hub.close()
    asyncio.run(go())


# 15. Release without evidence
def test_a_release_needs_every_condition_and_a_person(store, ws):
    sv = EngineeringSupervisor(store)
    g = sv.governance
    tid = make(sv, "CAD", tool_allowlist=[])
    early = g.recommend(CTO, "cad-approval", [tid], "Ready")
    assert early["status"] == "awaiting_decision" and not all(c["met"] for c in early["checks"])
    with pytest.raises(RuleError, match="gate is not met"):
        g.decide(ME, early["id"], True, "cad-approval")
    sv.ingest(CAD, tid, "s", "started")
    (ws / "arm.step").write_text("v12")
    sv.artifacts.register(CAD, name="arm", revision="v12", type="cad_model", path="arm.step", task_id=tid)
    finish(sv, store, tid)
    with pytest.raises(RuleError, match="independent verification"):
        g.decide(ME, early["id"], True, "cad-approval")
    check = make(sv, "Check", "independent-verifier", [tid], tool_allowlist=[], risk="read")
    finish(sv, store, check, agent="independent-verifier")
    good = g.recommend(CTO, "cad-approval", [tid, check])
    for who in (CTO, CAD, "member:bob"):
        with pytest.raises(RuleError, match="Only a person"):
            g.decide(who, good["id"], True, "cad-approval")
    with pytest.raises(RuleError, match="Type cad-approval"):
        g.decide(ME, good["id"], True)
    (ws / "arm.step").write_text("changed")
    with pytest.raises(RuleError, match="evidence files are unchanged"):
        g.decide(ME, good["id"], True, "cad-approval")
    (ws / "arm.step").write_text("v12")
    assert g.decide(ME, good["id"], True, "cad-approval")["status"] == "released" and sv.get(tid)["status"] == "released"
    with pytest.raises(RuleError, match="already released"):
        g.decide(ME, good["id"], False, note="No")
    assert g.decide(ME, early["id"], False, note="Too early")["status"] == "rejected"
