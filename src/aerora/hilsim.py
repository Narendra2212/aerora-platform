"""A simulated aircraft for hardware-in-the-loop flights.

The board gets sensor values from this model (MAVLink HIL_SENSOR and HIL_GPS) and answers with motor commands
(HIL_ACTUATOR_CONTROLS), which move the model. World axes are north, east, down. Body axes are forward, right, down.

It models a rigid body with motor lag, linear air drag and wind. It has no propeller wash, ground effect, flexible arms, moving paint, battery sag or tether.
"""
from __future__ import annotations

import math
import random

G = 9.80665
EARTH_M = 6378137.0
SENSORS = {"gyro", "accel", "mag", "baro", "gps"}
EFFECTS = {"lost", "zero", "freeze", "offset"}
BITS = {"accel": 0b111, "gyro": 0b111 << 3, "mag": 0b111 << 6, "baro": 1 << 9 | 1 << 11}
TEMPERATURE = 1 << 12


def missing(cfg: dict, scenario: dict) -> str | None:
    """The first thing that is not set yet, or None."""
    v = cfg.get("vehicle") or {}
    for key in ("mass_kg", "inertia_kg_m2", "max_thrust_n_per_motor", "thrust_exponent", "yaw_torque_per_thrust_m", "motor_time_constant_s", "drag_n_per_m_s", "home", "sensor_hz"):
        value = v.get(key)
        if value is None or isinstance(value, list) and None in value:
            return f"set {key} of the vehicle in config/hil.json"
    if not v.get("motors_confirmed"):
        return "check the order, place and direction of the motors, then set motors_confirmed"
    if not (v["mass_kg"] > 0 and min(v["inertia_kg_m2"]) > 0 and v["max_thrust_n_per_motor"] > 0 and v["motor_time_constant_s"] > 0 and 50 <= v["sensor_hz"] <= 400):
        return "mass, inertia, thrust and motor time must be above zero, and sensor_hz between 50 and 400"
    if not cfg.get("take_off"):
        return "take_off is empty: set the messages that arm your firmware and start the flight"
    for f in scenario.get("faults", []):
        kind = f.get("part")
        ok = (kind in SENSORS and f.get("effect") in EFFECTS or kind == "motor" and f.get("number") in range(1, len(v["motors"]) + 1) or kind == "link" or kind == "wind" and len(f.get("north_east_m_s", [])) == 2)
        if not ok or "at_s" not in f or f.get("effect") == "offset" and not isinstance(f.get("value"), (int, float)):
            return f"the fault '{kind}' is not described correctly"
    return None


def turn(q, v):
    """Body vector to world vector."""
    w, x, y, z = q
    tx, ty, tz = 2 * (y * v[2] - z * v[1]), 2 * (z * v[0] - x * v[2]), 2 * (x * v[1] - y * v[0])
    return v[0] + w * tx + y * tz - z * ty, v[1] + w * ty + z * tx - x * tz, v[2] + w * tz + x * ty - y * tx


def turn_back(q, v):
    return turn((q[0], -q[1], -q[2], -q[3]), v)


def angles(q):
    w, x, y, z = q
    return (math.atan2(2 * (w * x + y * z), 1 - 2 * (x * x + y * y)), math.asin(max(-1, min(1, 2 * (w * y - z * x)))), math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z)))


def pressure_hpa(altitude_m):
    return 1013.25 * (1 - 2.25577e-5 * altitude_m) ** 5.25588


class Aircraft:
    CRASH_M_S, STEP = 3.0, 0.0025

    def __init__(self, vehicle: dict, faults=(), seed=1):
        from pymavlink import mavextra
        self.v, self.faults, self.noise, self.rng = vehicle, list(faults), vehicle.get("noise") or {}, random.Random(seed)
        self.t, self.pos, self.vel, self.q, self.rate = 0.0, [0.0] * 3, [0.0] * 3, (1.0, 0.0, 0.0, 0.0), [0.0] * 3
        n = len(vehicle["motors"])
        self.command, self.thrust, self.force = [0.0] * n, [0.0] * n, (0.0, 0.0, -G)  # force: what the accelerometer feels
        self.flown, self.crash, self._last = False, None, {}
        lat, lon, _ = vehicle["home"]
        turned, dip, size = mavextra.get_mag_field_ef(lat, lon)
        turned, dip = math.radians(turned), math.radians(dip)
        self.field = (size * math.cos(dip) * math.cos(turned), size * math.cos(dip) * math.sin(turned), size * math.sin(dip))

    def active(self, part):
        return [f for f in self.faults if f["part"] == part and f["at_s"] <= self.t < f.get("until_s", math.inf)]

    @property
    def link_lost(self):
        return bool(self.active("link"))

    def set_motors(self, controls):
        self.command = [min(1.0, max(0.0, c)) if math.isfinite(c) else 0.0 for c in controls[:len(self.command)]]

    def advance(self, until: float):
        while self.t + self.STEP <= until + 1e-9:
            self._step(self.STEP)
            self.t += self.STEP

    def _step(self, dt):
        v, stopped = self.v, {f["number"] - 1 for f in self.active("motor")}
        for i, c in enumerate(self.command):
            want = 0.0 if i in stopped else v["max_thrust_n_per_motor"] * c ** v["thrust_exponent"]
            self.thrust[i] += (want - self.thrust[i]) * min(1.0, dt / v["motor_time_constant_s"])
        if self.crash:
            self.force = turn_back(self.q, (0, 0, -G))
            return
        lift = sum(self.thrust)
        wind = next((f["north_east_m_s"] for f in self.active("wind")), (0, 0))
        push = [-v["drag_n_per_m_s"] * (a - b) for a, b in zip(self.vel, (*wind, 0))]
        world = [a + b for a, b in zip(turn(self.q, (0, 0, -lift)), push)]
        accel = [f / v["mass_kg"] for f in world]
        accel[2] += G
        if self.pos[2] >= 0 and accel[2] >= 0:  # standing on the ground
            if self.flown and (self.vel[2] > self.CRASH_M_S or self.tilt() > 45):
                self.crash = f"hit the ground at {self.vel[2]:.1f} m/s, tilted {self.tilt():.0f} degrees, after {self.t:.1f} s"
            yaw = angles(self.q)[2]
            self.pos[2], self.vel, self.rate, self.q = 0.0, [0.0] * 3, [0.0] * 3, (math.cos(yaw / 2), 0.0, 0.0, math.sin(yaw / 2))
            self.force = turn_back(self.q, (0, 0, -G))
            return
        self.force = turn_back(self.q, tuple(f / v["mass_kg"] for f in world))
        self.vel = [a + b * dt for a, b in zip(self.vel, accel)]
        self.pos = [a + b * dt for a, b in zip(self.pos, self.vel)]
        self.flown = self.flown or self.pos[2] < -0.5
        moment = [0.0, 0.0, 0.0]
        for m, f in zip(v["motors"], self.thrust):
            moment[0] -= m["right_m"] * f
            moment[1] += m["forward_m"] * f
            moment[2] += (1 if m["spin"] == "ccw" else -1) * v["yaw_torque_per_thrust_m"] * f  # the body turns against the propeller
        i, r = v["inertia_kg_m2"], self.rate
        self.rate = [r[0] + dt * (moment[0] - (i[2] - i[1]) * r[1] * r[2]) / i[0], r[1] + dt * (moment[1] - (i[0] - i[2]) * r[2] * r[0]) / i[1], r[2] + dt * (moment[2] - (i[1] - i[0]) * r[0] * r[1]) / i[2]]
        (w, x, y, z), (a, b, c) = self.q, self.rate
        q = (w - dt / 2 * (x * a + y * b + z * c), x + dt / 2 * (w * a + y * c - z * b), y + dt / 2 * (w * b + z * a - x * c), z + dt / 2 * (w * c + x * b - y * a))
        size = math.sqrt(sum(k * k for k in q))
        self.q = tuple(k / size for k in q)

    def tilt(self):
        return math.degrees(math.acos(max(-1, min(1, turn(self.q, (0, 0, 1))[2]))))

    # ---- what the board is told -----------------------------------------------
    def _sense(self, name, values):
        """The values after noise and faults, or None if the sensor is silent."""
        spread = self.noise.get(name, 0)
        values = [x + self.rng.gauss(0, spread) for x in values]
        for f in self.active(name):
            if f["effect"] == "lost":
                return None
            values = {"zero": [0.0] * len(values), "freeze": self._last.get(name, values), "offset": [x + f.get("value", 0) for x in values]}[f["effect"]]
        self._last[name] = values
        return values

    def sensor_message(self) -> dict:
        ground = self.v["home"][2]
        accel, gyro, mag = self._sense("accel", self.force), self._sense("gyro", self.rate), self._sense("mag", turn_back(self.q, self.field))
        baro, dead = self._sense("baro", [ground - self.pos[2]]), any(f["effect"] == "zero" for f in self.active("baro"))
        have = TEMPERATURE | sum(BITS[k] for k, x in (("accel", accel), ("gyro", gyro), ("mag", mag), ("baro", baro)) if x is not None)
        none = [0.0] * 3
        (ax, ay, az), (gx, gy, gz), (mx, my, mz) = accel or none, gyro or none, mag or none
        height = baro[0] if baro else 0.0
        return {"time_usec": int(self.t * 1e6), "xacc": ax, "yacc": ay, "zacc": az, "xgyro": gx, "ygyro": gy, "zgyro": gz, "xmag": mx, "ymag": my, "zmag": mz,
                "abs_pressure": 0.0 if dead or not baro else pressure_hpa(height), "diff_pressure": 0.0, "pressure_alt": height, "temperature": 25.0, "fields_updated": have}

    def gps_message(self) -> dict:
        lat, lon, ground = self.v["home"]
        place = self._sense("gps", [self.pos[0], self.pos[1], ground - self.pos[2]])
        zero = any(f["effect"] == "zero" for f in self.active("gps"))
        n, e, h = place or (0, 0, 0)
        ok = place is not None and not zero
        vn, ve, vd = (round(x * 100) for x in self.vel) if ok else (0, 0, 0)
        speed = math.hypot(vn, ve)
        return {"time_usec": int(self.t * 1e6), "fix_type": 3 if ok else 0, "lat": round((lat + math.degrees(n / EARTH_M)) * 1e7) if ok else 0,
                "lon": round((lon + math.degrees(e / (EARTH_M * math.cos(math.radians(lat))))) * 1e7) if ok else 0, "alt": round(h * 1000) if ok else 0, "eph": 80 if ok else 65535, "epv": 120 if ok else 65535,
                "vel": min(65535, round(speed)), "vn": vn, "ve": ve, "vd": vd, "cog": round(math.degrees(math.atan2(ve, vn)) % 360 * 100) % 36000 if speed > 50 else 65535, "satellites_visible": 14 if ok else 0}

    def truth(self) -> dict:
        """What really happens to the simulated aircraft, for the checks."""
        roll, pitch, yaw = (math.degrees(a) for a in angles(self.q))
        return {"altitude_m": -self.pos[2] + 0.0, "north_m": self.pos[0], "east_m": self.pos[1], "distance_m": math.hypot(*self.pos[:2]), "speed_m_s": math.hypot(*self.vel[:2]), "climb_m_s": -self.vel[2] + 0.0,
                "roll_deg": roll, "pitch_deg": pitch, "yaw_deg": yaw, "tilt_deg": self.tilt(), "motor_max_pct": max(self.command) * 100}
