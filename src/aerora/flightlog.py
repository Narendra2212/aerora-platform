"""Flight log import: CSV, MAVLink telemetry (.tlog), ArduPilot (.bin) and PX4 (.ulg). Finds problems and records them."""
from __future__ import annotations

import bisect
import csv
import datetime as dt
import json
import math
import os
from pathlib import Path

from . import issues
from .store import RuleError, Store, sha256

LIMIT = 500 * 2**20


def read_csv(path: Path, cfg) -> dict:
    out = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        head = {h.strip().lower(): h for h in reader.fieldnames or []}
        cols = {k: next((head[n] for n in names if n in head), None) for k, names in cfg["csv_columns"].items()}
        if not cols["time_s"]:
            raise RuleError("The CSV needs a time column in seconds, named 'time_s'")
        for row in reader:
            try:
                t = float(row[cols["time_s"]])
            except (TypeError, ValueError):
                continue
            for k, c in cols.items():
                if c and k != "time_s":
                    try:
                        out.setdefault(k, []).append((t, float(row[c])))
                    except (TypeError, ValueError):
                        pass
            out.setdefault("_time", []).append((t, 0.0))
    return out


def read_tlog(path: Path, cfg) -> dict:
    os.environ.setdefault("MAVLINK_DIALECT", "ardupilotmega")  # the one that the packaged app carries
    os.environ.setdefault("MAVLINK20", "1")
    from pymavlink import mavutil
    log, out, start = mavutil.mavlogfile(str(path)), {}, None
    put = lambda name, t, v: out.setdefault(name, []).append((t, float(v)))  # noqa: E731
    vehicle = None
    while (m := log.recv_match()) is not None:
        kind = m.get_type()
        if kind == "BAD_DATA":
            continue
        if kind == "HEARTBEAT" and vehicle is None and m.type != mavutil.mavlink.MAV_TYPE_GCS:
            vehicle = m.get_srcSystem()
        if vehicle is None or m.get_srcSystem() != vehicle:
            continue  # the ground station's own messages must not hide a gap from the aircraft
        start = start or m._timestamp
        t = m._timestamp - start
        put("_time", t, 0)
        if kind == "SYS_STATUS":
            if m.voltage_battery != 65535:
                put("battery_v", t, m.voltage_battery / 1000)
            if m.battery_remaining >= 0:
                put("battery_pct", t, m.battery_remaining)
        elif kind == "GPS_RAW_INT":
            put("gps_fix", t, m.fix_type)
            if m.satellites_visible != 255:
                put("satellites", t, m.satellites_visible)
        elif kind == "GLOBAL_POSITION_INT":
            put("altitude_m", t, m.relative_alt / 1000)
        elif kind == "ATTITUDE":
            put("roll_deg", t, math.degrees(m.roll))
            put("pitch_deg", t, math.degrees(m.pitch))
        elif kind == "ATTITUDE_TARGET":
            roll, pitch = _angles(*m.q)
            put("roll_target_deg", t, roll)
            put("pitch_target_deg", t, pitch)
        elif kind == "VIBRATION":
            put("vibration", t, max(m.vibration_x, m.vibration_y, m.vibration_z))
        elif kind == "SERVO_OUTPUT_RAW":
            put("motor_max_pct", t, (max(getattr(m, f"servo{i}_raw") for i in range(1, 7)) - 1000) / 10)
    return out


def _angles(w, x, y, z):
    return (math.degrees(math.atan2(2 * (w * x + y * z), 1 - 2 * (x * x + y * y))),
            math.degrees(math.asin(max(-1, min(1, 2 * (w * y - z * x))))))


def read_ulog(path: Path, cfg) -> dict:
    from pyulog import ULog
    log, out = ULog(str(path)), {}
    start = log.start_timestamp

    def take(topic, fields, convert=lambda *v: v[0], step=1):
        for d in log.data_list:
            if d.name == topic and d.multi_id == 0 and all(f in d.data for f in fields):
                cols = [d.data[f] for f in fields]
                rows = range(0, len(cols[0]), step)
                return [((int(d.data["timestamp"][i]) - start) / 1e6, convert(*(float(c[i]) for c in cols))) for i in rows]
        return []

    sets = {"battery_v": take("battery_status", ["voltage_v"]), "battery_pct": take("battery_status", ["remaining"], lambda v: v * 100),
            "gps_fix": take("vehicle_gps_position", ["fix_type"]) or take("sensor_gps", ["fix_type"]),
            "satellites": take("vehicle_gps_position", ["satellites_used"]) or take("sensor_gps", ["satellites_used"]),
            "altitude_m": take("vehicle_local_position", ["z"], lambda z: -z)}
    q, qd = [f"q[{i}]" for i in range(4)], [f"q_d[{i}]" for i in range(4)]
    for i, axis in enumerate(("roll", "pitch")):
        sets[f"{axis}_deg"] = take("vehicle_attitude", q, lambda *v, i=i: _angles(*v)[i])
        sets[f"{axis}_target_deg"] = take("vehicle_attitude_setpoint", [f"{axis}_body"], math.degrees) or take("vehicle_attitude_setpoint", qd, lambda *v, i=i: _angles(*v)[i])
    # Motor outputs and vibration are not read: their scale depends on the PX4 version and the setup.
    out = {k: v for k, v in sets.items() if v}
    out["_time"] = [((int(t) - start) / 1e6, 0.0) for t in next((d.data["timestamp"] for d in log.data_list if d.name == "vehicle_attitude"), [])]
    out["_gaps"] = [(d.timestamp / 1e6 - start / 1e6, d.duration / 1000) for d in log.dropouts]
    return out


MOTOR_FUNCTIONS = {*range(33, 41), *range(82, 86)}  # SERVOn_FUNCTION values for motors 1 to 12


def read_dataflash(path: Path, cfg) -> dict:
    """An ArduPilot log from the flight controller's own memory."""
    os.environ.setdefault("MAVLINK_DIALECT", "ardupilotmega")
    from pymavlink.DFReader import DFReader_binary
    out, params, outputs, arming = {}, {}, [], []

    def first(m, *names):
        """The names of fields differ between ArduPilot versions."""
        return next((v for n in names if (v := getattr(m, n, None)) is not None), None)

    log = DFReader_binary(str(path))
    try:
        kinds = ["PARM", "ARM", "ATT", "BAT", "CURR", "GPS", "POS", "CTUN", "BARO", "VIBE", "RCOU"]
        while (m := log.recv_match(type=kinds)) is not None:
            kind, us = m.get_type(), first(m, "TimeUS")
            if kind == "PARM":
                params[m.Name] = m.Value
                continue
            if us is None or first(m, "Inst", "Instance", "I", "IMU"):
                continue  # only the first battery, GPS and motion sensor, so that two sources are never mixed
            t = us / 1e6

            def put(name, value, t=t):
                if value is not None:
                    out.setdefault(name, []).append((t, float(value)))
            put("_time", 0)
            if kind == "ARM":
                arming.append((t, bool(m.ArmState)))
            elif kind == "ATT":
                for name, field in (("roll_deg", "Roll"), ("pitch_deg", "Pitch"), ("roll_target_deg", "DesRoll"), ("pitch_target_deg", "DesPitch")):
                    put(name, first(m, field))
            elif kind in ("BAT", "CURR"):
                put("battery_v", first(m, "Volt"))
                if (left := first(m, "RemPct")) is not None and 0 <= left <= 100:
                    put("battery_pct", left)
            elif kind == "GPS":
                put("gps_fix", first(m, "Status"))
                put("satellites", first(m, "NSats"))
            elif kind == "POS":
                put("altitude_m", first(m, "RelHomeAlt"))
            elif kind in ("CTUN", "BARO"):
                put(f"_{kind}", first(m, "Alt"))
            elif kind == "VIBE":
                put("vibration", max(m.VibeX, m.VibeY, m.VibeZ))
            elif kind == "RCOU":
                outputs.append((t, m.to_dict()))
    finally:
        log.close()
    if "_time" not in out:
        raise RuleError("The log holds no flight data")
    spare = [out.pop(k, None) for k in ("_CTUN", "_BARO")]
    if "altitude_m" not in out and any(spare):
        out["altitude_m"] = next(filter(None, spare))
    # Without the motor assignment it is not known which outputs are motors, so the check is reported as not done.
    motors = [f"C{n}" for n in range(1, 15) if params.get(f"SERVO{n}_FUNCTION") in MOTOR_FUNCTIONS]
    low, high = params.get("MOT_PWM_MIN") or 1000, params.get("MOT_PWM_MAX") or 2000
    if motors and high > low:
        out["motor_max_pct"] = [(t, (max(v) - low) / (high - low) * 100) for t, row in outputs if (v := [row[c] for c in motors if c in row])]
    for s in out.values():
        s.sort(key=lambda x: x[0])
    if arming:  # carrying a disarmed aircraft around tilts it without a target
        arming.sort()
        times = [t for t, _ in arming]
        armed = lambda t: arming[i][1] if (i := bisect.bisect_right(times, t) - 1) >= 0 else not arming[0][1]  # noqa: E731
        for k in ("roll_deg", "pitch_deg"):
            out[k] = [x for x in out.get(k, []) if armed(x[0])]
    start = out["_time"][0][0]
    return {k: [(t - start, v) for t, v in s] for k, s in out.items() if s}


READERS = {".csv": read_csv, ".tlog": read_tlog, ".bin": read_dataflash, ".ulg": read_ulog}


def _held(series, bad, hold):
    """The first time that `bad` stays true for `hold` seconds, with the time it lasts."""
    begin = None
    for t, v in series:
        if bad(v):
            begin = t if begin is None else begin
        else:
            if begin is not None and t - begin >= hold:
                return begin, t - begin
            begin = None
    if begin is not None and series[-1][0] - begin >= hold:
        return begin, series[-1][0] - begin
    return None


def analyse(series: dict, cfg) -> dict:
    found, checked = {}, []
    time = [t for t, _ in series.get("_time", [])]
    if len(time) < 2:
        raise RuleError("The log holds no flight data")

    def rule(key, name, severity, test):
        if series.get(name):
            checked.append(key)
            if hit := test(series[name]):
                found[key] = {"severity": severity, "at_s": round(hit[0], 1), "detail": hit[1]}

    def lasting(bad, text):
        return lambda s: (h[0], f"{text}, for {h[1]:.1f} s") if (h := _held(s, bad, cfg["hold_s"])) else None

    def low_battery(s):
        t, v = min(s, key=lambda x: x[1])
        return (t, f"battery fell to {v:.0f}%, limit {cfg['battery_min_pct']}%") if v < cfg["battery_min_pct"] else None

    def sag(s):
        times = [t for t, _ in s]
        for i, (t, v) in enumerate(s):
            top = max(x for _, x in s[bisect.bisect_left(times, t - 2):i + 1])
            if top - v > cfg["battery_sag_v"]:
                return t, f"voltage dropped {top - v:.1f} V within 2 s"

    def lost_fix(s):
        after = next((i for i, (_, v) in enumerate(s) if v >= 3), None)
        return None if after is None else lasting(lambda v: v < 3, "GPS lost its 3D fix")(s[after:])

    def jump(s):
        for (a, x), (b, y) in zip(s, s[1:]):
            if 0 < b - a <= 1 and abs(y - x) > cfg["altitude_step_m"]:
                return b, f"altitude changed {abs(y - x):.1f} m in {b - a:.2f} s"

    def gap(s):
        a, d = max(((x, y - x) for x, y in zip(time, time[1:])), key=lambda g: g[1])
        return (a, f"no data for {d:.1f} s") if d > cfg["gap_s"] else None

    rule("Battery too low", "battery_pct", "high", low_battery)
    rule("Battery voltage drop", "battery_v", "high", sag)
    rule("GPS loss", "gps_fix", "high", lost_fix)
    rule("Few GPS satellites", "satellites", "medium", lasting(lambda v: v < cfg["min_satellites"], f"fewer than {cfg['min_satellites']} satellites"))
    rule("Altitude jump", "altitude_m", "high", jump)
    rule("High vibration", "vibration", "high", lasting(lambda v: v > cfg["vibration_max"], f"vibration above {cfg['vibration_max']}"))
    rule("Motor output at its limit", "motor_max_pct", "high", lasting(lambda v: v > cfg["motor_max_pct"], f"a motor output above {cfg['motor_max_pct']}%"))
    rule("Data gap", "_time", "medium", gap)
    for axis in ("roll", "pitch"):
        target = series.get(f"{axis}_target_deg")
        if target and series.get(f"{axis}_deg"):
            times = [t for t, _ in target]
            error = [(t, abs(v - target[i][1])) for t, v in series[f"{axis}_deg"] if (i := bisect.bisect_right(times, t) - 1) >= 0 and t - times[i] < 0.5]
            if error:
                series[f"_{axis}"] = error
                rule(f"{axis.capitalize()} does not follow its target", f"_{axis}", "critical", lasting(lambda v: v > cfg["attitude_error_deg"], f"{axis} error above {cfg['attitude_error_deg']} degrees"))
    if series.get("_gaps"):
        t, d = max(series["_gaps"], key=lambda g: g[1])
        if d > cfg["gap_s"]:
            found["Data gap"] = {"severity": "medium", "at_s": round(t, 1), "detail": f"the logger lost {d:.1f} s"}
    every = ["Battery too low", "Battery voltage drop", "GPS loss", "Few GPS satellites", "Altitude jump", "High vibration", "Motor output at its limit", "Data gap",
             "Roll does not follow its target", "Pitch does not follow its target"]
    return {"duration_min": round((time[-1] - time[0]) / 60, 2), "problems": found, "checked": checked, "not_in_log": [e for e in every if e not in checked]}


def import_log(store: Store, actor: str, rel: str, tests=(), flight: str | None = None, data: dict | None = None) -> dict:
    path = store.inside(rel)
    if path.suffix.lower() not in READERS or not path.is_file():
        raise RuleError("Choose a .csv, .tlog, .bin or .ulg file")
    if path.stat().st_size > LIMIT:
        raise RuleError("The log is larger than 500 MB")
    digest = sha256(path)
    if old := next((f for f in store.items("flight") if f["data"].get("log_sha256") == digest), None):
        raise RuleError(f"This log was already imported as {old['ref']}")
    for ref in tests:
        if store.get(ref)["kind"] != "test":
            raise RuleError(f"{ref} is not a test")
    config = store.workspace / "config" / "flight_analysis.json"
    cfg = json.loads(config.read_text(encoding="utf-8"))
    try:
        series = READERS[path.suffix.lower()](path, cfg)
    except RuleError:
        raise
    except Exception as e:  # noqa: BLE001 - the parsers raise many kinds of error on a damaged file
        raise RuleError(f"The log could not be read: {e or type(e).__name__}") from None
    series = {k: [(t, v) for t, v in s if math.isfinite(t) and math.isfinite(v)] for k, s in series.items()}
    result = analyse(series, cfg)
    folder = store.workspace / "reports" / "flights" / f"{dt.datetime.now():%Y%m%d-%H%M%S-%f}"
    folder.mkdir(parents=True)
    report = folder / "analysis.json"
    report.write_text(json.dumps({"log": rel, "log_sha256": digest, "limits": {k: v for k, v in cfg.items() if k != "csv_columns"}, "limits_sha256": sha256(config)} | result, indent=1), encoding="utf-8")
    outcome = f"{len(result['problems'])} problems found" if result["problems"] else f"No problem found in {len(result['checked'])} checks"
    with store.tx():
        found = {"log_sha256": digest, "duration_min": result["duration_min"], "outcome": outcome}
        if flight:
            if store.get(flight)["kind"] != "flight":
                raise RuleError(f"{flight} is not a flight")
            store.update(actor, flight, data=found)
        else:
            flight = store.create(actor, "flight", f"Flight from {path.name}", data=(data or {}) | found)["ref"]
        refs = [store.add_evidence(actor, p, t, [flight, *tests], "Flight log analysis")["ref"] for p, t in ((path, f"Log {path.name}"), (report.relative_to(store.workspace), f"Analysis of {path.name}"))]
        for ref in tests:
            store.link(actor, flight, ref)
        made = issues.sync(store, "system:flight-analysis", f"flight:{flight}", "flight",
                           {k: (f"{flight}: {k}", p["severity"], f"{p['detail']}, at {p['at_s']} s") for k, p in result["problems"].items()}, refs[1], f"Flight log {path.name}")
        for ref in made["new"]:
            for other in (flight, *tests):
                store.link("system:flight-analysis", ref, other)
    return {"flight": flight, "evidence": refs, "issues": made["new"], **result}
