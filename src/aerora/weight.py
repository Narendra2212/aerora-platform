"""Weight and balance for each configuration, with the worst case and every gap shown."""
from __future__ import annotations

import json

from .store import Store


def compute(store: Store) -> dict:
    cfg = json.loads((store.workspace / "config" / "aircraft.json").read_text(encoding="utf-8"))
    items, limit, out = store.items("mass"), cfg["mass_limit_kg"], []
    named = {c.strip().lower() for i in items for c in i["data"].get("configurations", "").split(",") if c.strip()}
    for conf in cfg["configurations"]:
        mine = [i for i in items if conf.lower() in {c.strip().lower() for c in i["data"].get("configurations", "").split(",")} | ({conf.lower()} if "all" in i["data"].get("configurations", "").lower().replace(" ", "").split(",") else set())]
        known = [i["data"] for i in mine if i["data"].get("mass_kg") is not None]
        total = sum(d["mass_kg"] for d in known)
        # An unstated tolerance counts as 10%, so an estimate never looks exact.
        worst = sum(d["mass_kg"] * (1 + d.get("tolerance_pct", 10) / 100) for d in known)
        placed = [d for d in known if all(d.get(k) is not None for k in ("x_mm", "y_mm", "z_mm"))]
        pm = sum(d["mass_kg"] for d in placed)
        cg = [round(sum(d["mass_kg"] * d[k] for d in placed) / pm, 1) for k in ("x_mm", "y_mm", "z_mm")] if pm else None
        problems = [f"{i['ref']} has no mass" for i in mine if i["data"].get("mass_kg") is None]
        unplaced = [i["ref"] for i in mine if i["data"] not in placed and i["data"].get("mass_kg") is not None]
        if unplaced:
            problems.append(f"No position for {', '.join(unplaced)}, so the centre of gravity is incomplete")
        if cg:
            for axis, value in zip("xyz", cg):
                low, high = (cfg.get("cg_limits_mm") or {}).get(axis) or (None, None)
                if low is not None and not low <= value <= high:
                    problems.append(f"Centre of gravity {axis} is {value:g} mm, outside {low:g} to {high:g} mm")
        if not any((cfg.get("cg_limits_mm") or {}).values()):
            problems.append("No centre of gravity limits are set in config/aircraft.json")
        verdict = "no data" if not known else "over limit" if total > limit else "at risk" if worst > limit else \
            "incomplete" if any("has no mass" in p for p in problems) else "within limit"
        out.append({"configuration": conf, "mass_kg": round(total, 3), "worst_case_kg": round(worst, 3), "margin_kg": round(limit - total, 3),
                    "worst_margin_kg": round(limit - worst, 3), "cg_mm": cg, "verdict": verdict, "problems": problems, "items": len(mine),
                    "weighed": sum(i["status"] == "weighed" for i in mine)})
    return {"limit_kg": limit, "limit_source": cfg["mass_limit_source"], "configurations": out,
            "unassigned": [i["ref"] for i in items if not i["data"].get("configurations")],
            "unknown_configurations": sorted(named - {c.lower() for c in cfg["configurations"]} - {"all"})}
