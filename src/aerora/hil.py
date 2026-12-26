"""Hardware-in-the-loop tests: talks MAVLink to a flight controller on the bench, injects inputs and checks the answers."""
from __future__ import annotations

import asyncio
import contextlib
import csv
import datetime as dt
import json
import math
import os
import re
import threading
import time

from . import hilsim, issues
from .store import RuleError, sha256

# Messages that can spin a motor or move a servo. They need a scenario that says so, and no motor power.
MOVES = {"RC_CHANNELS_OVERRIDE", "MANUAL_CONTROL", "SET_ATTITUDE_TARGET", "SET_POSITION_TARGET_LOCAL_NED", "SET_POSITION_TARGET_GLOBAL_INT", "SET_ACTUATOR_CONTROL_TARGET", "ACTUATOR_CONTROL_TARGET",
         "HIL_ACTUATOR_CONTROLS", "HIL_CONTROLS", "MISSION_ITEM", "MISSION_ITEM_INT", "MISSION_COUNT", "SET_MODE"}
COMMANDS_THAT_MOVE = {21, 22, 176, 183, 184, 187, 209, 300, 310, 400}  # land, take-off, mode, servo, actuator, motor test, mission start, actuator test, arm
LINK = re.compile(r"COM\d{1,3}|/dev/(tty|cu)[\w./-]+|(udp|udpin|udpout|tcp|tcpin):[\w.-]+:\d{1,5}")
NEVER = {"FILE_TRANSFER_PROTOCOL", "SERIAL_CONTROL", "SETUP_SIGNING", "PARAM_SET"}


def moves(inputs) -> bool:
    return any(i["message"] in MOVES or (i["message"] in ("COMMAND_LONG", "COMMAND_INT") and i["fields"].get("command") in COMMANDS_THAT_MOVE) for i in inputs)


def missing_setup(s: dict, config: dict | None = None) -> str | None:
    """`config` is given for a simulated flight."""
    if config is not None and (gap := hilsim.missing(config, s)):
        return gap
    if not s.get("checks"):
        return "no pass criteria are set"
    if any(c.get("min") is None and c.get("max") is None and c.get("min_rate_hz") is None for c in s["checks"]):
        return "a check has no limit"
    if config is None and moves(s.get("inputs", [])) and not s.get("motor_power_off"):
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


def _send(link, i, system, component):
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


def _fly(link, mavutil, craft, scenario, system, component, stop) -> dict:
    """One simulated flight in real time. The board flies the model through its own motor commands."""
    hz, on = craft.v["sensor_hz"], mavutil.mavlink.MAV_MODE_FLAG_HIL_ENABLED
    waiting, seen, start = sorted(scenario["inputs"], key=lambda i: i["at_s"]), {}, time.monotonic()
    tick = heard = 0
    keep = lambda name, row: seen.setdefault(name, []).append((round(craft.t, 3), row))  # noqa: E731
    try:
        while tick < scenario["duration_s"] * hz:
            if stop.is_set():
                raise RuleError("Stopped")
            now = time.monotonic() - start
            if now - tick / hz > 0.25:
                raise RuleError("This computer or the link was too slow to simulate in real time. Close other programs or lower sensor_hz")
            if (rest := tick / hz - now) > 0:
                time.sleep(rest)
            craft.advance(tick / hz)
            if tick and craft.t - heard > 0.5:  # a silent board is a dead motor controller
                craft.set_motors([0.0] * len(craft.command))
            link.mav.hil_sensor_send(**craft.sensor_message())
            if tick % max(1, hz // 10) == 0:
                link.mav.hil_gps_send(**craft.gps_message())
            if tick % max(1, hz // 20) == 0:
                keep("SIM", craft.truth())
            if tick % hz == 0 and not craft.link_lost:
                link.mav.heartbeat_send(mavutil.mavlink.MAV_TYPE_GCS, mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 4)
            while waiting and waiting[0]["at_s"] <= craft.t:
                i = waiting.pop(0)
                if not craft.link_lost:
                    _send(link, i, system, component)
            while (m := link.recv_match(blocking=False)) is not None:
                kind = m.get_type()
                if kind == "BAD_DATA" or m.get_srcSystem() != system:
                    continue
                if kind == "HIL_ACTUATOR_CONTROLS":
                    heard = craft.t
                    craft.set_motors(m.controls)
                elif kind == "HEARTBEAT" and m.get_srcComponent() == component and not m.base_mode & on:
                    raise RuleError("The board left its simulation mode during the flight")
                elif kind == "ATTITUDE":
                    roll, pitch = craft.truth()["roll_deg"], craft.truth()["pitch_deg"]
                    keep("SIM_ATTITUDE_ERROR", {"degrees": max(abs(math.degrees(m.roll) - roll), abs(math.degrees(m.pitch) - pitch))})
                elif kind == "GLOBAL_POSITION_INT":
                    keep("SIM_HEIGHT_ERROR", {"metres": abs(m.relative_alt / 1000 - craft.truth()["altitude_m"])})
                keep(kind, m.to_dict())
            tick += 1
    finally:
        for _ in range(3):  # disarm at once, whatever happened
            with contextlib.suppress(OSError):  # keep the first error if the link is gone
                link.mav.command_long_send(system, component, 400, 0, 0, 21196, 0, 0, 0, 0, 0)
            time.sleep(0.05)
    return seen


def flight_problems(craft, seen, scenario) -> list[str]:
    """What is wrong in any simulated flight, whatever its own checks say."""
    if not seen.get("HIL_ACTUATOR_CONTROLS"):
        return ["the board sent no HIL_ACTUATOR_CONTROLS, so it did not fly the simulated aircraft"]
    if craft.crash and not scenario.get("may_crash"):
        return [f"the simulated aircraft {craft.crash}"]
    return [] if craft.flown else ["the simulated aircraft never took off"]


def play(connection: str, baud: int, scenario: dict, stop: threading.Event, wait_s: float = 15, craft=None) -> tuple[dict, dict]:
    """Run one scenario on the bench. Returns the received messages and who answered. With `craft`, the board flies that simulated aircraft."""
    if craft and not re.match("udp|tcp", connection) and baud < (need := craft.v["sensor_hz"] * 770 + 5100):
        raise RuleError(f"{baud} baud is too slow for {craft.v['sensor_hz']} sensor messages per second. Use at least {need} baud, or lower sensor_hz")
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
        who = {"system": system, "component": component, "autopilot": beat.autopilot, "type": beat.type}
        if craft:
            if not beat.base_mode & mavutil.mavlink.MAV_MODE_FLAG_HIL_ENABLED:
                raise RuleError("The board does not report simulation mode (MAV_MODE_FLAG_HIL_ENABLED). Nothing was sent. Load firmware with this mode and turn it on")
            return _fly(link, mavutil, craft, scenario, system, component, stop), who
        seen, start = {}, time.monotonic()
        waiting = sorted(scenario.get("inputs", []), key=lambda i: i["at_s"])
        while (t := time.monotonic() - start) < scenario["duration_s"]:
            if stop.is_set():
                raise RuleError("Stopped")
            while waiting and waiting[0]["at_s"] <= t:
                _send(link, waiting.pop(0), system, component)
            m = link.recv_match(blocking=True, timeout=0.05)
            if m and m.get_type() != "BAD_DATA" and m.get_srcSystem() == system:
                seen.setdefault(m.get_type(), []).append((round(time.monotonic() - start, 3), m.to_dict()))
        return seen, who
    except OSError as e:  # an unplugged cable or a restarted board
        raise RuleError(f"The connection to the board was lost: {e}") from None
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
        last, results = self.store.setting("hil.last"), self.store.setting("hil.results") or {}
        rows = [{"name": s["name"], "about": s["about"], "simulated": sim, "missing": missing_setup(s, config if sim else None), "moves": sim or moves(s.get("inputs", [])),
                 "result": (r := results.get(s["name"])), "current": bool(r and r["config_sha256"] == digest)} for s, sim in self._all(config)]
        return {"scenarios": rows, "last": last, "current": bool(last and last["config_sha256"] == digest)}

    @staticmethod
    def _all(config):
        return [(s, False) for s in config["scenarios"]] + [(s, True) for s in config.get("simulated", [])]

    async def run(self, run_id, a) -> dict:
        config, digest = self.config()
        if not LINK.fullmatch(a["connection"]):
            raise RuleError("Use a serial port such as COM5, or an address such as udpin:0.0.0.0:14550")
        ready = [(s, sim) for s, sim in self._all(config) if (s["name"] == a["scenario"] if a.get("scenario") else not sim)]  # a board must restart before each simulated flight, so those run one at a time
        if not ready:
            raise RuleError(f"Unknown scenario '{a['scenario']}'" if a.get("scenario") else "There are no scenarios of this kind in config/hil.json")
        if not a["propellers_removed"] or (any(sim or moves(s.get("inputs", [])) for s, sim in ready) and not a["motor_power_off"]):
            raise RuleError("Remove the propellers and disconnect the motor power first. Then say so in the request")
        if bad := [i["message"] for s, sim in ready for i in s.get("inputs", []) + ((config.get("take_off") or []) if sim else []) if i["message"] in NEVER]:
            raise RuleError(f"A bench scenario may not send {', '.join(bad)}")
        results, board, flights = [], None, {}
        for s, sim in ready:
            if gap := missing_setup(s, config if sim else None):
                results.append({"name": s["name"], "status": "not set up", "problems": [gap]})
                continue
            self.hub.progress(run_id, f"Running {s['name']} for {s['duration_s']} s")
            stop = threading.Event()
            craft = hilsim.Aircraft(config["vehicle"], s.get("faults", [])) if sim else None
            if sim:
                s = s | {"inputs": config["take_off"] + s.get("inputs", [])}
            try:
                seen, board = await asyncio.to_thread(play, a["connection"], int(a.get("baud") or 115200), s, stop, craft=craft)
            except RuleError as e:
                results.append({"name": s["name"], "status": "failed", "problems": [str(e)]})
                break  # without a link, the rest would fail for the same reason
            except asyncio.CancelledError:
                stop.set()  # the bench thread closes the port itself
                raise
            problems = evaluate(s, seen, s["duration_s"])
            if sim:
                problems = flight_problems(craft, seen, s) + problems
                flights[s["name"]] = seen["SIM"]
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
        for i, (name, rows) in enumerate(flights.items(), 1):
            path = out.with_name(f"flight-{i}.csv")
            with path.open("w", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow(["time_s", *rows[0][1]])
                w.writerows([t, *(round(x, 4) for x in r.values())] for t, r in rows)
            self.store.add_evidence("system:hil", path.relative_to(self.store.workspace), f"Simulated flight: {name}", [ev], origin="Simulation")
        done = {"new": [], "back": [], "fixed": [], "still_open": []}
        for r in results:
            if r["status"] != "not set up":
                found = {r["name"]: (f"Bench scenario fails: {r['name']}", "critical", "; ".join(r["problems"]))} if r["status"] == "failed" else {}
                for k, v in issues.sync(self.store, "system:hil", f"hil:{r['name']}", "firmware", found, ev, "Hardware-in-the-loop test").items():
                    done[k] += v
        self.store.save_setting("hil.last", report | {"evidence": ev, "all": not a.get("scenario")})
        self.store.save_setting("hil.results", (self.store.setting("hil.results") or {}) | {r["name"]: {"status": r["status"], "problems": r["problems"], "at": report["at"], "config_sha256": digest} for r in results})
        if not passed:
            raise RuleError("Not passed. " + "; ".join(f"{r['name']}: {r['status']} ({', '.join(r['problems'])})" for r in results if r["status"] != "passed"))
        return {"passed": True, "evidence": ev, "issues": done}

    def register(self, wf):
        yes, text = {"type": "boolean"}, {"type": "string"}
        wf.add("hil_test", "critical", "Run the scenarios in config/hil.json against a flight controller on the bench. The connection is a MAVLink address such as COM5 or udpin:0.0.0.0:14550. Without a scenario, all board checks run. A simulated flight, where the board flies a model with simulated sensors, must be named and needs a freshly restarted board.",
               {"connection": {"type": "string", "minLength": 3}, "baud": {"type": "integer", "minimum": 1200, "maximum": 3000000}, "scenario": text, "image": text, "propellers_removed": yes, "motor_power_off": yes}, self.run,
               ["connection", "propellers_removed", "motor_power_off"])
