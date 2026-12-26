"""System design budgets: thrust, power, battery and endurance for one design, plus rails, wires and connectors.

These are first-order sums for choosing parts and seeing gaps early. Bench data replaces an estimate wherever it exists.
"""
from __future__ import annotations

import json
import math

from . import weight
from .store import RuleError, Store

G, COPPER_20C = 9.80665, 0.017241  # ohm mm2 / m


def air_density(altitude_m: float, temperature_c: float) -> float:
    """Standard-atmosphere pressure at this height, at the given air temperature."""
    return 101325 * (1 - 2.25577e-5 * altitude_m) ** 5.25588 / (287.05 * (temperature_c + 273.15))


def battery_current(volts: float, ohms: float, watts: float) -> float | None:
    """The current that delivers this power to the load, or None if the battery cannot."""
    if not ohms:
        return watts / volts
    d = volts * volts - 4 * ohms * watts
    return (volts - math.sqrt(d)) / (2 * ohms) if d >= 0 else None


def interpolate(points, x: float) -> float | None:
    """`points` are (x, y) in rising x. Outside the measured range there is no answer."""
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x0 <= x <= x1:
            return y0 if x1 == x0 else y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return None


def _names(text) -> set[str]:
    return {c.strip().lower() for c in (text or "").split(",") if c.strip()}


def loads(store: Store, configuration: str) -> dict:
    """Mean and peak power of each rail, against what supplies it."""
    rails, missing = {}, []
    for i in store.items("load"):
        d = i["data"]
        if not _names(d.get("configurations") or "all") & {"all", (configuration or "").lower()}:
            continue
        if d.get("power_w") is None:
            missing.append(f"{i['ref']} has no power")
            continue
        r = rails.setdefault(d.get("rail") or "Not assigned", {"mean_w": 0, "peak_w": 0, "supply_w": 0, "items": [], "voltages": set()})
        r["items"].append(i["ref"])
        if d.get("voltage_v"):
            r["voltages"].add(d["voltage_v"])
        if d.get("role") == "supply":
            r["supply_w"] += d["power_w"]
        else:
            r["mean_w"] += d["power_w"] * d.get("duty_pct", 100) / 100
            r["peak_w"] += max(d.get("peak_w") or 0, d["power_w"])
    out = []
    for name, r in sorted(rails.items()):
        volts = sorted(r.pop("voltages"))
        problems = [f"different voltages: {', '.join(f'{v:g} V' for v in volts)}"] if len(volts) > 1 else []
        if r["supply_w"] and r["peak_w"] > r["supply_w"]:
            problems.append("the peak load is above the supply")
        if not r["supply_w"] and r["peak_w"]:
            problems.append("no supply is recorded")
        out.append({"rail": name, **{k: round(v, 2) if isinstance(v, (int, float)) else v for k, v in r.items()}, "voltage_v": volts[0] if len(volts) == 1 else None, "problems": problems})
    return {"rails": out, "missing": missing, "mean_w": round(sum(r["mean_w"] for r in out), 2), "peak_w": round(sum(r["peak_w"] for r in out), 2)}


def interfaces(store: Store) -> dict:
    """Voltage drop, loss and current density of each wire, and pins that are used twice."""
    cfg = json.loads((store.workspace / "config" / "aircraft.json").read_text(encoding="utf-8"))["wiring"]
    rows, pins = [], {}
    for i in store.items("interface"):
        d, row, problems = i["data"], {"ref": i["ref"], "title": i["title"], "status": i["status"]}, []
        for unit in ("from_unit", "to_unit"):
            for pin in _names(d.get("pins")) if d.get("connector") else ():
                pins.setdefault((d.get(unit, "").lower(), d["connector"].lower(), pin), set()).add(i["ref"])
        if d.get("current_a") and d.get("wire_awg") is not None:
            n = d.get("parallel_wires") or 1
            area = math.pi / 4 * (0.127 * 92 ** ((36 - d["wire_awg"]) / 39)) ** 2 * n
            row["density_a_mm2"] = round(d["current_a"] / area, 1)
            if row["density_a_mm2"] > cfg["max_current_density_a_mm2"]:
                problems.append(f"{row['density_a_mm2']:g} A/mm² is above the {cfg['max_current_density_a_mm2']:g} A/mm² limit")
            if d.get("length_m"):
                ohms = COPPER_20C * (1 + 0.00393 * (cfg["wire_temperature_c"] - 20)) * 2 * d["length_m"] / area  # out and back
                row["drop_v"], row["loss_w"] = round(d["current_a"] * ohms, 3), round(d["current_a"] ** 2 * ohms, 2)
                if d.get("voltage_v"):
                    row["drop_pct"] = round(100 * d["current_a"] * ohms / d["voltage_v"], 2)
                    if row["drop_pct"] > cfg["max_drop_pct"]:
                        problems.append(f"{row['drop_pct']:g}% voltage drop is above the {cfg['max_drop_pct']:g}% limit")
        elif d.get("type") == "power":
            problems.append("no current or wire size")
        rows.append(row | {"problems": problems})
    twice = {(unit, plug, pin): refs for (unit, plug, pin), refs in pins.items() if len(refs) > 1 and unit}
    for (unit, plug, pin), refs in twice.items():
        for row in rows:
            if row["ref"] in refs:
                row["problems"].append(f"pin {pin} of {plug} on {unit} is also used by {', '.join(sorted(refs - {row['ref']}))}")
    return {"limits": cfg, "rows": rows}


def _curve(store: Store, ref: str) -> dict:
    """The motor curve in a bench analysis that is recorded as evidence."""
    ev = store.get(ref)
    if ev["kind"] != "evidence":
        raise RuleError(f"{ref} is not evidence of a motor test")
    store.check_evidence(ev)
    path = store.inside(ev["data"]["path"])
    data = json.loads(path.read_text(encoding="utf-8")) if path.suffix == ".json" else {}
    if data.get("kind") != "motor" or not data.get("curve"):
        raise RuleError(f"{ref} is not a motor analysis from the Test bench page")
    return data


def compute(store: Store, item: dict) -> dict:
    d, missing, checks, notes = item["data"], [], [], []
    need = lambda key, text: d.get(key) or missing.append(text)  # noqa: E731

    def check(name, value, limit, unit, more=True):
        ok = None if value is None or limit is None else value >= limit if more else value <= limit
        checks.append({"check": name, "value": None if value is None else round(value, 2), "limit": limit, "unit": unit, "result": "not known" if ok is None else "ok" if ok else "not met", "at_least": more})

    mass, budget = d.get("takeoff_mass_kg"), weight.compute(store)
    if not mass:
        row = next((c for c in budget["configurations"] if c["configuration"].lower() == d.get("configuration", "").lower()), None)
        if row and row["mass_kg"] and not any("has no mass" in p for p in row["problems"]):
            mass = row["worst_case_kg"]
            notes.append(f"The mass is the worst case of '{row['configuration']}' in Weight and balance")
        else:
            missing.append("the take-off mass, or a complete configuration in Weight and balance")
    else:
        notes.append("The mass was typed in, not taken from Weight and balance")
    rotors = need("rotors", "the number of rotors")
    rho = air_density(d.get("altitude_m", 0), d.get("temperature_c", 15))
    out = {"air_density": round(rho, 4), "mass_kg": mass}
    hover = mass * G / rotors if mass and rotors else None
    most, points, propulsion = d.get("max_thrust_per_rotor_n"), None, None
    if d.get("thrust_curve"):
        try:
            curve = _curve(store, d["thrust_curve"])
            points = [(p["thrust_n"], p["power_w"]) for p in curve["curve"]]
            tested = curve["curve"][-1]["thrust_n"]
            most = min(most, tested) if most else tested
            notes.append(f"Hover power comes from the bench test {d['thrust_curve']}, without correction for air density")
        except (RuleError, KeyError) as e:
            missing.append(f"a usable motor test ({e})")
    if hover:
        out["hover_thrust_per_rotor_n"] = round(hover, 2)
        if points:
            one = interpolate(points, hover)
            if one is None:
                missing.append(f"a motor test that covers {hover:.0f} N, the hover thrust of one rotor")
        else:
            diameter = need("propeller_diameter_m", "the propeller diameter")
            parts = [d.get(k) for k in ("figure_of_merit", "motor_efficiency", "esc_efficiency")]
            if not all(parts):
                missing.append("a motor test, or the figure of merit, motor efficiency and ESC efficiency")
            elif any(p > 1 for p in parts):
                missing.append("efficiencies between 0 and 1")
            one = hover ** 1.5 / math.sqrt(2 * rho * math.pi / 4 * diameter ** 2) / math.prod(parts) if diameter and all(0 < (p or 0) <= 1 for p in parts) else None
            if one:
                notes.append("Hover power is a momentum-theory estimate. Replace it with a motor test")
        propulsion = one * rotors if one else None
    if not most:
        missing.append("the largest thrust of one rotor")
    if most and hover:
        out["thrust_ratio"] = round(most / hover, 2)
        if rotors >= 6:  # the motor opposite the failed one is throttled down to hold yaw and attitude
            out["thrust_ratio_one_motor_out"] = round(most * (rotors - 2) / (mass * G), 2)
            notes.append("One motor out assumes that the opposite motor gives no thrust")
    check("Thrust-to-weight ratio", out.get("thrust_ratio"), d.get("required_thrust_ratio"), "")
    if rotors and rotors >= 6:
        check("Hover with one motor out", out.get("thrust_ratio_one_motor_out"), 1, "")
    check("Take-off mass", mass, budget["limit_kg"], "kg", more=False)

    avionics = loads(store, d.get("configuration", ""))
    missing += avionics["missing"]
    if not avionics["rails"]:
        notes.append("No electronics loads are recorded, so the electronics count as 0 W")
    out |= {"propulsion_w": propulsion and round(propulsion), "electronics_w": avionics["mean_w"]}
    total = propulsion + avionics["mean_w"] if propulsion else None
    out["hover_power_w"] = total and round(total)
    cells, volt, amp_hours = need("cells_series", "the battery cells in series"), need("cell_voltage_v", "the cell voltage"), need("battery_capacity_ah", "the battery capacity")
    endurance = None
    if cells and volt and amp_hours:
        pack, ohms = cells * volt, d.get("battery_resistance_mohm", 0) / 1000
        usable = pack * amp_hours * d.get("battery_usable_pct", 80) / 100
        out |= {"battery_v": round(pack, 1), "usable_energy_wh": round(usable)}
        if not ohms:
            notes.append("The battery resistance is not set, so voltage sag is ignored")
        if total:
            if (amps := battery_current(pack, ohms, total)) is None:
                missing.append("a battery that can deliver the hover power")
            else:
                out |= {"hover_current_a": round(amps, 1), "hover_voltage_v": round(pack - amps * ohms, 1)}
                endurance = usable / (pack * amps) * 60 - d.get("reserve_min", 0)
                tethered = d.get("tether_power_w")
                out["battery_only_min" if tethered else "endurance_min"] = round(endurance, 1)
                if tethered:
                    check("Tether power", tethered, round(total), "W")
                    notes.append("The battery time is what is left to land if the tether power stops")
                if most and points:
                    peak = interpolate(points, most) * rotors + avionics["peak_w"]
                elif most and hover:
                    peak = propulsion * (most / hover) ** 1.5 + avionics["peak_w"]
                else:
                    peak = None
                if peak:
                    high = battery_current(pack, ohms, peak)
                    out |= {"full_thrust_w": round(peak), "full_thrust_current_a": high and round(high, 1)}
                    if high is None:
                        checks.append({"check": "Battery power at full thrust", "value": round(peak), "limit": round(pack * pack / 4 / ohms), "unit": "W", "result": "not met", "at_least": False})
                    check("Battery current at full thrust", high, d.get("battery_max_a"), "A", more=False)
    check("Time on battery after the reserve", endurance, d.get("required_endurance_min"), "min")
    for r in avionics["rails"]:
        if r["problems"]:
            checks.append({"check": f"Rail {r['rail']}", "value": r["peak_w"], "limit": r["supply_w"] or None, "unit": "W", "result": "not met", "at_least": False, "why": ", ".join(r["problems"])})
    bad = [c["check"] for c in checks if c["result"] == "not met"]
    return out | {"ref": item["ref"], "title": item["title"], "configuration": d.get("configuration"), "missing": missing, "checks": checks, "rails": avionics["rails"], "notes": notes,
                  "verdict": "not met" if bad else "incomplete" if missing or any(c["result"] == "not known" for c in checks) else "meets its limits"}


def overview(store: Store) -> dict:
    return {"designs": [compute(store, i) | {"status": i["status"]} for i in store.items("design")], "interfaces": interfaces(store), "loads": len(store.items("load"))}
