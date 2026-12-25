import asyncio
import json
import re
import sys
from pathlib import Path

import pytest

from aerora.hub import Hub, load_connectors
from aerora.policy import classify
from aerora.store import RuleError

ROOT = Path(__file__).parents[1]
ME, BOT = "human:me", "agent:claude"


def run(hub, coro):
    async def go():
        try:
            return await coro
        finally:
            await hub.close()
    return asyncio.run(go())


async def settle(hub, rid):
    for _ in range(200):
        if (r := hub.run(rid))["status"] not in ("pending", "running"):
            return r
        await asyncio.sleep(0.05)
    raise AssertionError("did not finish")


def test_calls_follow_the_policy_and_run_once(store, fake, tmp_path):
    hub = Hub(store, fake)

    async def go():
        assert (await hub.request(BOT, "fake", "get_state"))["result"] == "state ok"
        with pytest.raises(RuleError, match="Wrong input"):
            await hub.request(BOT, "fake", "change", {"size": "big"})
        r = await hub.request(BOT, "fake", "change", {"size": 5})
        assert r["status"] == "pending" and not (tmp_path / "calls").exists()
        with pytest.raises(RuleError, match="Only a person"):
            hub.decide(BOT, r["id"], True)
        hub.decide(ME, r["id"], True)
        with pytest.raises(RuleError, match="already"):
            hub.decide(ME, r["id"], True)
        assert (await settle(hub, r["id"]))["status"] == "done"
        assert (tmp_path / "calls").read_text() == "5\n"
        no = await hub.request(BOT, "fake", "change", {"size": 6})
        assert hub.decide(ME, no["id"], False)["status"] == "rejected"
        c = await hub.request(BOT, "fake", "erase")
        with pytest.raises(RuleError, match="critical"):
            hub.decide(ME, c["id"], True)
        hub.decide(ME, c["id"], True, "erase")
        assert (await settle(hub, c["id"]))["status"] == "failed"
        assert (tmp_path / "calls").read_text() == "5\n"
    run(hub, go())


def test_lost_answer_is_unknown_and_the_tool_can_reconnect(store, fake):
    hub = Hub(store, fake)

    async def go():
        r = await hub.request(BOT, "fake", "crash")
        hub.decide(ME, r["id"], True, "crash")
        assert (await settle(hub, r["id"]))["status"] == "unknown"
        await hub.connectors["fake"].stop()
        assert (await hub.request(BOT, "fake", "get_state"))["status"] == "done"
    run(hub, go())


def test_missing_program_is_explained(store):
    hub = Hub(store, {"x": {"label": "X", "command": "no-such-program"}})
    with pytest.raises(RuleError, match="Program not found"):
        run(hub, hub.tools("x"))
    assert hub.overview()[0]["state"] == "error"


def test_start_failure_shows_the_programs_own_message(store):
    code = "import sys; sys.exit('matlab.engine not found')"
    hub = Hub(store, {"x": {"label": "X", "command": sys.executable, "args": ["-c", code]}})
    with pytest.raises(RuleError, match="matlab.engine not found"):
        run(hub, hub.tools("x"))


def test_protocol_error_is_an_answer(store, tmp_path):
    """A server that replies with an error has answered, so the call failed and is not 'unknown'."""
    server = Path(__file__).parent / "fake_error_mcp.py"
    hub = Hub(store, {"x": {"label": "X", "command": sys.executable, "args": [str(server)]}})

    async def go():
        r = await hub.request(BOT, "x", "act")
        hub.decide(ME, r["id"], True)
        r = await settle(hub, r["id"])
        assert r["status"] == "failed" and "aws is missing" in r["result"]
    run(hub, go())


def test_shipped_policy():
    cfg = json.loads((ROOT / "config" / "connectors.json").read_text())
    level = lambda c, t, **a: classify(cfg[c]["policy"], t, a)  # noqa: E731
    assert level("simulation", "adp24_worker", action="state") == "read"
    assert level("simulation", "adp24_worker", action="start") == "critical"
    assert level("simulation", "adp24_worker") == "write"
    assert level("simulation", "adp24_run_task", task="train") == "write"
    assert level("fusion", "execute_python") == level("fusion", "delete_body") == "critical"
    assert level("fusion", "extrude") == "write"
    assert level("simulink", "set_param", critical_ack=True) == "critical"
    assert level("simulink", "set_param", critical_ack=False) == "write"
    assert level("matlab", "evaluate_matlab_code") == "critical"
    assert level("kicad", "some_new_tool") == "write"


def test_shipped_buttons_use_real_tools():
    """The quick buttons must name tools that exist in the engines in this repository."""
    cfg = json.loads((ROOT / "config" / "connectors.json").read_text())
    for cid, path in {"fusion": "engines/fusion-local/server/fusion360_mcp_server.py", "simulink": "engines/matlab/matlab_tools.py",
                      "simulation": "engines/simulation/aerora_mcp/server.py"}.items():
        text = (ROOT / path).read_text(encoding="utf-8")
        for a in cfg[cid]["actions"]:
            assert re.search(rf"\b{a['tool']}\b", text), a


def test_local_file_cannot_weaken_approval_rules(ws, tmp_path):
    (tmp_path / "connectors.local.json").write_text('{"kicad": {"command": "k.exe"}}')
    assert load_connectors(ws, tmp_path)["kicad"]["command"] == "k.exe"
    (tmp_path / "connectors.local.json").write_text('{"kicad": {"policy": {"read": ["*"]}}}')
    with pytest.raises(RuleError):
        load_connectors(ws, tmp_path)
