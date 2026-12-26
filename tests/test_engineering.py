"""System design, analysis, bench data, flashing and hardware-in-the-loop."""
import asyncio
import json
import math
import socket
import threading
import time

import pytest

from aerora import analysis, bench, design
from aerora.hil import evaluate, moves, play
from aerora.store import RuleError
from test_workflows import ME, finish, setup

DESIGN = {"takeoff_mass_kg": 24, "rotors": 6, "propeller_diameter_m": 0.8, "figure_of_merit": 0.7, "motor_efficiency": 0.85, "esc_efficiency": 0.95, "max_thrust_per_rotor_n": 90,
          "cells_series": 12, "cell_voltage_v": 3.7, "battery_capacity_ah": 30, "battery_resistance_mohm": 20, "required_thrust_ratio": 1.8, "required_endurance_min": 5}


# ---- system design ----

def test_design_adds_up_and_names_what_is_missing(store):
    d = design.compute(store, store.create(ME, "design", "V1", data=DESIGN))
    hover = 24 * 9.80665 / 6
    ideal = hover ** 1.5 / math.sqrt(2 * 1.225 * math.pi * 0.16)
    assert d["hover_thrust_per_rotor_n"] == pytest.approx(hover, abs=0.01)
    assert d["propulsion_w"] == pytest.approx(6 * ideal / (0.7 * 0.85 * 0.95), rel=0.002)
    volts, amps = d["hover_voltage_v"], d["hover_current_a"]
    assert volts * amps == pytest.approx(d["hover_power_w"], rel=0.005)
    assert d["thrust_ratio"] == pytest.approx(2.29, abs=0.01) and d["thrust_ratio_one_motor_out"] == pytest.approx(1.53, abs=0.01)
    assert not d["missing"]
    empty = store.create(ME, "design", "Empty")
    assert "the number of rotors" in design.compute(store, empty)["missing"]
    with pytest.raises(RuleError, match="not complete"):
        store.set_status(ME, empty["ref"], "approved")


def test_a_battery_that_is_too_weak_is_not_hidden(store):
    d = design.compute(store, store.create(ME, "design", "Weak", data=DESIGN | {"battery_resistance_mohm": 400}))
    assert "endurance_min" not in d and any("battery that can deliver" in m for m in d["missing"]) and d["verdict"] != "meets its limits"


def test_rails_and_wires(store):
    store.create(ME, "load", "Computer", data={"rail": "5V", "voltage_v": 5, "power_w": 20, "peak_w": 40})
    store.create(ME, "load", "Regulator", data={"rail": "5V", "voltage_v": 5, "power_w": 30, "role": "supply"})
    rail, = design.loads(store, "")["rails"]
    assert rail["problems"] == ["the peak load is above the supply"] and rail["mean_w"] == 20
    for title in ("A", "B"):
        store.create(ME, "interface", title, data={"from_unit": "FC", "to_unit": "ESC", "type": "power", "connector": "J1", "pins": "1,2", "current_a": 60, "wire_awg": 14, "length_m": 1, "voltage_v": 44})
    a, b = design.interfaces(store)["rows"]
    assert a["density_a_mm2"] == pytest.approx(28.8, abs=0.2) and any("also used by IFC-002" in p for p in a["problems"])


# ---- analysis ----

def test_first_order_sums(store):
    r = analysis.compute(store, "arm", {"length_mm": 500, "outer_mm": 30, "wall_mm": 2, "thrust_n": 60, "stress_factor": 1}, "Aluminium 6061-T6")["result"]
    second = math.pi / 64 * (0.03 ** 4 - 0.026 ** 4)
    assert r["stress_mpa"] == pytest.approx(120 * 0.5 * 0.015 / second / 1e6, abs=0.1)
    assert r["ok"] == (r["margin_of_safety"] >= 0)
    hot = analysis.compute(store, "heat", {"loss_w": 5, "resistance_c_per_w": 10, "limit_c": 85})
    assert hot["result"]["temperature_c"] == 95 and not hot["result"]["ok"]
    rec = analysis.save(store, ME, "Regulator heat", "electronics", hot)
    assert rec["data"]["result"].startswith("Does not meet") and rec["links"][0]["kind"] == "evidence"
    with pytest.raises(RuleError, match="Choose a material"):
        analysis.compute(store, "arm", {"length_mm": 500, "outer_mm": 30, "wall_mm": 2, "thrust_n": 60})
    with pytest.raises(RuleError, match="needed as a number"):
        analysis.compute(store, "heat", {"loss_w": "x"})


# ---- bench ----

def test_motor_test_feeds_the_design(store, ws):
    rows = ["Throttle (%),Thrust (kgf),Voltage (V),Current (A)"] + [f"{t},{t * 0.09},44,{t * 0.5}" for t in (20, 40, 60, 80, 100) for _ in range(3)]
    (ws / "motor.csv").write_text("\n".join(rows))
    r = bench.record(store, ME, "motor", "motor.csv")
    assert r["result"]["max_thrust_n"] == pytest.approx(9 * 9.80665, abs=0.01) and len(r["result"]["curve"]) == 5
    assert "calibration is not known" in r["warnings"][0]
    d = design.compute(store, store.create(ME, "design", "V2", data=DESIGN | {"thrust_curve": r["evidence"], "max_thrust_per_rotor_n": 200}))
    assert d["thrust_ratio"] == pytest.approx(2.25, abs=0.01)  # the test limits the claim
    assert any("bench test" in n for n in d["notes"])


def test_battery_test_updates_the_pack(store, ws):
    bat = store.create(ME, "battery", "Pack 1", data={"serial_number": "P1", "capacity_ah": 10})["ref"]
    lines = ["time_s,voltage_v,current_a"] + [f"{t},{50 - (0.02 * 20 if 10 <= t <= 1810 else 0)},{20 if 10 <= t <= 1810 else 0}" for t in range(0, 1821)]
    (ws / "pack.csv").write_text("\n".join(lines))
    r = bench.record(store, ME, "battery", "pack.csv", bat)
    assert r["result"]["capacity_ah"] == pytest.approx(10, abs=0.02) and r["result"]["resistance_mohm"] == pytest.approx(20, abs=0.1)
    assert store.get(bat)["data"]["measured_capacity_ah"] == r["result"]["capacity_ah"]


def test_hot_esc_opens_an_issue(store, ws):
    (ws / "esc.csv").write_text("time_s,voltage_v,current_a,temperature_c\n" + "\n".join(f"{t},44,30,{40 + t * 0.1}" for t in range(200)))
    r = bench.record(store, ME, "esc", "esc.csv", "ESC-7X")
    assert r["result"]["last_minute_rise_c"] == pytest.approx(6, abs=0.2) and len(r["issues"]["new"]) == 1
    (ws / "bad.csv").write_text("a,b\n1,2\n")
    with pytest.raises(RuleError, match="none of these columns"):
        bench.record(store, ME, "esc", "bad.csv")


# ---- flashing ----

FLASH = {"target": "esc", "probe": "ABC123", "purpose": "bench", "propellers_removed": True, "power_stage_off": True}


def debugger(tool, args):
    return {"list_probes": "Found 1 debug probe(s):\n\n1. STLink V3\n   Serial: ABC123\n", "connect": "Connected\nSession ID: s-1\n", "flash_program": "Done\nVerification: Passed\n"}.get(tool, "ok")


def image(store, ws, name="esc.elf"):
    (ws / name).write_bytes(b"\x7fELF firmware")
    return store.add_evidence(ME, name, "ESC firmware")["ref"]


def test_flash_is_checked_recorded_and_the_only_way(store, ws):
    sv, hub = setup(store, debugger=debugger)
    ev = image(store, ws)
    part = store.create(ME, "component", "ESC 1", data={"serial_number": "E1"})["ref"]
    run = asyncio.run(finish(hub, "flash_board", FLASH | {"image": ev, "component": part}))
    assert run["status"] == "done", run["result"]
    assert [c[0] for c in hub.connectors["debugger"].calls] == ["list_probes", "connect", "flash_program", "reset", "disconnect"]
    assert store.get(part)["data"]["firmware"]["image"] == ev and sv.flasher.status()["history"][0]["result"] == "verified"

    async def around():
        await hub.request(ME, "debugger", "flash_program", {})
    with pytest.raises(RuleError, match="flash_board"):
        asyncio.run(around())


def test_flash_refuses_what_is_not_safe(store, ws):
    _, hub = setup(store, debugger=debugger)
    ev = image(store, ws)
    go = lambda **a: asyncio.run(finish(hub, "flash_board", FLASH | {"image": ev} | a))  # noqa: E731
    assert "Remove the propellers" in go(propellers_removed=False)["result"]
    assert "Connect exactly one probe" in go(probe="OTHER1")["result"]
    assert "Name the signed release" in go(purpose="release")["result"]
    (ws / "esc.elf").write_bytes(b"changed")
    assert go()["status"] == "failed"
    assert "flash_program" not in [c[0] for c in hub.connectors["debugger"].calls]


def test_a_half_written_board_is_called_that(store, ws):
    sv, hub = setup(store, debugger=lambda t, a: "Verification: Failed" if t == "flash_program" else debugger(t, a))
    run = asyncio.run(finish(hub, "flash_board", FLASH | {"image": image(store, ws)}))
    assert run["status"] == "failed" and "partly written" in run["result"] and sv.flasher.status()["history"][0]["result"] == "failed"
    assert hub.connectors["debugger"].calls[-1][0] == "disconnect"


# ---- hardware in the loop ----

def test_checks_need_data_and_limits():
    s = {"checks": [{"message": "ATTITUDE", "field": "roll", "min": -0.1, "max": 0.1}]}
    assert evaluate(s, {}, 5) == ["ATTITUDE.roll: no message in the time window"]
    assert not evaluate(s, {"ATTITUDE": [(1, {"roll": 0.05})]}, 5)
    assert "maximum was 0.3" in evaluate(s, {"ATTITUDE": [(1, {"roll": 0.3})]}, 5)[0]
    assert "not a number" in evaluate(s, {"ATTITUDE": [(1, {"roll": float("nan")})]}, 5)[0]
    assert moves([{"message": "COMMAND_LONG", "fields": {"command": 400}}]) and not moves([{"message": "COMMAND_LONG", "fields": {"command": 512}}])


@pytest.fixture
def board():
    """A flight controller that sends real MAVLink over the local network."""
    from pymavlink import mavutil
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    state, stop = {"mode": 0, "roll": 0.0}, threading.Event()

    def fly():
        link = mavutil.mavlink_connection(f"udpout:127.0.0.1:{port}", source_system=1, source_component=1)
        while not stop.wait(0.1):
            link.mav.heartbeat_send(2, 12, state["mode"], 0, 4)
            link.mav.attitude_send(int(time.monotonic() * 1000) % 2**31, state["roll"], 0, 0, 0, 0, 0)
        link.close()
    t = threading.Thread(target=fly)
    t.start()
    yield f"udpin:127.0.0.1:{port}", state
    stop.set()
    t.join()


def scenarios(ws, *rows):
    (ws / "config" / "hil.json").write_text(json.dumps({"scenarios": rows}))


LEVEL = {"name": "Level", "about": "", "duration_s": 1, "checks": [{"message": "HEARTBEAT", "min_rate_hz": 5}, {"message": "ATTITUDE", "field": "roll", "min": -0.1, "max": 0.1}]}
HIL = {"propellers_removed": True, "motor_power_off": True}


def test_hil_over_a_real_link(store, ws, board):
    address, state = board
    sv, hub = setup(store)
    scenarios(ws, LEVEL)
    run = asyncio.run(finish(hub, "hil_test", HIL | {"connection": address}))
    assert run["status"] == "done", run["result"]
    assert sv.hil.status()["last"]["passed"] and sv.hil.status()["current"]
    state["roll"] = 0.5
    run = asyncio.run(finish(hub, "hil_test", HIL | {"connection": address}))
    assert run["status"] == "failed" and "maximum was 0.5" in run["result"]
    issue, = store.items("issue")
    assert issue["data"]["severity"] == "critical"
    state["roll"] = 0.0
    asyncio.run(finish(hub, "hil_test", HIL | {"connection": address}))
    assert store.get(issue["ref"])["status"] == "fixed"


def test_hil_refuses_an_armed_board_and_open_scenarios(store, ws, board):
    address, state = board
    state["mode"] = 128
    with pytest.raises(RuleError, match="armed"):
        play(address, 115200, LEVEL, threading.Event())
    _, hub = setup(store)
    scenarios(ws, {**LEVEL, "checks": []})
    assert "not set up" in asyncio.run(finish(hub, "hil_test", HIL | {"connection": address}))["result"]
    scenarios(ws, {**LEVEL, "inputs": [{"at_s": 0, "message": "PARAM_SET", "fields": {}}]})
    assert "may not send" in asyncio.run(finish(hub, "hil_test", HIL | {"connection": address}))["result"]
    scenarios(ws, {**LEVEL, "motor_power_off": True, "inputs": [{"at_s": 0, "message": "COMMAND_LONG", "fields": {"command": 400}}]})
    assert "disconnect the motor power" in asyncio.run(finish(hub, "hil_test", {"connection": address, "propellers_removed": True, "motor_power_off": False}))["result"]
