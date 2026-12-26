"""The simulated aircraft, and a small autopilot that flies it over a real MAVLink connection."""
import asyncio
import json
import math
import socket
import threading

import pytest

from aerora import hilsim
from aerora.hil import missing_setup
from aerora.store import RuleError
from test_engineering import HIL, finish, setup

ARM = [{"at_s": 0.5, "message": "COMMAND_LONG", "fields": {"command": 400, "confirmation": 0, "param1": 1, "param2": 0, "param3": 0, "param4": 0, "param5": 0, "param6": 0, "param7": 0}}]
FAST = {"name": "Hover", "about": "", "duration_s": 6, "checks": [{"message": "SIM", "field": "altitude_m", "after_s": 5, "min": 1.5, "max": 2.5}, {"message": "SIM", "field": "tilt_deg", "max": 15}]}


def config(ws):
    c = json.loads((ws / "config" / "hil.json").read_text())
    c["vehicle"] |= {"inertia_kg_m2": [1.5, 1.5, 2.8], "yaw_torque_per_thrust_m": 0.02, "motors_confirmed": True}
    return c | {"take_off": ARM}


class Pilot:
    """Flies to 2 m. It knows the world only through the messages that a board gets."""

    def __init__(self, vehicle):
        self.v, self.q, self.climb, self.height, self.ground, self.last, self.armed = vehicle, (1.0, 0.0, 0.0, 0.0), 0.0, 0.0, None, None, False
        self.sum = 0.0

    def step(self, m):
        now = m["time_usec"] / 1e6
        dt, self.last = (now - self.last if self.last is not None else 0.0), now
        g = (m["xgyro"], m["ygyro"], m["zgyro"])
        (w, x, y, z), (a, b, c) = self.q, g
        q = (w - dt / 2 * (x * a + y * b + z * c), x + dt / 2 * (w * a + y * c - z * b), y + dt / 2 * (w * b + z * a - x * c), z + dt / 2 * (w * c + x * b - y * a))
        size = math.sqrt(sum(k * k for k in q))
        self.q = tuple(k / size for k in q)
        up = -(hilsim.turn(self.q, (m["xacc"], m["yacc"], m["zacc"]))[2] + hilsim.G)
        self.ground = m["pressure_alt"] if self.ground is None else self.ground
        self.climb += up * dt
        self.height += self.climb * dt
        miss = m["pressure_alt"] - self.ground - self.height
        self.height, self.climb = self.height + miss * 2 * dt, self.climb + miss * dt
        if not self.armed:
            return [0.0] * 6
        roll, pitch, yaw = hilsim.angles(self.q)
        error = 2.0 - self.height
        self.sum += error * dt
        lift = self.v["mass_kg"] * (hilsim.G + 2 * error + 0.3 * self.sum - 2.5 * self.climb)
        i = self.v["inertia_kg_m2"]
        mx, my, mz = i[0] * (-25 * roll - 9 * g[0]), i[1] * (-25 * pitch - 9 * g[1]), i[2] * (-2 * yaw - 2 * g[2])
        out = []
        for k in self.v["motors"]:  # six equal arms: each moment is spread over the motors that can make it
            f = lift / 6 - mx * k["right_m"] / (3 * 0.8 ** 2) + my * k["forward_m"] / (3 * 0.8 ** 2) + (1 if k["spin"] == "ccw" else -1) * mz / (6 * self.v["yaw_torque_per_thrust_m"])
            out.append(math.sqrt(min(1, max(0, f / self.v["max_thrust_n_per_motor"]))))
        return out


def fly(c, seconds, faults=()):
    craft, pilot = hilsim.Aircraft(c["vehicle"], faults), Pilot(c["vehicle"])
    pilot.armed = True
    for n in range(int(seconds * 200)):
        craft.advance(n / 200)
        craft.set_motors(pilot.step(craft.sensor_message()))
    return craft


def test_physics(ws):
    v = config(ws)["vehicle"]
    rest = hilsim.Aircraft(v)
    rest.advance(2)
    assert rest.pos == [0, 0, 0] and rest.force == pytest.approx((0, 0, -hilsim.G)) and not rest.flown
    # Free thrust: twice the weight gives 1 g upwards.
    up = hilsim.Aircraft(v | {"motor_time_constant_s": 0.001, "drag_n_per_m_s": 0})
    up.set_motors([math.sqrt(2 * 24 * hilsim.G / 6 / 98.07)] * 6)
    up.advance(1)
    assert up.truth()["altitude_m"] == pytest.approx(hilsim.G / 2, rel=0.02) and up.force[2] == pytest.approx(-2 * hilsim.G, rel=0.01)
    # More thrust on the right rolls to the left, in front pitches up, and from ccw propellers turns clockwise.
    for pick, axis, sign in ((lambda m: m["right_m"] > 0, 0, -1), (lambda m: m["forward_m"] > 0, 1, 1), (lambda m: m["spin"] == "ccw", 2, 1)):
        c = hilsim.Aircraft(v)
        c.set_motors([0.85 if pick(m) else 0.8 for m in v["motors"]])
        c.advance(0.3)
        assert c.rate[axis] * sign > 0.01 and abs(c.rate[axis]) == max(map(abs, c.rate))
    field = hilsim.Aircraft(v).field
    assert 0.4 < math.dist(field, (0, 0, 0)) < 0.6 and field[0] > 0 and field[2] > 0  # Delhi: to the north and down


def test_a_controller_can_fly_it_and_faults_matter(ws):
    c = config(ws)
    good = fly(c, 12)
    assert good.crash is None and good.truth()["altitude_m"] == pytest.approx(2, abs=0.3) and good.tilt() < 3
    frozen = fly(c, 12, [{"part": "gyro", "effect": "offset", "value": 0.3, "at_s": 5}])
    assert frozen.crash and "hit the ground" in frozen.crash
    m = fly(c, 6, [{"part": "baro", "effect": "zero", "at_s": 5}]).sensor_message()
    assert m["abs_pressure"] == 0 and m["fields_updated"] & hilsim.BITS["baro"]
    lost = fly(c, 6, [{"part": "gps", "effect": "lost", "at_s": 5}, {"part": "mag", "effect": "lost", "at_s": 5}])
    assert lost.gps_message()["fix_type"] == 0 and not lost.sensor_message()["fields_updated"] & hilsim.BITS["mag"]
    blown = fly(c, 8, [{"part": "wind", "north_east_m_s": [6, 0], "at_s": 3}])
    assert blown.truth()["north_m"] > 1


def test_nothing_runs_before_the_aircraft_is_described(ws):
    shipped = json.loads((ws / "config" / "hil.json").read_text())
    assert all(missing_setup(s, shipped) for s in shipped["simulated"])
    c = config(ws)
    assert "limit" in missing_setup(c["simulated"][0], c) and not missing_setup(FAST, c)
    assert "take_off" in missing_setup(FAST, c | {"take_off": []}) and "not described" in missing_setup(FAST | {"faults": [{"part": "motor", "number": 9, "at_s": 1}]}, c)


class Port:
    """The board's end of the link. pymavlink would use the app's own port number on Windows, so that both ends share it."""

    def __init__(self, port):
        from pymavlink.dialects.v20 import ardupilotmega
        self.s, self.to, self.mav = socket.socket(socket.AF_INET, socket.SOCK_DGRAM), ("127.0.0.1", port), ardupilotmega.MAVLink(self, 1, 1)
        self.s.bind(("127.0.0.1", 0))
        self.s.settimeout(0.01)

    def write(self, data):
        self.s.sendto(data, self.to)

    def read(self):
        try:
            return self.mav.parse_buffer(self.s.recv(4096)) or []
        except (TimeoutError, ConnectionError):  # Windows reports a port that is not open yet
            return []


@pytest.fixture
def board(ws):
    """A board in simulation mode, on the other end of a real connection."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    state, stop = {"mode": 32, "got": [], "disarmed": 0}, threading.Event()

    def run():
        link, pilot, n = Port(port), Pilot(config(ws)["vehicle"]), 0
        while not stop.is_set():
            if n % 20 == 0:
                link.mav.heartbeat_send(13, 0, state["mode"], 0, 4)
            n += 1
            for m in link.read():
                kind = m.get_type()
                state["got"].append(kind)
                if kind == "COMMAND_LONG" and m.command == 400:
                    pilot.armed = m.param1 == 1
                    state["disarmed"] += m.param1 == 0
                if kind == "HIL_SENSOR":
                    controls = pilot.step(m.to_dict())
                    link.mav.hil_actuator_controls_send(m.time_usec, controls + [0.0] * 10, state["mode"], 0)
                    roll, pitch, yaw = hilsim.angles(pilot.q)
                    link.mav.attitude_send(m.time_usec // 1000, roll, pitch, yaw, 0, 0, 0)
        link.s.close()
    t = threading.Thread(target=run)
    t.start()
    yield f"udpin:127.0.0.1:{port}", state
    stop.set()
    t.join()


def test_flight_over_a_real_link(store, ws, board):
    address, state = board
    sv, hub = setup(store)
    checks = FAST["checks"] + [{"message": "SIM_ATTITUDE_ERROR", "field": "degrees", "after_s": 1, "max": 3}]
    (ws / "config" / "hil.json").write_text(json.dumps(config(ws) | {"simulated": [FAST | {"checks": checks}]}))
    run = asyncio.run(finish(hub, "hil_test", HIL | {"connection": address, "scenario": "Hover"}))
    assert run["status"] == "done", run["result"]
    assert state["disarmed"] and {"HIL_SENSOR", "HIL_GPS", "HEARTBEAT"} <= set(state["got"])
    row = next(s for s in sv.hil.status()["scenarios"] if s["name"] == "Hover")
    assert row["simulated"] and row["current"] and row["result"]["status"] == "passed"
    track = next(e for e in store.items("evidence") if e["title"] == "Simulated flight: Hover")
    assert (ws / track["data"]["path"]).read_text().startswith("time_s,altitude_m")


def test_a_lost_connection_is_explained(ws, monkeypatch):
    from pymavlink import mavutil

    from aerora.hil import play

    class Unplugged:
        def recv_match(self, **k):
            raise OSError("device removed")

        def close(self):
            pass
    monkeypatch.setattr(mavutil, "mavlink_connection", lambda *a, **k: Unplugged())
    with pytest.raises(RuleError, match="lost: device removed"):
        play("COM5", 921600, FAST, threading.Event())


def test_a_board_outside_simulation_mode_gets_nothing(store, ws, board):
    address, state = board
    state["mode"] = 0
    _, hub = setup(store)
    (ws / "config" / "hil.json").write_text(json.dumps(config(ws) | {"simulated": [FAST]}))
    run = asyncio.run(finish(hub, "hil_test", HIL | {"connection": address, "scenario": "Hover"}))
    assert run["status"] == "failed" and "simulation mode" in run["result"] and not state["got"]
    refused = asyncio.run(finish(hub, "hil_test", {"connection": address, "scenario": "Hover", "propellers_removed": True, "motor_power_off": False}))
    assert "motor power" in refused["result"]
    slow = asyncio.run(finish(hub, "hil_test", HIL | {"connection": "COM5", "scenario": "Hover"}))
    assert "too slow" in slow["result"]
