"""Test bench data: motor and propeller, battery discharge and ESC runs, checked against limits and kept as evidence."""
from __future__ import annotations

import datetime as dt
import json
from statistics import fmean

from . import gates, issues, tables
from .store import RuleError, Store

SECONDS = {"time_s": 1, "time": 1, "time (s)": 1, "t": 1, "time_ms": 0.001}
VOLTS, AMPS = {"voltage_v": 1, "voltage": 1, "voltage (v)": 1, "volt": 1}, {"current_a": 1, "current": 1, "current (a)": 1, "amp": 1, "current_ma": 0.001}
HEAT = {"temperature_c": 1, "temperature": 1, "temp_c": 1, "temp": 1, "motor temperature (ºc)": 1, "motor temperature (°c)": 1}
COLUMNS = {
    "motor": {"throttle_pct": {"throttle_pct": 1, "throttle": 1, "throttle (%)": 1}, "thrust_n": {"thrust_n": 1, "thrust (n)": 1, "thrust_kgf": 9.80665, "thrust (kgf)": 9.80665, "thrust_g": 0.00980665, "thrust_gf": 0.00980665, "thrust (gf)": 0.00980665},
              "torque_nm": {"torque_nm": 1, "torque": 1, "torque (n·m)": 1, "torque (n-m)": 1}, "rpm": {"rpm": 1, "motor electrical speed (rpm)": 1, "motor optical speed (rpm)": 1, "rotation speed (rpm)": 1},
              "voltage_v": VOLTS, "current_a": AMPS, "temperature_c": HEAT, "vibration_g": {"vibration_g": 1, "vibration": 1, "vibration (g)": 1}},
    "battery": {"time_s": SECONDS, "voltage_v": VOLTS, "current_a": AMPS, "temperature_c": HEAT},
    "esc": {"time_s": SECONDS, "voltage_v": VOLTS, "current_a": AMPS, "temperature_c": HEAT, "output_w": {"output_w": 1, "power_out_w": 1, "output power (w)": 1}},
}
NEEDS = {"motor": ("throttle_pct", "thrust_n", "voltage_v", "current_a"), "battery": ("time_s", "voltage_v", "current_a"), "esc": ("time_s", "voltage_v", "current_a", "temperature_c")}


def _rows(data: dict, keys) -> list[tuple]:
    return [r for r in zip(*(data[k] for k in keys)) if None not in r]


def _peak(data, key):
    return round(max((v for v in data.get(key, []) if v is not None), default=0), 2) if any(v is not None for v in data.get(key, [])) else None


def motor(data: dict) -> dict:
    """Means at each throttle step, so that noise on one sample does not become a result."""
    steps = {}
    for i, throttle in enumerate(data["throttle_pct"]):
        if throttle is not None:
            steps.setdefault(round(throttle), []).append(i)
    curve, mean = [], lambda key, at: (lambda v: fmean(v) if v else None)([data[key][i] for i in at if data[key][i] is not None]) if key in data else None  # noqa: E731
    for throttle, at in sorted(steps.items()):
        thrust, volts, amps = (mean(k, at) for k in ("thrust_n", "voltage_v", "current_a"))
        if None in (thrust, volts, amps) or thrust <= 0:
            continue
        power, torque, rpm = volts * amps, mean("torque_nm", at), mean("rpm", at)
        shaft = torque * rpm * 2 * 3.141592653589793 / 60 if torque is not None and rpm else None
        curve.append({"throttle_pct": throttle, "samples": len(at), "thrust_n": round(thrust, 3), "power_w": round(power, 2), "voltage_v": round(volts, 2), "current_a": round(amps, 2),
                      "rpm": rpm and round(rpm), "n_per_kw": round(thrust / power * 1000, 1) if power > 0 else None, "motor_esc_efficiency_pct": round(100 * shaft / power, 1) if shaft and power > 0 else None})
    curve.sort(key=lambda p: p["thrust_n"])
    if len(curve) < 3:
        raise RuleError("A motor test needs at least three throttle steps with thrust, voltage and current")
    return {"curve": curve, "max_thrust_n": curve[-1]["thrust_n"], "max_power_w": max(p["power_w"] for p in curve), "max_temperature_c": _peak(data, "temperature_c"), "max_vibration_g": _peak(data, "vibration_g")}


def battery(data: dict) -> dict:
    """Capacity and energy by integration, and resistance from the voltage step at each change of load."""
    rows = _rows(data, ("time_s", "voltage_v", "current_a"))
    if len(rows) < 10 or any(b[0] < a[0] for a, b in zip(rows, rows[1:])):
        raise RuleError("A discharge test needs at least 10 samples, in order of time")
    ah = wh = 0.0
    ohms = []
    top = max(abs(r[2]) for r in rows)
    sign = 1 if sum(r[2] for r in rows) >= 0 else -1  # some loggers write discharge as negative
    for (t0, v0, i0), (t1, v1, i1) in zip(rows, rows[1:]):
        hours = (t1 - t0) / 3600
        ah += sign * (i0 + i1) / 2 * hours
        wh += sign * (v0 * i0 + v1 * i1) / 2 * hours
        if top and abs(i1 - i0) > 0.2 * top and t1 - t0 <= 2:
            ohms.append((v0 - v1) / (sign * (i1 - i0)))
    good = sorted(o for o in ohms if o > 0)
    return {"capacity_ah": round(ah, 3), "energy_wh": round(wh, 2), "resistance_mohm": round(good[len(good) // 2] * 1000, 2) if good else None, "min_voltage_v": round(min(r[1] for r in rows), 3),
            "max_current_a": round(top, 2), "duration_s": round(rows[-1][0] - rows[0][0], 1), "max_temperature_c": _peak(data, "temperature_c")}


def esc(data: dict) -> dict:
    rows = _rows(data, ("time_s", "voltage_v", "current_a", "temperature_c"))
    if len(rows) < 10:
        raise RuleError("An ESC test needs at least 10 samples with time, voltage, current and temperature")
    out = {"max_temperature_c": max(r[3] for r in rows), "max_current_a": round(max(r[2] for r in rows), 2), "max_voltage_v": round(max(r[1] for r in rows), 2), "duration_s": round(rows[-1][0] - rows[0][0], 1)}
    end = rows[-1][0]
    late = [r for r in rows if r[0] >= end - 60]
    if end - rows[0][0] >= 120:
        out["last_minute_rise_c"] = round(late[-1][3] - late[0][3], 2)
    if "output_w" in data:
        both = [(o, v * i) for o, v, i in _rows(data, ("output_w", "voltage_v", "current_a")) if v * i > 0]
        out["efficiency_pct"] = round(100 * sum(o for o, _ in both) / sum(p for _, p in both), 1) if both else None
    return out


ANALYSE = {"motor": motor, "battery": battery, "esc": esc}


def judge(result: dict, limits: dict) -> tuple[list[str], list[str]]:
    """What is outside its limit, and which limits have no measurement."""
    bad, unknown = [], []
    for key, limit in limits.items():
        name, value = key[4:], result.get(key[4:])
        if limit is None:
            continue
        if value is None:
            unknown.append(name)
        elif (key.startswith("min_") and value < limit) or (key.startswith("max_") and value > limit):
            bad.append(f"{name.replace('_', ' ')} is {value:g}, limit {limit:g}")
    return bad, unknown


def record(store: Store, actor: str, kind: str, rel: str, subject: str = "", instruments=(), links=()) -> dict:
    """Analyse one bench file. `subject` is the serial number or the record it belongs to, such as BAT-001."""
    if kind not in ANALYSE:
        raise RuleError(f"The test type must be one of: {', '.join(ANALYSE)}")
    path = store.inside(rel)
    data = tables.read(path, COLUMNS[kind])
    if gap := [k for k in NEEDS[kind] if k not in data]:
        raise RuleError(f"The file has no column for: {', '.join(gap)}")
    limits = json.loads((store.workspace / "config" / "bench.json").read_text(encoding="utf-8"))[kind]
    result = ANALYSE[kind](data)
    bad, unknown = judge(result, limits)
    warnings = [why for ref in instruments if (why := gates.calibrated(store, ref))]
    if not instruments:
        warnings.append("No measuring instrument is named, so the calibration is not known")
    target = store.get(subject) if subject and "-" in subject and store.rows("SELECT ref FROM items WHERE ref=?", subject) else None
    if target and target["kind"] == "battery" and kind != "battery":
        raise RuleError(f"{subject} is a battery, but this is a {kind} test")
    if target and target["kind"] == "battery" and target["status"] == "retired":
        raise RuleError(f"{subject} is retired")
    stamp = f"{dt.datetime.now():%Y%m%d-%H%M%S-%f}"
    out = store.workspace / "reports" / "bench" / stamp / f"{kind}.json"
    out.parent.mkdir(parents=True)
    raw = store.add_evidence(actor, path.relative_to(store.workspace.resolve()), f"Bench data: {path.name}", origin="Test bench")["ref"]
    out.write_text(json.dumps({"kind": kind, "subject": subject, "source": raw, "instruments": list(instruments), "limits": limits, "warnings": warnings, "outside_limits": bad, **result}, indent=1), encoding="utf-8")
    title = f"{kind.capitalize()} bench result{f' for {subject}' if subject else ''}"
    ev = store.add_evidence(actor, out.relative_to(store.workspace), title, [*links, raw, *instruments, *([target["ref"]] if target else [])], origin="Test bench")["ref"]
    if target and target["kind"] == "battery":
        store.update(actor, target["ref"], data={k: v for k, v in {"measured_capacity_ah": result["capacity_ah"], "resistance_mohm": result["resistance_mohm"], "measured_on": f"{dt.date.today()}"}.items() if v is not None})
    found = {b.split(" is ")[0]: (f"{subject or path.stem}: {b.split(' is ')[0]} is outside its limit", "high", b) for b in bad}
    made = issues.sync(store, "system:bench", f"bench:{kind}:{subject or path.stem}", "test bench", found, ev, "Automatic check of bench data")
    return {"evidence": ev, "data": raw, "kind": kind, "result": result, "outside_limits": bad, "not_measured": unknown, "limits_set": any(v is not None for v in limits.values()), "warnings": warnings, "issues": made}


def recent(store: Store) -> list[dict]:
    out = []
    for e in store.items("evidence"):
        p = e["data"].get("path", "")
        if p.startswith("reports/bench/") and p.endswith(".json"):
            try:
                d = json.loads(store.inside(p).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if d.get("kind") in ANALYSE:
                out.append({"ref": e["ref"], "title": e["title"], "at": e["created_at"], "limits_set": any(v is not None for v in (d.get("limits") or {}).values()), **{k: d.get(k) for k in ("kind", "subject", "outside_limits", "warnings", "curve", "max_thrust_n", "max_power_w", "capacity_ah", "energy_wh", "resistance_mohm", "max_temperature_c", "efficiency_pct")}})
    return sorted(out, key=lambda x: x["at"], reverse=True)[:40]
