"""Hours, flights and cycles of the fleet, and what maintenance that makes due."""
from __future__ import annotations

import datetime as dt
import json

from .store import RuleError, Store, is_human


def _flights(store: Store) -> list[dict]:
    """A flight counts once it was flown. Its aircraft and battery come from a link or from its fields."""
    kinds = {i["ref"]: k for k in ("aircraft", "battery") for i in store.items(k)}
    out, links = [], {}
    for r in store.rows("SELECT src, dst FROM links"):
        links.setdefault(r["src"], set()).add(r["dst"])
        links.setdefault(r["dst"], set()).add(r["src"])
    for f in store.items("flight"):
        if f["data"].get("outcome") == "aborted" and not f["data"].get("duration_min"):
            continue
        have = {f["data"].get(k, "").strip().upper() for k in ("aircraft", "battery")} | links.get(f["ref"], set())
        out.append({"date": f["data"].get("date") or f["created_at"][:10], "hours": (f["data"].get("duration_min") or 0) / 60, "no_time": f["data"].get("duration_min") is None,
                    "aircraft": {r for r in have if kinds.get(r) == "aircraft"}, "battery": {r for r in have if kinds.get(r) == "battery"}, "ref": f["ref"]})
    return out


def usage(flights, ref, kind="aircraft") -> dict:
    mine = [f for f in flights if ref in f[kind]]
    return {"flights": len(mine), "hours": round(sum(f["hours"] for f in mine), 2), "last": max((f["date"] for f in mine), default=None), "without_time": [f["ref"] for f in mine if f["no_time"]]}


def due(rule: dict, done: dict | None, used: dict, start: str, cfg: dict, today: dt.date) -> dict:
    """What is left until this item is due. `done` is the last time it was done, `start` the day the aircraft began."""
    d = done["data"] if done else {}
    since = {"hours": used["hours"] - (d.get("hours_at_work") or 0), "flights": used["flights"] - (d.get("flights_at_work") or 0), "days": (today - dt.date.fromisoformat(d.get("done_on") or start)).days}
    left = {k: round(rule[f"every_{k}"] - since[k], 2) for k in since if rule.get(f"every_{k}")}
    late = [k for k, v in left.items() if v <= 0]
    soon = [k for k, v in left.items() if 0 < v <= {"hours": cfg["warn_hours"], "days": cfg["warn_days"], "flights": 2}[k]]
    return {"name": rule["name"], "left": left, "state": "due" if late else "soon" if soon else "ok", "last_done": d.get("done_on")}


def overview(store: Store, today: dt.date | None = None) -> dict:
    today, cfg = today or dt.date.today(), json.loads((store.workspace / "config" / "maintenance.json").read_text(encoding="utf-8"))
    flights, work, out = _flights(store), store.items("maintenance"), []
    for a in store.items("aircraft"):
        used, rows = usage(flights, a["ref"]), []
        if a["status"] in ("released", "in_service"):
            for rule in cfg["schedule"]:
                past = [w for w in work if w["status"] == "done" and w["data"].get("aircraft") == a["ref"] and w["data"].get("schedule") == rule["name"]]
                rows.append(due(rule, max(past, key=lambda w: w["data"].get("done_on", ""), default=None), used, a["created_at"][:10], cfg, today))
        still = [w for w in work if w["status"] != "done" and w["data"].get("aircraft") == a["ref"]]
        out.append({"ref": a["ref"], "title": a["title"], "status": a["status"], **used, "schedule": rows, "open_work": [{"ref": w["ref"], "title": w["title"], "due": w["data"].get("due")} for w in still],
                    "grounded_by": [w["ref"] for w in still] + [r["name"] for r in rows if r["state"] == "due"]})
    packs = []
    for b in store.items("battery"):
        d, used = b["data"], usage(flights, b["ref"], "battery")
        cycles = (d.get("cycles_before") or 0) + used["flights"]
        health = round(100 * d["measured_capacity_ah"] / d["capacity_ah"], 1) if d.get("measured_capacity_ah") and d.get("capacity_ah") else None
        problems = []
        if d.get("max_cycles") and cycles >= d["max_cycles"]:
            problems.append(f"{cycles:g} cycles, limit {d['max_cycles']:g}")
        if health is not None and health < d.get("min_health_pct", 80):
            problems.append(f"{health:g}% of its capacity is left, limit {d.get('min_health_pct', 80):g}%")
        gaps = [t for t, bad in (("no cycle limit is set", not d.get("max_cycles")), ("the capacity was never measured", health is None)) if bad]
        packs.append({"ref": b["ref"], "title": b["title"], "status": b["status"], "serial_number": d.get("serial_number"), "cycles": cycles, "max_cycles": d.get("max_cycles"), "health_pct": health, "resistance_mohm": d.get("resistance_mohm"),
                      "measured_on": d.get("measured_on"), "problems": problems, "gaps": gaps})
    return {"aircraft": out, "batteries": packs, "schedule": cfg["schedule"], "flights_without_aircraft": [f["ref"] for f in flights if not f["aircraft"]]}


def plan(store: Store, actor: str) -> dict:
    """Open a maintenance record for each item that is due and has none open."""
    made = []
    with store.tx():
        view = overview(store)
        tasks = {r["name"]: r["task"] for r in view["schedule"]}
        still = {(w["data"].get("aircraft"), w["data"].get("schedule")) for w in store.items("maintenance") if w["status"] != "done"}
        for a in view["aircraft"]:
            for r in a["schedule"]:
                if r["state"] == "due" and (a["ref"], r["name"]) not in still:
                    made.append(store.create(actor, "maintenance", f"{r['name']}: {a['title']}", tasks[r["name"]], {"aircraft": a["ref"], "type": "scheduled", "due": f"{dt.date.today()}"}, [a["ref"]], system={"schedule": r["name"]})["ref"])
    return {"opened": made}


def finish(store: Store, actor: str, ref: str, b: dict) -> dict:
    """Close maintenance with what was done. The aircraft's hours are noted with it, so the next interval starts here."""
    if not is_human(actor):
        raise RuleError("Only a person who can approve may sign off maintenance")
    with store.tx():
        m = store.get(ref)
        if m["kind"] != "maintenance" or m["status"] == "done":
            raise RuleError(f"{ref} is not open maintenance")
        store.update(actor, ref, data={k: b[k] for k in ("work_done", "cause", "parts_replaced", "done_by") if b.get(k)} | {"done_on": b.get("done_on") or f"{dt.date.today()}"})
        return store.set_status(actor, ref, "done")
