"""EngineeringOS with the real Store, Hub, Agents and Services.

SIMULATED / MOCK INTEGRATION TEST: the model is the local stand-in of test_agents.py and the connectors are
tests/fake_mcp.py or stubs. Nothing here shows that Fusion, KiCad, MATLAB or Ansys works.
"""
import asyncio
import json
import shutil
from pathlib import Path

import pytest

from aerora.hub import Hub
from aerora.services import Services
from aerora.store import RuleError
from stubs import Stub
from test_agents import claude, say, use  # noqa: F401 - claude is a fixture

ME, ROOT, CTO = "human:test", Path(__file__).parents[1], "agent:engineeringos/aerora-cto"


def contract(**more):
    return {"inputs": {}, "assumptions": [], "acceptance": ["The mass is given in kg"], "verification": "independent", "outputs": ["report"], "tool_allowlist": [], "risk": "read",
            "budget": {"usd": 1, "retries": 1}, "timeout_seconds": 600, "approvals": [], "rollback": "Nothing changes"} | more


def task(sv, agent="fusion-cad", title="Read the mass", **more):
    return sv.engineeringos.create(ME, title=title, objective=f"{title} from the exact design", accountable_agent=agent, human_owner=ME, baseline={"fusion_design": "v12"}, contract=contract(**more))["id"]


@pytest.fixture
def world(store, ws, claude):  # noqa: F811
    """Run a coroutine function with the services on a workspace that has the agent definitions."""
    shutil.copytree(ROOT / ".claude" / "agents", ws / ".claude" / "agents")

    def run(fn, script=(), stubs=None, on=True):
        claude[0][:] = script

        async def go():
            hub = Hub(store, {})
            hub.connectors.update({k: Stub(k, a) for k, a in (stubs or {}).items()})
            sv = Services(store, hub, claude=claude[2]())
            sv.agents.save_settings(ME, {"on": on})
            try:
                return await fn(sv)
            finally:
                await sv.agents.close()
                await hub.close()
        return asyncio.run(go())
    return run, claude


async def settle(sv, tid=None):
    """Wait until no agent works any more."""
    while sv.agents._tasks:
        await asyncio.wait(list(sv.agents._tasks.values()), timeout=20)
    return tid and sv.engineeringos.get(tid)


REPORT = use("save_report", {"name": "mass", "text": "FACT: the mass is 1.2 kg.", "type": "report"}, 2)
DONE = {"result_summary": "1.2 kg", "acceptance_results": [{"criterion": "The mass is given in kg", "result": "pass"}], "evidence_ids": ["EVD-001"], "assumptions": [], "deviations": [], "remaining_risks": []}


def test_work_is_done_under_its_own_identity_and_verified_by_another_agent(world, store, ws):
    run, (_, seen, _) = world

    async def flow(sv):
        tid = task(sv)
        sv.execution.dispatch(ME, tid)
        assert sv.engineeringos.get(tid)["status"] == "running"
        t = await settle(sv, tid)
        assert t["status"] == "review_required" and t["spent_usd"] > 0
        sv.engineeringos.tick()
        review, = sv.engineeringos.reviews("queued")
        assert review["reviewer"] == "independent-verifier"
        sv.execution.start_review(ME, review["id"])
        await settle(sv)
        return tid, sv.engineeringos.detail(tid), sv.execution.fleet()
    tid, t, fleet = run(flow, [use("task_brief", {}), REPORT, use("complete_task", DONE, 3), say("Done."),
                               use("review_brief", {}), use("read_evidence", {"evidence_id": "EVD-001"}, 2),
                               use("submit_review", {"result": "verified", "evidence_ids": ["EVD-001"], "criteria": [{"criterion": "The mass is given in kg", "result": "pass"}], "note": "Checked"}, 3), say("Done.")])
    assert t["status"] == "verified" and t["reviews"][0]["status"] == "verified"
    art, = t["artifacts"]
    assert art["status"] == "current" and (ws / art["storage"]).read_text() == "FACT: the mass is 1.2 kg."
    me = next(a for a in fleet if a["name"] == "fusion-cad")
    assert me["runtime_verified"] and me["verified"] == 1 and not next(a for a in fleet if a["name"] == "kicad-layout")["runtime_verified"]
    first, review = seen[0][0], seen[4][0]
    assert "Fusion 360 CAD automation" in first["system"] and "AERORA_TOKEN" not in first["system"]
    assert {"task_brief", "complete_task"} <= {x["name"] for x in first["tools"]} and "submit_review" not in {x["name"] for x in first["tools"]}
    assert {x["name"] for x in review["tools"]} & {"create_record", "update_record", "complete_task", "call_tool"} == set()
    assert any(e["actor"] == "agent:engineeringos/fusion-cad" and e["event_type"] == "completed" for e in t["events"])


def test_an_approval_pauses_the_agent_and_it_goes_on_afterwards(world, store):
    run, (script, seen, _) = world
    call = use("call_tool", {"connector": "fusion", "tool": "set_parameter", "args": {"name": "arm", "value": 5}, "reason": "Make the arm longer"})

    async def flow(sv):
        tid = task(sv, tool_allowlist=["fusion"], risk="write", writes=["design copy"])
        sv.execution.dispatch(ME, tid)
        t = await settle(sv, tid)
        assert t["status"] == "awaiting_approval" and not sv.hub.connectors["fusion"].calls
        sv.execution.pump()
        assert not sv.agents._tasks  # it does not go on by itself
        pending, = sv.hub.runs("pending")
        assert pending["task_id"] == tid and pending["requested_by"] == "agent:engineeringos/fusion-cad"
        with pytest.raises(RuleError, match="Only a person"):
            sv.hub.decide(CTO, pending["id"], True)
        sv.hub.decide(ME, pending["id"], True)
        await asyncio.wait(list(sv.hub._tasks.values()))
        assert sv.engineeringos.get(tid)["status"] == "running"
        sv.execution.pump()
        return await settle(sv, tid), sv.hub.connectors["fusion"].calls
    t, calls = run(flow, [call, say("It waits for you."), use("save_run_output", {"run_id": 1}), use("complete_task", DONE, 2), say("Done.")], {"fusion": lambda n, a: {"ok": n}})
    assert t["status"] == "review_required" and calls == [("set_parameter", {"name": "arm", "value": 5})]
    assert store.get("EVD-001")["data"]["path"].endswith("run-1-1.txt") and '"status\\": \\"done' in json.dumps(seen[2][0]["messages"])


def test_a_specialist_stays_inside_its_contract(world, store):
    run, (_, seen, _) = world
    tries = [use("call_tool", {"connector": "fusion", "tool": "delete_body", "args": {}, "reason": "Remove the body"}), use("call_tool", {"connector": "kicad", "tool": "get_project_info", "args": {}, "reason": "Look at the board"}, 2),
             use("create_task", {"title": "More"}, 3), use("save_run_output", {"run_id": 1}, 4), say("I could not do it.")]

    async def flow(sv):
        await sv.hub.request(ME, "kicad", "get_project_info", {}, "Somebody else's call")
        tid = task(sv, tool_allowlist=["fusion"])
        sv.execution.dispatch(ME, tid)
        return await settle(sv, tid), sv.hub.runs()
    t, runs = run(flow, tries, {"fusion": lambda n, a: "ok", "kicad": lambda n, a: "ok"})
    answers = [m["messages"][-1]["content"][0] for m, _ in seen[1:]]
    assert all(a["is_error"] for a in answers) and len(runs) == 1
    assert "read work" in answers[0]["content"] and "INVALID_JSON" in answers[1]["content"] and "no tool create_task" in answers[2]["content"] and "another task" in answers[3]["content"]
    assert t["status"] == "review_required"  # it stopped without a report, which is never success
    assert store.rows("SELECT payload FROM engineering_events WHERE event_type='completed'")[0]["payload"].count("INSUFFICIENT_EVIDENCE") == 1


def test_a_question_waits_for_a_person_and_the_same_job_goes_on(world):
    run, (_, seen, _) = world

    async def flow(sv):
        tid = task(sv)
        sv.execution.dispatch(ME, tid)
        t = await settle(sv, tid)
        assert t["status"] == "waiting_for_input" and "Which material" in t["blocked_reason"]
        with pytest.raises(RuleError, match="Only a person"):
            sv.engineeringos.provide_input(CTO, tid, {"Which material?": "steel"})
        sv.engineeringos.provide_input(ME, tid, {"Which material?": "7075-T6, EVD-9"})
        sv.execution.dispatch(ME, tid)
        return await settle(sv, tid)
    t = run(flow, [use("request_input", {"question": "Which material?"}), say("I wait."), use("task_brief", {}), REPORT, use("complete_task", DONE, 3), say("Done.")])
    assert t["status"] == "review_required" and len(t and seen) == 6 and "7075-T6" in json.dumps(seen[3][0]["messages"])


def test_the_cto_plans_but_cannot_approve_or_spend(world, store):
    run, (_, seen, _) = world
    plan = {"title": "Wall check", "objective": "Check the wall thickness", "agent": "fusion-cad", "baseline": {"fusion_design": "v12"}, "acceptance": ["Each wall is given in mm"], "verification": "independent", "outputs": ["table"], "connectors": ["fusion"], "risk": "read", "timeout_seconds": 600, "rollback": "Read only"}

    async def flow(sv):
        with pytest.raises(RuleError, match="Only a person"):
            sv.execution.start_cto(CTO, "Plan the work")
        sv.execution.start_cto(ME, "Plan the wall check")
        await settle(sv)
        return sv.engineeringos.list()
    made, = run(flow, [use("operations_report", {}), use("create_task", plan, 2), use("create_task", plan | {"agent": "aerora-cto"}, 3), use("create_task", plan | {"connectors": ["kicad"]}, 4), use("start_task", {"task_id": "ENG-NONE"}, 5), say("Decision package.")], {"fusion": lambda n, a: "ok"})
    assert made["status"] == "queued" and made["created_by"] == CTO and made["human_owner"] == ME and made["contract"]["budget"]["usd"] == 0
    answers = [m["messages"][-1]["content"][0] for m, _ in seen[1:]]
    assert "may not assign it to itself" in answers[2]["content"] and "may not use kicad" in answers[3]["content"] and "Not found" in answers[4]["content"]
    assert not {"call_tool", "submit_review", "complete_task"} & {t["name"] for t in seen[0][0]["tools"]}


def test_nothing_starts_without_budget_switch_or_permission(world):
    run, (_, seen, _) = world

    async def flow(sv):
        poor, rich = task(sv, budget={"usd": 0}), task(sv, title="Other")
        with pytest.raises(RuleError, match="no money"):
            sv.execution.dispatch(ME, poor)
        for who in ("agent:engineeringos/fusion-cad", "agent:claude", "member:bob"):
            with pytest.raises(RuleError, match="Only a person or the CTO"):
                sv.execution.dispatch(who, rich)
            with pytest.raises(RuleError, match="Only a person"):
                sv.execution.save_settings(who, {"auto_dispatch": True})
        sv.execution.pump()
        assert not sv.agents._tasks  # automatic starts are off until a person turns them on
        sv.execution.save_settings(ME, {"auto_dispatch": True, "max_parallel": 1})
        sv.engineeringos.control(ME, "pause")
        sv.execution.pump()
        assert not sv.agents._tasks
        sv.engineeringos.control(ME, "resume")
        more = [task(sv, title=f"T{i}") for i in range(2)]
        sv.execution.pump()
        assert len(sv.agents._tasks) == 1
        sv.agents.save_settings(ME, {"on": False})
        with pytest.raises(RuleError, match="agents are off"):
            sv.execution.dispatch(ME, more[1])
        await settle(sv)
        return [sv.engineeringos.get(t)["status"] for t in (poor, rich)]
    assert run(flow, [say("I stop.")]) == ["queued", "review_required"]


def test_cancel_stops_the_agent_and_the_limit_blocks_the_task(world, store):
    run, _ = world

    async def flow(sv):
        tid = task(sv)
        sv.execution.dispatch(ME, tid)
        sv.execution.cancel(ME, tid, "Not needed")
        assert (await settle(sv, tid))["status"] == "cancelled"
        small = task(sv, title="Small", budget={"usd": 0.001})
        sv.execution.dispatch(ME, small)
        t = await settle(sv, small)
        assert t["status"] == "blocked" and "limit" in t["hold_reason"]
        sv.engineeringos.tick()
        assert sv.engineeringos.get(small)["status"] == "blocked"
        sv.engineeringos.update(ME, small, budget={"usd": 1})
        sv.engineeringos.hold(ME, small, "")
        sv.execution.dispatch(ME, small)
        return await settle(sv, small)
    assert run(flow, [say("I stop.")])["status"] == "review_required"


def test_a_lost_answer_stops_the_agent_and_is_never_repeated(world):
    run, _ = world
    call = use("call_tool", {"connector": "fusion", "tool": "set_parameter", "args": {}, "reason": "Make the arm longer"})

    async def flow(sv):
        tid = task(sv, tool_allowlist=["fusion"], risk="write")
        sv.execution.dispatch(ME, tid)
        await settle(sv)
        sv.hub.decide(ME, 1, True)
        await asyncio.wait(list(sv.hub._tasks.values()))
        assert sv.hub.run(1)["status"] == "unknown"
        for _ in range(3):
            sv.engineeringos.tick()
            sv.execution.pump()
        assert not sv.agents._tasks and len(sv.hub.connectors["fusion"].calls) == 1
        with pytest.raises(RuleError, match="Reconcile"):
            sv.engineeringos.retry(ME, tid)
        return sv.engineeringos.get(tid)

    def lost(name, args):
        raise TimeoutError("no answer")
    assert run(flow, [call, say("It waits.")], {"fusion": lost})["status"] == "unknown"


def test_a_restart_settles_work_that_was_cut_off(world, store):
    run, _ = world

    async def first(sv):
        tid = task(sv)
        sv.execution.dispatch(ME, tid)
        job = sv.engineeringos.get(tid)["agent_run_id"]
        sv.agents._tasks[job].cancel()
        await settle(sv)
        # What a killed process leaves behind: the job and the task still say "running".
        store.db.execute("UPDATE agent_runs SET status='running' WHERE id=?", (job,))
        store.db.execute("UPDATE engineering_tasks SET status='running',lease_owner='fusion-cad',lease_until='2999-01-01T00:00:00+00:00' WHERE id=?", (tid,))
        return tid
    tid = run(first)

    async def second(sv):
        sv.execution.recover()
        t = sv.engineeringos.get(tid)
        assert t["status"] == "failed" and "Aerora closed" in t["failure_reason"] and not t["lease_owner"]
        return sv.engineeringos.retry(ME, tid, "Aerora was closed")
    assert run(second)["attempt"] == 2
