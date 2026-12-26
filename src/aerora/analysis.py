"""First-order structure, vibration, heat and airflow sums. They size a part and show when a full simulation is needed."""
from __future__ import annotations

import datetime as dt
import json
import math

from .design import G, air_density
from .store import RuleError, Store

N = lambda unit, least=None, most=None, default=None: {"unit": unit, "min": least, "max": most, "default": default}  # noqa: E731


def _tube(i, material):
    outer, wall = i["outer_mm"] / 1000, i["wall_mm"] / 1000
    if 2 * wall > outer:
        raise RuleError("The wall is thicker than the tube's radius")
    inner = outer - 2 * wall
    second = math.pi / 64 * (outer ** 4 - inner ** 4)
    return outer, second, math.pi / 4 * (outer ** 2 - inner ** 2) * material["density_kg_m3"]


def arm(i, m) -> dict:
    """A round tube held at the body, with the motor's thrust at its end."""
    outer, second, line = _tube(i, m)
    length, load = i["length_mm"] / 1000, i["thrust_n"] * i["load_factor"]
    stress = load * length * outer / 2 / second / 1e6 * i["stress_factor"]
    margin = m["strength_mpa"] / (stress * i["safety_factor"]) - 1
    bend = load * length ** 3 / (3 * m["modulus_gpa"] * 1e9 * second) * 1000
    return {"stress_mpa": round(stress, 1), "deflection_mm": round(bend, 2), "arm_mass_g": round(line * length * 1000, 1), "margin_of_safety": round(margin, 2), "ok": margin >= 0}


def vibration(i, m) -> dict:
    """First bending frequency of the arm with the motor at its end, against the rotor's 1× and blade-pass speeds."""
    outer, second, line = _tube(i, m)
    length = i["length_mm"] / 1000
    freq = math.sqrt(3 * m["modulus_gpa"] * 1e9 * second / (length ** 3 * (i["tip_mass_g"] / 1000 + 0.2357 * line * length))) / (2 * math.pi) * math.sqrt(i["joint_stiffness"])
    if i["rpm_min"] > i["rpm_max"]:
        raise RuleError("The lowest speed is above the highest speed")
    clash, gaps = [], []
    for name, k in (("rotor speed", 1), ("blade pass", i["blades"])):
        low, high = i["rpm_min"] / 60 * k, i["rpm_max"] / 60 * k
        gap = (low - freq) / freq if freq < low else (freq - high) / freq if freq > high else 0
        gaps.append(gap)
        if gap < i["separation_pct"] / 100:
            clash.append(f"{name} {low:.0f} to {high:.0f} Hz")
    return {"first_frequency_hz": round(freq, 1), "clashes": clash, "separation_pct": round(100 * min(gaps), 1), "margin_of_safety": round(min(gaps) / (i["separation_pct"] / 100) - 1, 2) if i["separation_pct"] else None, "ok": not clash}


def heat(i, m) -> dict:
    """Steady temperature of a chip or a motor from its loss and thermal resistance."""
    hot = i["ambient_c"] + i["loss_w"] * i["resistance_c_per_w"]
    room = i["limit_c"] - i["ambient_c"]
    if room <= 0:
        raise RuleError("The limit is not above the air temperature")
    return {"temperature_c": round(hot, 1), "largest_loss_w": round(room / i["resistance_c_per_w"], 2), "margin_of_safety": round(room / max(hot - i["ambient_c"], 1e-9) - 1, 2) if i["loss_w"] else None, "ok": hot <= i["limit_c"]}


def wind(i, m) -> dict:
    """Lean angle and extra thrust to hold position in wind, from the drag area."""
    drag = 0.5 * air_density(i["altitude_m"], i["temperature_c"]) * i["wind_m_s"] ** 2 * i["drag_area_m2"] * i["gust_factor"] ** 2
    weight = i["mass_kg"] * G
    need = math.hypot(drag, weight)
    lean = math.degrees(math.atan2(drag, weight))
    return {"drag_n": round(drag, 1), "lean_deg": round(lean, 1), "thrust_n": round(need, 1), "thrust_used_pct": round(100 * need / i["max_thrust_n"], 1), "margin_of_safety": round(min(i["max_thrust_n"] / need, i["max_lean_deg"] / max(lean, 1e-9)) - 1, 2),
            "ok": need <= i["max_thrust_n"] and lean <= i["max_lean_deg"]}


TUBE = {"length_mm": N("mm", 1), "outer_mm": N("mm", 1), "wall_mm": N("mm", 0.1)}
METHODS = {
    "arm": dict(label="Arm strength", method="structure", function=arm, material=True, inputs=TUBE | {"thrust_n": N("N", 0.01), "load_factor": N("×", 1, default=2), "stress_factor": N("×", 1, default=2), "safety_factor": N("×", 1, default=1.5)},
                assumptions="Straight round tube, held stiffly at the body, one load at the end. The stress factor stands for holes and clamps. Glued joints, folding hinges, twisting, buckling and fatigue are not included."),
    "vibration": dict(label="Arm vibration", method="vibration", function=vibration, material=True, inputs=TUBE | {"tip_mass_g": N("g", 1), "blades": N("", 1, 8, 2), "rpm_min": N("rpm", 1), "rpm_max": N("rpm", 1), "joint_stiffness": N("×", 0.05, 1, 0.7), "separation_pct": N("%", 0, 100, 20)},
                      assumptions="First bending mode of a held tube with the motor as a point mass. The joint factor lowers the stiffness for a real clamp. Confirm the frequency with a tap test."),
    "heat": dict(label="Heat", method="heat", function=heat, material=False, inputs={"loss_w": N("W", 0), "resistance_c_per_w": N("°C/W", 0.001), "ambient_c": N("°C", -40, 80, 45), "limit_c": N("°C", 0)},
                 assumptions="Steady state with one thermal resistance from the part to the air. Sun, neighbours that are hot and changing airflow are not included."),
    "wind": dict(label="Wind and drag", method="airflow", function=wind, material=False, inputs={"mass_kg": N("kg", 0.01), "drag_area_m2": N("m²", 0.0001), "wind_m_s": N("m/s", 0), "gust_factor": N("×", 1, default=1.3), "max_thrust_n": N("N", 0.01), "max_lean_deg": N("°", 1, 80, 25), "altitude_m": N("m", -400, 9000, 0), "temperature_c": N("°C", -40, 60, 15)},
                 assumptions="Steady wind on a fixed drag area (drag coefficient × area). Rotor wash, tether pull, paint reaction force and the wall's effect are not included. Use a CFD run or a flight test for those."),
}


def materials(store: Store) -> dict:
    return json.loads((store.workspace / "config" / "materials.json").read_text(encoding="utf-8"))


def view(store: Store) -> dict:
    return {"methods": {k: {f: v[f] for f in ("label", "method", "inputs", "material", "assumptions")} for k, v in METHODS.items()}, "materials": materials(store)}


def compute(store: Store, name: str, inputs: dict, material: str = "") -> dict:
    if name not in METHODS:
        raise RuleError(f"Unknown calculation '{name}'. Use one of: {', '.join(METHODS)}")
    m, clean = METHODS[name], {}
    if extra := set(inputs) - set(m["inputs"]):
        raise RuleError(f"Unknown input: {', '.join(sorted(extra))}")
    for key, spec in m["inputs"].items():
        value = inputs.get(key) if inputs.get(key) not in (None, "") else spec["default"]
        try:
            value = float(value)
        except (TypeError, ValueError):
            raise RuleError(f"{key.replace('_', ' ')} is needed as a number") from None
        if not math.isfinite(value) or (spec["min"] is not None and value < spec["min"]) or (spec["max"] is not None and value > spec["max"]):
            raise RuleError(f"{key.replace('_', ' ')} must be " + " and ".join(filter(None, [f"at least {spec['min']:g}" if spec["min"] is not None else "", f"at most {spec['max']:g}" if spec["max"] is not None else ""])))
        clean[key] = value
    stuff = materials(store)["materials"].get(material)
    if m["material"] and not stuff:
        raise RuleError("Choose a material from config/materials.json")
    return {"calculation": name, "inputs": clean, "material": {material: stuff} if m["material"] else None, "result": m["function"](clean, stuff), "assumptions": m["assumptions"]}


def save(store: Store, actor: str, title: str, area: str, done: dict) -> dict:
    """Keep a calculation as an analysis record with its file as evidence."""
    m, r = METHODS[done["calculation"]], done["result"]
    out = store.workspace / "reports" / "analysis" / f"{dt.datetime.now():%Y%m%d-%H%M%S-%f}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(done, indent=1, ensure_ascii=False), encoding="utf-8")
    with store.tx():
        ev = store.add_evidence(actor, out.relative_to(store.workspace), f"Calculation: {title}", origin="Aerora calculation")["ref"]
        return store.create(actor, "analysis", title, data={"area": area, "method": m["method"], "tool": f"Aerora {m['label'].lower()}, first-order", "assumptions": m["assumptions"], "margin_of_safety": r["margin_of_safety"],
                            "result": ("Meets the limit. " if r["ok"] else "Does not meet the limit. ") + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in r.items() if k not in ("ok", "margin_of_safety"))}, links=[ev])
