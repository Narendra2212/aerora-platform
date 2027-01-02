"""The agents, with the real Claude library and a local stand-in for the service."""
import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import anthropic
import pytest

from aerora import selfcheck
from aerora.agents import cost, echo
from aerora.hub import Hub
from aerora.services import Services
from aerora.store import RuleError
from stubs import Stub
from test_workflows import ME

MODEL = "claude-opus-5-6"


def say(text):
    return [{"type": "text", "text": text}], "end_turn"


def use(name, args, n=1):
    return [{"type": "tool_use", "id": f"tu_{n}", "name": name, "input": args}], "tool_use"


@pytest.fixture
def claude(monkeypatch):
    """Answers each request with the next entry of `script`, in the service's own stream format."""
    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
    script, seen = [], []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append((json.loads(self.rfile.read(int(self.headers["Content-Length"]))), dict(self.headers)))
            entry = script.pop(0)
            if isinstance(entry, int):
                body = json.dumps({"type": "error", "error": {"type": "authentication_error", "message": "no"}}).encode()
                self.send_response(entry)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            blocks, stop = entry[:2]
            tokens = entry[2] if len(entry) > 2 else 100
            out = [("message_start", {"message": {"id": "m", "type": "message", "role": "assistant", "model": MODEL, "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 1000, "output_tokens": 1}}})]
            for i, b in enumerate(blocks):
                if b["type"] == "text":
                    start, delta = {"type": "text", "text": ""}, {"type": "text_delta", "text": b["text"]}
                else:
                    start, delta = {**b, "input": {}}, {"type": "input_json_delta", "partial_json": json.dumps(b["input"])}
                out += [("content_block_start", {"index": i, "content_block": start}), ("content_block_delta", {"index": i, "delta": delta}), ("content_block_stop", {"index": i})]
            out += [("message_delta", {"delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": tokens}}), ("message_stop", {})]
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for name, data in out:
                self.wfile.write(f"event: {name}\ndata: {json.dumps({'type': name, **data})}\n\n".encode())

        def log_message(self, *a):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    client = lambda: anthropic.AsyncAnthropic(api_key="test", base_url=f"http://127.0.0.1:{server.server_port}", max_retries=0)  # noqa: E731
    yield script, seen, client
    server.shutdown()
    server.server_close()


def work(store, claude, script, *steps, settings=None, role="cad", stubs=None):
    """Start one job, then run each step on it after the one before has ended."""
    claude[0][:] = script

    async def go():
        hub = Hub(store, {})
        hub.connectors.update({k: Stub(k, a) for k, a in (stubs or {}).items()})
        sv = Services(store, hub, claude=claude[2]())
        ag = sv.agents
        if settings != "off":
            ag.save_settings(ME, {"on": True} | (settings or {}))
        rid = ag.start(ME, role, "Check the arm of the drone")["id"]
        for step in (None, *steps):
            if step:
                step(ag, rid)
            if rid in ag._tasks:
                await asyncio.wait([ag._tasks[rid]], timeout=20)
        out = ag.get(rid)
        await sv.agents.close()
        await hub.close()
        return out, sv, hub
    return asyncio.run(go())


def test_off_until_a_person_sets_the_limits(store, claude):
    with pytest.raises(RuleError, match="agents are off"):
        work(store, claude, [say("x")], settings="off")
    assert not claude[1]


def test_engineering_workflow_runs_ready_read_only_task_and_records_evidence(store, claude):
    async def go():
        claude[0][:] = [say("Inspected the supplied baseline. No live CAD connector was available; geometry and mass outputs remain unverified.")]
        hub = Hub(store, {})
        sv = Services(store, hub, claude=claude[2]())
        sv.agents.save_settings(ME, {"on": True, "run_usd": 1, "month_usd": 5})
        definition = store.workspace / ".claude" / "agents" / "fusion-cad.md"
        definition.parent.mkdir(parents=True)
        definition.write_text("---\\nname: fusion-cad\\n---\\nRead-only CAD specialist.", encoding="utf-8")
        template = sv.engineeringos.workflow_templates()[0]
        workflow = sv.engineeringos.run_workflow(
            ME, template["id"], ME, {"commit": "abc123"},
            {name: f"fixture-{name}" for name in template["required_inputs"]},
        )
        started = await sv.engineeringos_execution.start_workflow(ME, workflow["id"])
        assert len(started["started"]) == 1 and not started["skipped"]
        run_id = started["started"][0]["agent_run_id"]
        if run_id in sv.agents._tasks:
            await asyncio.wait([sv.agents._tasks[run_id]], timeout=20)
        while run_id in sv.engineeringos_execution.watchers:
            await asyncio.sleep(0.05)
        task = sv.engineeringos.get(started["started"][0]["task_id"])
        assert task["status"] == "review_required"
        assert task["evidence"] and task["evidence"][0]["role"] == "output"
        assert sv.engineeringos.reviews()[0]["task_id"] == task["id"]
        evidence_path = store.get(task["evidence"][0]["evidence_ref"])["data"]["path"]
        assert "unverified" in (store.workspace / evidence_path).read_text(encoding="utf-8")
        await sv.stop()
        return task

    task = asyncio.run(go())
    assert task["status"] == "review_required"


def test_reads_run_and_changes_wait(store, claude):
    stubs = {"fusion": lambda t, a: {"ok": t}}
    script = [use("call_tool", {"connector": "fusion", "tool": "set_parameter", "args": {"name": "arm", "value": 5}, "reason": "make the arm longer"}), say("I asked for the change. It waits for you."), say("The change was made.")]

    def approve(ag, rid):
        run = ag.hub.run(ag.get(rid)["calls"][0]["id"])
        assert run["status"] == "pending" and run["requested_by"] == "agent:aerora/cad" and not ag.hub.connectors["fusion"].calls
        assert ag.get(rid)["status"] == "waiting"
        with pytest.raises(RuleError, match="Decide run"):
            ag.resume(ME, rid)
        with pytest.raises(RuleError, match="Only a person"):
            ag.hub.decide("agent:aerora/cad", run["id"], True)
        ag.hub.decide(ME, run["id"], False)

    def go_on(ag, rid):
        ag.resume(ME, rid)
    out, sv, _ = work(store, claude, script, approve, go_on, stubs=stubs)
    assert out["status"] == "done" and out["steps"][-1]["text"] == "The change was made."
    first, last = claude[1][0][0], claude[1][-1][0]
    assert last["messages"][:len(first["messages"])] == first["messages"] and "rejected" in last["messages"][-1]["content"]
    assert first["fallbacks"] == "default" and first["model"] == MODEL and "temperature" not in first and all(t["eager_input_streaming"] for t in first["tools"])
    assert out["spent"] == pytest.approx(3 * (1000 * 4 + 100 * 20) / 1e6) and sv.agents.month_spent() == pytest.approx(out["spent"])


def test_wrong_tool_input_is_not_run(store, claude):
    out, _, _ = work(store, claude, [use("get_record", {"id": "REQ-001"}), use("get_record", {"ref": "REQ-999"}, 2), use("create_record", {"kind": "issue", "title": "Thin arm"}, 3), say("done")])
    a, b, c = (next(x for x in m["messages"][-1]["content"]) for m, _ in claude[1][1:])
    assert a["is_error"] and "INVALID_JSON" in a["content"] and b["is_error"] and "Not found" in b["content"] and not c.get("is_error")
    issue, = store.items("issue")
    assert issue["title"] == "Thin arm" and issue["created_by"] == "agent:aerora/cad"


def test_the_agent_cannot_approve_or_read_private_files(store, ws, claude, monkeypatch):
    monkeypatch.setattr("aerora.agents._run", lambda *a, **k: "log.csv\nconfig/.env\nfusion client id.txt")
    (ws / "config" / ".env").write_text("KEY=1")
    req = store.create(ME, "requirement", "Lift", "Lift 5 kg", {"source": "x", "method": "test"})["ref"]
    work(store, claude, [use("update_record", {"ref": req, "fields": {"status": "approved"}}), use("read_file", {"path": "config/.env"}, 2), use("read_file", {"path": "log.csv"}, 3), say("done")])
    assert store.get(req)["status"] == "draft"
    env, log = (m["messages"][-1]["content"][0] for m, _ in claude[1][2:4])
    assert env["is_error"] and "KEY" not in env["content"] and "thrust" in log["content"]


def test_spending_stops_before_the_limit(store, claude):
    out, sv, _ = work(store, claude, [(*use("record_types", {}, i), 15000) for i in range(9)], settings={"run_usd": 1.0, "month_usd": 1.0})
    assert out["status"] == "limit" and 0.3 < out["spent"] <= 1.0
    with pytest.raises(RuleError, match="limit for one job"):
        sv.agents.save_settings(ME, {"run_usd": 5, "month_usd": 1})


def test_refusal_cut_answer_and_no_sign_in(store, claude):
    bad = use("create_record", {"kind": "issue", "title": "Should not exist"})[0]
    assert work(store, claude, [(bad, "refusal")])[0]["status"] == "refused"
    assert work(store, claude, [(bad, "max_tokens")])[0]["status"] == "limit"
    out = work(store, claude, [401])[0]
    assert out["status"] == "failed" and "no Claude sign-in" in out["note"] and out["spent"] == 0
    assert not store.items("issue")


def test_a_job_cut_off_by_a_crash_counts_as_spent(store, claude):
    out, _, _ = work(store, claude, [say("done")])
    store.db.execute("UPDATE agent_runs SET status='running', held=0.4 WHERE id=?", (out["id"],))
    sv = Services(store, Hub(store, {}))
    again = sv.agents.get(out["id"])
    assert again["status"] == "stopped" and again["spent"] == pytest.approx(out["spent"] + 0.4)


def test_cost_and_history_after_a_fallback():
    from types import SimpleNamespace as N
    prices = {MODEL: {"input": 4, "output": 20, "cache_read": 0.2}, "other": {"input": 5, "output": 25, "cache_read": 0.5}}
    one = lambda m: N(model=m, input_tokens=1_000_000, output_tokens=0, cache_creation_input_tokens=0, cache_read_input_tokens=1_000_000)  # noqa: E731
    assert cost(N(iterations=[one(MODEL), one("another")]), MODEL, prices) == pytest.approx(4.2 + 5.5)
    blocks = [{"type": "thinking"}, {"type": "text", "text": "a"}, {"type": "tool_use"}, {"type": "fallback"}, {"type": "thinking"}, {"type": "tool_use", "id": "2"}]
    assert [b["type"] for b in echo(blocks)] == ["text", "fallback", "thinking", "tool_use"]


def test_self_check(ws, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    assert "can run" in selfcheck.run(ws)
    monkeypatch.setattr(selfcheck, "SCRIPT", [("end_turn", {"type": "text", "text": "No work done"})])
    with pytest.raises(RuleError, match="did not finish"):
        selfcheck.run(ws)
