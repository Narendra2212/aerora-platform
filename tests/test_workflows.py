import asyncio
import hashlib
import json

import pytest

from aerora import firmware as fw, issues
from aerora.boards import Boards, compare
from aerora.hub import Hub
from aerora.services import Services
from aerora.store import RuleError
from stubs import Stub

ME = "human:me"
PCB = '(kicad_pcb\n\t(footprint "x"\n\t\t(property "Reference" "R1")\n\t)\n)'


def setup(store, **answers):
    hub = Hub(store, {})
    sv = Services(store, hub)
    for cid, answer in answers.items():
        hub.connectors[cid] = Stub(cid, answer)
    return sv, hub


async def finish(hub, tool, args=None, approve=True):
    run = await hub.request("agent:claude", "aerora", tool, args or {}, "test")
    if run["status"] == "pending":
        assert approve
        hub.decide(ME, run["id"], True, tool)
    if run["id"] in hub._tasks:
        await asyncio.wait([hub._tasks[run["id"]]], timeout=20)
    return hub.run(run["id"])


# ---- boards, repair and autopilot ----

@pytest.fixture
def design(store, ws, monkeypatch):
    """Errors are counted from the text of the board, so an edit changes the result, as with KiCad."""
    folder = ws / "hardware" / "esc"
    folder.mkdir()
    for name, text in (("b.kicad_pcb", PCB + "\nCLEARANCE CLEARANCE"), ("b.kicad_sch", "(kicad_sch)"), ("b.kicad_pro", "{}")):
        (folder / name).write_text(text)

    def cli(*args):
        args = list(map(str, args))
        out, text = args[args.index("-o") + 1], open(args[-1]).read()
        bad = [{"type": t.lower(), "severity": "error"} for t in text.split() if t in ("CLEARANCE", "SHORT")]
        json.dump({"violations": bad, "unconnected_items": [], "schematic_parity": []} if args[0] == "pcb" else {"sheets": [{"violations": []}]}, open(out, "w"))
    monkeypatch.setattr(Boards, "_cli", staticmethod(cli))
    monkeypatch.setattr("aerora.autopilot.find_cli", lambda: "kicad-cli")
    return folder / "b.kicad_pcb"


REL = "hardware/esc/b.kicad_pcb"


def test_compare_sees_a_new_kind_of_error():
    old, new = {"errors": 5, "error_types": {"clearance": 5}}, {"errors": 2, "error_types": {"clearance": 1, "short": 1}}
    assert compare(old, new)["worse"] == ["short (design rule): 0 to 1"]


def test_issues_follow_the_checks_but_only_a_person_closes(store, ws, design):
    boards = Boards(store)
    first = issues.check_design(store, boards, "system:checks", REL)
    ref, = first["issues"]["new"]
    assert store.get(ref)["data"]["area"] == "esc" and store.get(ref)["links"][0]["kind"] == "evidence"
    assert issues.check_design(store, boards, "system:checks", REL)["issues"]["still_open"] == [ref]
    design.write_text(PCB)
    assert issues.check_design(store, boards, "system:checks", REL)["issues"]["fixed"] == [ref]
    assert store.get(ref)["status"] == "fixed"
    with pytest.raises(RuleError, match="Only a person"):
        store.set_status("system:checks", ref, "closed")
    design.write_text(PCB + " CLEARANCE")
    assert issues.check_design(store, boards, "system:checks", REL)["issues"]["back"] == [ref]


def test_autopilot_waits_for_a_finished_save_and_checks_once(store, design):
    async def go():
        sv, hub = setup(store)
        sent = []
        sv.autopilot.alert = lambda p, t: sent.append(t)
        await sv.autopilot.tick()
        assert not sv.boards.latest(design)  # seen for the first time, so it may still be saving
        await sv.autopilot.tick()
        await sv.autopilot.tick()
        assert len(sv.autopilot.status()["history"]) == 1 and not sent
        design.write_text(PCB + " CLEARANCE SHORT")
        await sv.autopilot.tick()
        await sv.autopilot.tick()
        assert "Worse: short" in sv.autopilot.status()["history"][0]["text"] and len(sent) == 1
    asyncio.run(go())


def repair_to(store, design, text):
    """Start a repair, edit the copy to `text` and test it."""
    async def go():
        sv, hub = setup(store)
        begun = json.loads((await finish(hub, "start_repair", {"design": REL}))["result"])
        copy = store.workspace / next(p for p in begun["edit_these_copies"] if p.endswith("pcb"))
        copy.write_text(text)
        run = await finish(hub, "test_repair", {"repair_id": begun["repair_id"]})
        return sv, hub, begun["repair_id"], json.loads(run["result"]), copy
    return go()


def test_repair_is_applied_only_when_better(store, design):
    async def go():
        original = design.read_text()
        for text, why in ((PCB + " SHORT", "short"), (original.replace("R1", "R2").replace("CLEARANCE", "", 1), "parts on the board changed")):
            *_, result, _ = await repair_to(store, design, text)
            assert not result["ready_to_apply"] and why in str(result["worse"]) and design.read_text() == original
        sv, hub, rid, result, copy = await repair_to(store, design, PCB + " CLEARANCE")
        assert result["ready_to_apply"]
        checksum = result["next"].split("checksum ")[1].split(".")[0]
        assert (await finish(hub, "apply_repair", {"repair_id": rid, "checksum": checksum}))["status"] == "done"
        assert design.read_text() == PCB + " CLEARANCE" and sv.repairs.list()[0]["status"] == "applied"
        assert (store.workspace / "reports/repair" / rid / "original/b.kicad_pcb").read_text() == original
    asyncio.run(go())


def test_repair_is_undone_when_the_final_check_is_worse(store, design, monkeypatch):
    async def go():
        original = design.read_text()
        sv, hub, rid, result, copy = await repair_to(store, design, PCB)
        checksum = result["next"].split("checksum ")[1].split(".")[0]
        measure = Boards.measure
        monkeypatch.setattr(Boards, "measure", lambda *a: measure(*a) | {"unconnected": 3})
        run = await finish(hub, "apply_repair", {"repair_id": rid, "checksum": checksum})
        assert run["status"] == "failed" and "original is back" in run["result"] and design.read_text() == original
    asyncio.run(go())


def test_repair_refuses_stale_or_rule_changing_work(store, design):
    async def go():
        sv, hub, rid, result, copy = await repair_to(store, design, PCB)
        checksum = result["next"].split("checksum ")[1].split(".")[0]
        design.write_text(design.read_text() + " ")
        run = await finish(hub, "apply_repair", {"repair_id": rid, "checksum": checksum})
        assert "real design changed" in run["result"]
        copy.with_suffix(".kicad_pro").write_text('{"rules": "off"}')
        assert "may not change design rules" in (await finish(hub, "test_repair", {"repair_id": rid}))["result"]
        sv.repairs._save(sv.repairs._state(rid) | {"status": "applying"})
        (store.workspace / "reports/repair" / rid / "original").mkdir(exist_ok=True)
        (store.workspace / "reports/repair" / rid / "original/b.kicad_pcb").write_text("SAVED")
        sv.repairs.recover()
        assert design.read_text() == "SAVED"
    asyncio.run(go())


# ---- firmware ----

def test_scenario_results_are_judged_strictly():
    s = {"checks": [{"signal": "alt", "min": 1, "max": 5}]}
    ok = {"samples": 9, "nonfinite": 0, "min": 1, "max": 5}
    assert fw.evaluate(s, {"error": "", "checks": ok}) == []  # MATLAB writes a list of one as an object
    for bad in ({**ok, "max": 6}, {**ok, "samples": 0}, {**ok, "nonfinite": 1}, {**ok, "error": "not logged"}, {**ok, "min": None}):
        assert fw.evaluate(s, {"error": "", "checks": [bad]})
    assert fw.evaluate(s, {"error": "", "checks": []}) and fw.evaluate(s, {"error": "singular"})


def test_code_is_generated_only_for_the_model_that_passed(store, ws, tmp_path, monkeypatch):
    model = tmp_path / "fc.slx"
    model.write_bytes(b"v1")
    monkeypatch.setenv("AERORA_MODEL_PATH", str(model))
    value = {"max": 2}

    def matlab(tool, args):
        return {"sync_model": {"sha256": hashlib.sha256(model.read_bytes()).hexdigest()}, "codegen_build": {"success": True}, "verify_codegen_artifacts": {"success": True},
                "run_scenario": {"error": "", "checks": [{"samples": 5, "nonfinite": 0, "min": 0, "max": value["max"]}]}}[tool]

    async def go():
        sv, hub = setup(store, simulink=matlab)
        with pytest.raises(RuleError, match="after every firmware scenario"):
            await hub.request(ME, "simulink", "codegen_build", {}, "")
        run = await finish(hub, "firmware_regression")
        assert run["status"] == "failed" and "no pass criteria are set" in run["result"]
        assert not store.items("issue")  # a scenario that is not set up is a gap, not a firmware fault
        path = ws / "config" / "firmware_regression.json"
        cfg = json.loads(path.read_text(encoding="utf-8"))
        for s in cfg["scenarios"]:
            s["checks"] = [{"signal": "alt", "max": 3}]
            s["variables"] = [{"name": s["suggested_variable"], "value": 1}] if s["fault"] else []
        path.write_text(json.dumps(cfg), encoding="utf-8")
        assert "Run the firmware regression first" in (await finish(hub, "generate_code"))["result"]
        value["max"] = 9
        assert (await finish(hub, "firmware_regression"))["status"] == "failed" and len(store.items("issue")) == 7
        value["max"] = 2
        assert (await finish(hub, "firmware_regression"))["status"] == "done"
        assert {i["status"] for i in store.items("issue")} == {"fixed"}
        assert (await finish(hub, "generate_code"))["status"] == "done"
        model.write_bytes(b"v2")
        assert (await finish(hub, "generate_code"))["status"] == "failed"
        assert [t for t, _ in hub.connectors["simulink"].calls].count("codegen_build") == 1
    asyncio.run(go())


# ---- vision ----

def aws(miou="0.80", fail=None, state=None, slow=False, gate=True):
    state = state if state is not None else {"on": False}

    async def answer(tool, args):
        if tool == "aerora_status":
            return {"step1_gate": {"validated": gate}} if gate is not None else {}
        if tool == "adp24_worker":
            if args["action"] == "start":
                state["on"] = True
                if slow:
                    await asyncio.sleep(30)
            if args["action"] == "stop":
                state["on"] = False
            return {"state": "running" if state["on"] else "stopped"}
        if tool == "adp24_cost":
            return {"assumptions": {"worker_usd_per_hour": 2.5}}
        if tool == "adp24_run_task":
            state["n"] = state.get("n", 0) + 1
            return {"state": "DETACHED", "run_id": f"adp24_{args['task']}_{state['n']}"}
        task = args["run_id"]
        return {"state": "FINISHED", "run_id": task, "ADP24_TASK_STATUS": "FAIL" if fail and fail in task else "PASS", "DATASET_ID": f"ds-{task}",
                "log_tail": f"EVAL_STATUS=PASS ELIGIBLE=True MIOU={miou}"}
    return answer, state


BUDGET = {"scenes": 5, "seed": 3, "budget_usd": 5, "max_hours": 2}


def vision(store, answer):
    sv, hub = setup(store, simulation=answer)
    sv.vision.poll_s = sv.vision.stop_wait_s = 0
    return sv, hub


def test_vision_keeps_only_a_better_model_and_always_stops_the_worker(store):
    async def go():
        answer, state = aws()
        sv, hub = vision(store, answer)
        assert "Create the fixed test set" in (await finish(hub, "vision_pipeline", BUDGET | {"purpose": "train"}))["result"]
        assert (await finish(hub, "vision_pipeline", BUDGET | {"purpose": "create test set"}))["status"] == "done"
        assert (await finish(hub, "vision_pipeline", BUDGET | {"purpose": "train"}))["status"] == "done"
        best = store.setting("vision.champion")
        assert best["miou"] == 0.8 and not state["on"] and store.setting("vision.gpu_on") is None
        for miou, fail in (("0.79", None), ("0.95", "evaluate")):
            hub.connectors["simulation"].answer = aws(miou, fail, state)[0]
            run = await finish(hub, "vision_pipeline", BUDGET | {"purpose": "train"})
            assert run["status"] == ("failed" if fail else "done") and store.setting("vision.champion") == best and not state["on"]
        hub.connectors["simulation"].answer = aws(state=state)[0]
        assert (await finish(hub, "vision_pipeline", BUDGET | {"purpose": "smoke test"}))["status"] == "done"
        assert store.setting("vision.champion") == best
        assert "Keep it" in (await finish(hub, "vision_pipeline", BUDGET | {"purpose": "create test set"}))["result"]
        assert "at least 20" in (await finish(hub, "vision_pipeline", BUDGET | {"purpose": "train", "budget_usd": 0.1}))["result"]
    asyncio.run(go())


def test_vision_does_not_pay_for_real_data_before_the_simulator_check_passed(store):
    async def go():
        for gate in (False, None):  # failed, and unknown
            answer, state = aws(gate=gate)
            sv, hub = vision(store, answer)
            store.save_setting("vision.test_set", None)
            assert "sensor check has not passed" in (await finish(hub, "vision_pipeline", BUDGET | {"purpose": "create test set"}))["result"]
            store.save_setting("vision.test_set", {"dataset": "exam", "seed": 990001})
            assert "sensor check has not passed" in (await finish(hub, "vision_pipeline", BUDGET | {"purpose": "train"}))["result"]
            assert {t for t, _ in hub.connectors["simulation"].calls} == {"aerora_status"}  # the worker was never started
            assert (await finish(hub, "vision_pipeline", BUDGET | {"purpose": "smoke test"}))["status"] == "done"
    asyncio.run(go())


def test_vision_stops_the_worker_at_the_limit_on_stop_and_after_a_crash(store, monkeypatch):
    async def go():
        monkeypatch.setattr("aerora.vision.RESERVE_S", 0)
        answer, state = aws(slow=True)
        sv, hub = vision(store, answer)
        run = await finish(hub, "vision_pipeline", BUDGET | {"purpose": "smoke test", "budget_usd": 0.0005})
        assert "spending limit" in run["result"] and not state["on"]
        run = await hub.request(ME, "aerora", "vision_pipeline", BUDGET | {"purpose": "smoke test"}, "")
        hub.decide(ME, run["id"], True, "vision_pipeline")
        while not state["on"]:
            await asyncio.sleep(0.01)
        await hub.close()  # the app is closed while the worker is on
        assert not state["on"] and hub.run(run["id"])["status"] == "failed"
        state["on"] = True
        store.save_setting("vision.gpu_on", {"run": 1})
        await sv.start()
        await sv._recovery
        assert not state["on"] and store.setting("vision.gpu_on") is None
        await sv.stop()
    asyncio.run(go())


def test_worker_that_does_not_stop_raises_an_alarm(store):
    async def go():
        sv, hub = vision(store, lambda tool, args: {"state": "running"})
        sent = []
        sv.vision.alert = lambda p, t: sent.append(p)
        store.save_setting("vision.gpu_on", {"run": 1})
        assert not await sv.vision.stop_worker() and sent == ["urgent"] and store.setting("vision.gpu_on")
    asyncio.run(go())


# ---- CAD ----

class FakeFusion:
    """Runs the generated scripts against a small copy of Fusion's objects."""

    def __init__(self, breaks_at=None):
        from types import SimpleNamespace as N
        self.params = {"arm_length": N(name="arm_length", expression="800 mm")}
        fusion, error = self, "ERROR"

        class Item:
            name = "Extrude1"

            @property
            def healthState(self):
                return error if fusion.params["arm_length"].expression == breaks_at else "OK"
        users = type("P", (list,), {"itemByName": lambda s, n: fusion.params[n]})(self.params.values())
        exporter = N(createSTEPExportOptions=lambda path, comp: path, execute=lambda path: bool(open(path, "w").write("ISO-10303-21;")))
        mass = N(mass=17.5, volume=9.0, centerOfMass=N(x=1.0, y=0.0, z=-2.0))
        self.globals = {"json": json, "app": N(activeDocument=N(name="Frame v3")), "adsk": N(fusion=N(FeatureHealthStates=N(ErrorFeatureHealthState=error), CalculationAccuracy=N(HighCalculationAccuracy=1))),
                        "design": N(userParameters=users, computeAll=lambda: None, timeline=N(count=1, item=lambda i: Item()), exportManager=exporter), "rootComp": N(getPhysicalProperties=lambda a: mass)}

    def __call__(self, tool, args):
        assert tool == "execute_python"
        scope = dict(self.globals)
        exec(args["code"], scope)
        return {"return_value": scope["__return__"]}


def test_cad_update_stays_in_limits_and_feeds_the_balance(store):
    async def go():
        cad = FakeFusion(breaks_at="900 mm")
        sv, hub = setup(store, fusion=cad)
        change = lambda v: finish(hub, "update_cad", {"parameters": {"arm_length": v}})  # noqa: E731
        assert "not in the CAD parameter table" in (await change("810 mm"))["result"]
        store.create(ME, "parameter", "Arm", data={"fusion_name": "arm_length", "value": 800, "unit": "mm", "minimum": 700, "maximum": 950})
        assert "from 700 to 950" in (await change("1200 mm"))["result"]
        assert "a number and a unit" in (await change("__import__('os')"))["result"]
        run = await change("900 mm")
        assert "old values were put back" in run["result"] and cad.params["arm_length"].expression == "800 mm"
        run = await change("820 mm")
        assert run["status"] == "done", run["result"]
        item, = store.items("mass")
        assert cad.params["arm_length"].expression == "820 mm" and item["data"]["mass_kg"] == 17.5 and item["data"]["x_mm"] == 10 and item["status"] == "calculated"
        assert {e["title"].split(": ")[1] for e in store.items("evidence")} == {"STEP export", "parameters, mass and centre of gravity"}
    asyncio.run(go())
