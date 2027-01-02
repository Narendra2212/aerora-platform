import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from aerora.engineeringos import EngineeringSupervisor
from aerora.errors import RuleError


def contract():
    return {"inputs": [], "assumptions": [], "acceptance": ["check"], "verification": "independent",
            "outputs": ["report"], "tool_allowlist": [], "risk": "read", "budget": {"usd": 1},
            "timeout_seconds": 60, "approvals": [], "rollback": "no mutation"}


def create(sv, objective="Review a source revision", dependencies=()):
    return sv.create("human:test", objective=objective, accountable_agent="independent-verifier", human_owner="human:test",
                     baseline={"test-fixture": "abc123"}, dependencies=dependencies, contract=contract())


def test_task_contract_and_dependency_gate(store):
    sv = EngineeringSupervisor(store)
    first = create(sv)
    second = create(sv, "Verify downstream impact", [first["id"]])
    with pytest.raises(RuleError, match="incomplete dependency"):
        sv.claim("agent:independent-verifier", second["id"], "independent-verifier")
    sv.ingest("agent:independent-verifier", first["id"], "start-1", "started")
    assert sv.tick()["blocked"] == [second["id"]]
    evidence = store.add_evidence("human:test", "log.csv", "Dependency evidence")
    sv.attach_evidence("agent:independent-verifier", first["id"], evidence["ref"])
    review = sv.request_review("agent:aerora-cto", first["id"], "human:reviewer", [evidence["ref"]])
    sv.decide_review("human:reviewer", review["id"], "verified", [evidence["ref"]])
    assert sv.tick()["unblocked"] == [second["id"]]
    assert sv.claim("agent:independent-verifier", second["id"], "independent-verifier")["status"] == "leased"


def test_task_claim_is_leased_to_accountable_agent(store):
    sv = EngineeringSupervisor(store)
    task = create(sv)
    with pytest.raises(RuleError, match="assigned to"):
        sv.claim("agent:other", task["id"], "systems-engineer")
    with pytest.raises(RuleError, match="only its own task"):
        sv.claim("agent:someone-else", task["id"], "independent-verifier")
    claimed = sv.claim("agent:independent-verifier", task["id"], "independent-verifier")
    assert claimed["lease_owner"] == "independent-verifier"
    assert sv.heartbeat("agent:independent-verifier", task["id"], "independent-verifier")["status"] == "running"


def test_events_are_deduplicated_and_timeout_marks_unknown(store):
    sv = EngineeringSupervisor(store)
    task = create(sv)
    assert sv.ingest("agent:independent-verifier", task["id"], "evt-1", "started")["accepted"]
    assert not sv.ingest("agent:independent-verifier", task["id"], "evt-1", "started")["accepted"]
    sv.ingest("agent:independent-verifier", task["id"], "evt-2", "timeout", {"after_mutation": True})
    assert sv.get(task["id"])["status"] == "unknown"
    assert len(sv.events(task["id"])) == 2


def test_completion_without_evidence_is_never_verified(store):
    sv = EngineeringSupervisor(store)
    task = create(sv)
    sv.claim("agent:independent-verifier", task["id"], "independent-verifier")
    sv.ingest("agent:independent-verifier", task["id"], "complete-1", "completed")
    assert sv.get(task["id"])["status"] == "review_required"
    assert sv.events(task["id"])[0]["payload"]["completion_gate"] == "INSUFFICIENT_EVIDENCE"


def test_completion_requires_current_store_evidence_hash(store):
    sv = EngineeringSupervisor(store)
    task = create(sv)
    sv.claim("agent:independent-verifier", task["id"], "independent-verifier")
    item = store.add_evidence("human:test", "log.csv", "Raw test log")
    sv.attach_evidence("agent:independent-verifier", task["id"], item["ref"])
    digest = item["data"]["sha256"]
    sv.ingest("agent:independent-verifier", task["id"], "complete-2", "completed", {"evidence_ids": [item["ref"]], "artifact_hashes": [digest]})
    review = sv.request_review("agent:aerora-cto", task["id"], "human:reviewer")
    assert sv.decide_review("human:reviewer", review["id"], "verified", [item["ref"]])["status"] == "verified"


def test_changed_evidence_cannot_verify_task(store):
    sv = EngineeringSupervisor(store)
    task = create(sv)
    item = store.add_evidence("human:test", "log.csv", "Raw test log")
    (store.workspace / "log.csv").write_text("changed", encoding="utf-8")
    sv.ingest("agent:independent-verifier", task["id"], "changed-start", "started")
    review = sv.request_review("agent:aerora-cto", task["id"], "human:reviewer")
    with pytest.raises(RuleError, match="missing, stale"):
        sv.decide_review("human:reviewer", review["id"], "verified", [item["ref"]])


def test_registry_reports_prompt_presence_separately_from_runtime(store):
    registry = EngineeringSupervisor(store).registry()
    assert registry["agent_count"] == 51
    assert len(registry["in_app_roles"]) == 6
    assert all(not agent["runtime_verified"] for agent in registry["agents"])


def test_specialist_tokens_are_person_issued_hashed_and_revocable(store):
    sv = EngineeringSupervisor(store)
    with pytest.raises(RuleError, match="Only a person"):
        sv.issue_agent_token("agent:aerora-cto", "independent-verifier")
    issued = sv.issue_agent_token("human:test", "independent-verifier")
    assert sv.agent_for_token(issued["token"]) == "independent-verifier"
    listing = sv.list_agent_tokens("human:test")
    assert issued["token"] not in str(listing)
    assert listing[0]["token_id"] == issued["token_id"]
    assert sv.revoke_agent_token("human:test", issued["token_id"])["revoked"]
    assert sv.agent_for_token(issued["token"]) is None


def test_cancellation_is_requested_for_active_lease(store):
    sv = EngineeringSupervisor(store)
    task = create(sv)
    sv.claim("agent:independent-verifier", task["id"], "independent-verifier")
    cancelled = sv.cancel("human:test", task["id"], "Input changed")
    assert cancelled["status"] == "cancel_requested"
    with pytest.raises(RuleError, match="cancellation was requested"):
        sv.heartbeat("agent:independent-verifier", task["id"], "independent-verifier")


def test_unknown_reconciliation_requires_human_and_evidence(store):
    sv = EngineeringSupervisor(store)
    task = create(sv)
    sv.claim("agent:independent-verifier", task["id"], "independent-verifier")
    sv.ingest("agent:independent-verifier", task["id"], "timeout-3", "timeout")
    with pytest.raises(RuleError, match="Only a person"):
        sv.reconcile("agent:aerora-cto", task["id"], "no_effect")
    item = store.add_evidence("human:test", "log.csv", "Reconciliation check")
    sv.attach_evidence("human:test", task["id"], item["ref"])
    reconciled = sv.reconcile("human:test", task["id"], "effect_confirmed", [item["ref"]], [item["data"]["sha256"]])
    assert reconciled["status"] == "review_required"


def test_tool_cost_over_budget_blocks_task(store):
    sv = EngineeringSupervisor(store)
    task = create(sv)
    sv.claim("agent:independent-verifier", task["id"], "independent-verifier")
    sv.ingest("agent:independent-verifier", task["id"], "budget-start", "started")
    sv.ingest("agent:independent-verifier", task["id"], "budget-tool-1", "tool_completed", {"cost_usd": 0.8})
    assert sv.get(task["id"])["spent_usd"] == 0.8
    sv.ingest("agent:independent-verifier", task["id"], "budget-tool-2", "tool_completed", {"cost_usd": 0.3})
    assert sv.get(task["id"])["status"] == "blocked"
    assert sv.events(task["id"])[-1]["payload"]["budget_gate"] == "OVER_BUDGET"


def test_execution_deadline_expires_running_task_to_unknown(store):
    sv = EngineeringSupervisor(store)
    task = create(sv)
    sv.claim("agent:independent-verifier", task["id"], "independent-verifier")
    past = (datetime.now(UTC) - timedelta(seconds=65)).isoformat(timespec="seconds")
    with store.tx():
        store.db.execute("UPDATE engineering_tasks SET created_at=? WHERE id=?", (past, task["id"]))
    sv.ingest("agent:independent-verifier", task["id"], "deadline-start", "started", occurred_at=past)
    assert task["id"] in sv.tick()["deadlines"]
    assert sv.get(task["id"])["status"] == "unknown"


def test_workflow_templates_create_persistent_task_dag(store):
    sv = EngineeringSupervisor(store)
    template = sv.workflow_templates()[0]
    with pytest.raises(RuleError, match="inputs are supplied"):
        sv.run_workflow("human:test", template["id"], "human:test", {}, {})
    inputs = {name: f"test-{name}" for name in template["required_inputs"]}
    run = sv.run_workflow("human:test", template["id"], "human:test", {"commit": "abc123"}, inputs)
    assert run["template_id"] == template["id"]
    assert len(run["task_ids"]) == len(template["steps"])
    tasks = [sv.get(task_id) for task_id in run["task_ids"]]
    assert tasks[0]["dependencies"] == []
    assert tasks[1]["dependencies"] == [tasks[0]["id"]]
    assert tasks[-1]["accountable_agent"] == "independent-verifier"


def test_duplicate_tasks_are_reported_against_same_baseline(store):
    sv = EngineeringSupervisor(store)
    create(sv, "Inspect the same revision")
    create(sv, "  inspect   the same REVISION ")
    assert len(sv.conflicts()) == 1


def test_supervisor_lifecycle_is_persistent_and_stoppable(store):
    sv = EngineeringSupervisor(store, poll_seconds=1)

    async def run():
        await sv.start()
        assert store.setting("engineeringos.supervisor")["state"] == "running"
        await sv.stop()

    asyncio.run(run())
    assert store.setting("engineeringos.supervisor")["state"] == "stopped"


def test_monitor_process_lock_and_standby_takeover(store):
    daemon = EngineeringSupervisor(store, poll_seconds=0.01)
    desktop = EngineeringSupervisor(store, poll_seconds=0.01, standby=True)

    async def run():
        assert await daemon.start()
        assert not await desktop.start()
        await daemon.stop()
        for _ in range(20):
            if desktop._process_lock:
                break
            await asyncio.sleep(0.01)
        assert desktop._process_lock is not None
        await desktop.stop()

    asyncio.run(run())


def test_review_requires_independent_reviewer_and_evidence(store):
    sv = EngineeringSupervisor(store)
    task = create(sv)
    with pytest.raises(RuleError, match="different reviewer"):
        sv.request_review("agent:aerora-cto", task["id"], "independent-verifier")
    with pytest.raises(RuleError, match="Only work that was done"):
        sv.request_review("agent:aerora-cto", task["id"], "human:reviewer")
    sv.ingest("agent:independent-verifier", task["id"], "review-start", "started")
    review = sv.request_review("agent:aerora-cto", task["id"], "human:reviewer")
    with pytest.raises(RuleError, match="Only the assigned"):
        sv.decide_review("human:other", review["id"], "verified", ["hash"])
    with pytest.raises(RuleError, match="requires evidence"):
        sv.decide_review("human:reviewer", review["id"], "verified")


def test_missing_task_contract_fields_are_rejected(store):
    sv = EngineeringSupervisor(store)
    with pytest.raises(RuleError, match="Task contract is missing"):
        sv.create("human:test", objective="x", accountable_agent="a", human_owner="human:test", contract={})
