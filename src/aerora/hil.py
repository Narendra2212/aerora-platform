"""Hardware-in-the-loop tests: talks MAVLink to a flight controller on the bench, injects inputs and checks the answers."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import math
import os
import re
import threading
import time

from . import issues
from .store import RuleError, sha256

# Messages that can spin a motor or move a servo. They need a scenario that says so, and no motor power.
MOVES = {"RC_CHANNELS_OVERRIDE", "MANUAL_CONTROL", "SET_ATTITUDE_TARGET", "SET_POSITION_TARGET_LOCAL_NED", "SET_POSITION_TARGET_GLOBAL_INT", "SET_ACTUATOR_CONTROL_TARGET", "ACTUATOR_CONTROL_TARGET",
         "HIL_ACTUATOR_CONTROLS", "HIL_CONTROLS", "MISSION_ITEM", "MISSION_ITEM_INT", "MISSION_COUNT", "SET_MODE"}
COMMANDS_THAT_MOVE = {21, 22, 176, 183, 184, 187, 209, 300, 310, 400}  # land, take-off, mode, servo, actuator, motor test, mission start, actuator test, arm
LINK = re.compile(r"COM\d{1,3}|/dev/(tty|cu)[\w./-]+|(udp|udpin|udpout|tcp|tcpin):[\w.-]+:\d{1,5}")
NEVER = {"FILE_TRANSFER_PROTOCOL", "SERIAL_CONTROL", "SETUP_SIGNING", "PARAM_SET"}


def moves(inputs) -> bool:
    return any(i["message"] in MOVES or (i["message"] in ("COMMAND_LONG", "COMMAND_INT") and i["fields"].get("command") in COMMANDS_THAT_MOVE) for i in inputs)


def missing_setup(s: dict) -> str | None:
    if not s.get("checks"):
        return "no pass criteria are set"
    if any(c.get("min") is None and c.get("max") is None and c.get("min_rate_hz") is None for c in s["checks"]):
        return "a check has no limit"
    if moves(s.get("inputs", [])) and not s.get("motor_power_off"):
        return "it can spin a motor, so it must set motor_power_off"
    return None


def evaluate(scenario: dict, seen: dict[str, list], duration: float) -> list[str]:
    """`seen` maps a message name to its (time, fields). An empty list means that the scenario passed."""
    problems = []
    for c in scenario["checks"]:
        name, after, until = c.get("label") or f"{c['message']}.{c.get('field', '')}".rstrip("."), c.get("after_s", 0), c.get("until_s", duration)
        rows = [(t, m) for t, m in seen.get(c["message"], []) if after <= t <= until]
        if not rows:
            problems.append(f"{name}: no message in the time window")
            continue
        rate = len(rows) / max(until - after, 1e-6)
        if c.get("min_rate_hz") is not None and rate < c["min_rate_hz"]:
            problems.append(f"{name}: {rate:.1f} messages per second, limit {c['min_rate_hz']:g}")
        if c.get("min") is None and c.get("max") is None:
            continue
        values = [m.get(c.get("field")) for _, m in rows]
        if any(not isinstance(v, (int, float)) or not math.isfinite(v) for v in values):
            problems.append(f"{name}: a value is missing or is not a number")
            continue
        low, high = min(values), max(values)
        if c.get("min") is not None and low < c["min"]:
            problems.append(f"{name}: minimum was {low:g}, limit {c['min']:g}")
        if c.get("max") is not None and high > c["max"]:
            problems.append(f"{name}: maximum was {high:g}, limit {c['max']:g}")
    return problems


def play(connection: str, baud: int, scenario: dict, stop: threading.Event, wait_s: float = 15) -> tuple[dict, dict]:
    """Run one scenario on the bench. Returns the received messages and who answered."""
    os.environ.setdefault("MAVLINK20", "1")
    from pymavlink import mavutil
    try:
        link = mavutil.mavlink_connection(connection, baud=baud, source_system=255, source_component=190)
    except Exception as e:  # noqa: BLE001 - pyserial and sockets raise many types
        raise RuleError(f"Could not open {connection}: {e}") from None
    try:
        beat, until = None, time.monotonic() + wait_s
        while beat is None:
            if stop.is_set():
                raise RuleError("Stopped")
            if time.monotonic() > until:
                raise RuleError(f"No heartbeat from a flight controller on {connection}")
            beat = link.recv_match(type="HEARTBEAT", blocking=True, timeout=0.5)
            if beat and beat.get_srcSystem() == 255:
                beat = None  # another ground station
        system, component = beat.get_srcSystem(), beat.get_srcComponent()
        if beat.base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED:
            raise RuleError("The flight controller is armed. Disarm it before a bench test")
        seen, start = {}, time.monotonic()
        waiting = sorted(scenario.get("inputs", []), key=lambda i: i["at_s"])
        while (t := time.monotonic() - start) < scenario["duration_s"]:
            if stop.is_set():
                raise RuleError("Stopped")
            while waiting and waiting[0]["at_s"] <= t:
                i = waiting.pop(0)
                encode = getattr(link.mav, f"{i['message'].lower()}_send", None)
                if not encode:
                    raise RuleError(f"MAVLink has no message {i['message']}")
                fields = dict(i["fields"])
                if i.get("addressed", "target_system" in fields or i["message"] in ("COMMAND_LONG", "COMMAND_INT")):
                    fields |= {"target_system": system, "target_component": component}
                try:
                    encode(**fields)
                except Exception as e:  # noqa: BLE001 - a wrong field in the scenario file
                    raise RuleError(f"{i['message']} could not be sent: {e}") from None
            m = link.recv_match(blocking=True, timeout=0.05)
            if m and m.get_type() != "BAD_DATA" and m.get_srcSystem() == system:
                seen.setdefault(m.get_type(), []).append((round(time.monotonic() - start, 3), m.to_dict()))
        return seen, {"system": system, "component": component, "autopilot": beat.autopilot, "type": beat.type}
    finally:
        link.close()


class Hil:
    def __init__(self, store, hub):
        self.store, self.hub = store, hub

    def config(self):
        path = self.store.workspace / "config" / "hil.json"
        return json.loads(path.read_text(encoding="utf-8")), sha256(path)

    def status(self) -> dict:
        config, digest = self.config()
        last = self.store.setting("hil.last")
        return {"scenarios": [{"name": s["name"], "about": s["about"], "missing": missing_setup(s), "moves": moves(s.get("inputs", []))} for s in config["scenarios"]], "last": last, "current": bool(last and last["config_sha256"] == digest)}

    async def run(self, run_id, a) -> dict:
        config, digest = self.config()
        if not LINK.fullmatch(a["connection"]):
            raise RuleError("Use a serial port such as COM5, or an address such as udpin:0.0.0.0:14550")
        ready = [s for s in config["scenarios"] if not a.get("scenario") or s["name"] == a["scenario"]]
        if not ready:
            raise RuleError(f"Unknown scenario '{a['scenario']}'")
        if not a["propellers_removed"] or (any(moves(s.get("inputs", [])) for s in ready) and not a["motor_power_off"]):
            raise RuleError("Remove the propellers and disconnect the motor power first. Then say so in the request")
        if bad := [i["message"] for s in ready for i in s.get("inputs", []) if i["message"] in NEVER]:
            raise RuleError(f"A bench scenario may not send {', '.join(bad)}")
        results, board = [], None
        for s in ready:
            if gap := missing_setup(s):
                results.append({"name": s["name"], "status": "not set up", "problems": [gap]})
                continue
            self.hub.progress(run_id, f"Running {s['name']} for {s['duration_s']} s")
            stop = threading.Event()
            try:
                seen, board = await asyncio.to_thread(play, a["connection"], int(a.get("baud") or 115200), s, stop)
            except RuleError as e:
                results.append({"name": s["name"], "status": "failed", "problems": [str(e)]})
                break  # without a link, the rest would fail for the same reason
            except asyncio.CancelledError:
                stop.set()  # the bench thread closes the port itself
                raise
            problems = evaluate(s, seen, s["duration_s"])
            results.append({"name": s["name"], "status": "failed" if problems else "passed", "problems": problems, "messages": {k: len(v) for k, v in sorted(seen.items())}})
            self.hub.progress(run_id, f"{s['name']}: {results[-1]['status']}")
        if self.config()[1] != digest:
            raise RuleError("The scenarios changed during the run. Run it again")
        passed = len(results) == len(ready) and all(r["status"] == "passed" for r in results)
        stamp = f"{dt.datetime.now():%Y%m%d-%H%M%S-%f}"
        out = self.store.workspace / "reports" / "hil" / stamp / "hil.json"
        out.parent.mkdir(parents=True)
        report = {"at": f"{dt.datetime.now().astimezone().isoformat(timespec='seconds')}", "config_sha256": digest, "image": a.get("image"), "board": board, "passed": passed, "results": results}
        out.write_text(json.dumps(report, indent=1), encoding="utf-8")
        ev = self.store.add_evidence("system:hil", out.relative_to(self.store.workspace), f"Hardware-in-the-loop run {stamp}", [a["image"]] if a.get("image") else [], origin="Bench")["ref"]
        done = {"new": [], "back": [], "fixed": [], "still_open": []}
        for r in results:
            if r["status"] != "not set up":
                found = {r["name"]: (f"Bench scenario fails: {r['name']}", "critical", "; ".join(r["problems"]))} if r["status"] == "failed" else {}
                for k, v in issues.sync(self.store, "system:hil", f"hil:{r['name']}", "firmware", found, ev, "Hardware-in-the-loop test").items():
                    done[k] += v
        self.store.save_setting("hil.last", report | {"evidence": ev, "all": not a.get("scenario")})
        if not passed:
            raise RuleError("Not passed. " + "; ".join(f"{r['name']}: {r['status']} ({', '.join(r['problems'])})" for r in results if r["status"] != "passed"))
        return {"passed": True, "evidence": ev, "issues": done}

    def register(self, wf):
        yes, text = {"type": "boolean"}, {"type": "string"}
        wf.add("hil_test", "critical", "Run the scenarios in config/hil.json against a flight controller on the bench. The connection is a MAVLink address such as COM5 or udpin:0.0.0.0:14550.",
               {"connection": {"type": "string", "minLength": 3}, "baud": {"type": "integer", "minimum": 1200, "maximum": 3000000}, "scenario": text, "image": text, "propellers_removed": yes, "motor_power_off": yes}, self.run,
               ["connection", "propellers_removed", "motor_power_off"])
