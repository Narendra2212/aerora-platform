"""Work orders from approved instructions, signed steps, inspections and defects."""
from __future__ import annotations

import re
from collections import Counter

from .errors import RuleError

STEP = re.compile(r"^\s*\d+[.)]\s+(.+)$", re.M)
SECOND = "[second person]"


def is_person(actor: str) -> bool:
    """Anyone who signed in themselves. A step may be signed without the right to approve."""
    return actor.startswith(("human:", "member:"))


def steps(body: str) -> list[str]:
    return [s.strip() for s in STEP.findall(body or "")]


def start(store, actor, instruction, aircraft="", due="") -> dict:
    """A work order holds its own copy of the steps, so a later revision never changes work in progress."""
    win = store.get(str(instruction).strip().upper())
    if win["kind"] != "work_instruction" or win["status"] != "approved":
        raise RuleError(f"{win['ref']} is not an approved work instruction")
    craft = store.get(aircraft.strip().upper()) if aircraft else None
    if craft and craft["kind"] != "aircraft":
        raise RuleError(f"{craft['ref']} is not an aircraft")
    return store.create(actor, "work_order", win["title"], data={"aircraft": craft["ref"] if craft else "", "due": due}, links=[win["ref"], *([craft["ref"]] if craft else [])],
                        system={"instruction": win["ref"], "revision": win["data"]["revision"], "steps": [{"text": s} for s in steps(win["body"])]})


def sign(store, actor, ref, number: int, result="", instrument="", serial="") -> dict:
    """Sign the next open step. Steps go in order, and a second-person step needs someone else than the step before it."""
    from .gates import calibrated
    from .store import now
    if not is_person(actor):
        raise RuleError("Only a person can sign a work step")
    with store.tx():
        wo = store.get(ref)
        if wo["kind"] != "work_order" or wo["status"] not in ("open", "in_progress"):
            raise RuleError(f"{ref} is not an open work order")
        rows = [dict(s) for s in wo["data"]["steps"]]
        nxt = next((i for i, s in enumerate(rows) if not s.get("by")), None)
        if nxt is None or number != nxt + 1:
            raise RuleError("Every step is signed" if nxt is None else f"Step {nxt + 1} is next")
        step = rows[nxt]
        if SECOND in step["text"].lower() and nxt and rows[nxt - 1]["by"] == actor:
            raise RuleError("This step needs a second person. Whoever signed the step before it cannot sign this one")
        if "[measure]" in step["text"].lower() and not (result and instrument):
            raise RuleError("This step needs the measured value and the instrument")
        if instrument and (why := calibrated(store, instrument.strip().upper())):
            raise RuleError(why)
        step |= {k: v for k, v in {"by": actor, "at": now(), "result": result, "instrument": instrument.strip().upper(), "serial": serial}.items() if v}
        store.record(actor, ref, steps=rows)
        if wo["status"] == "open":
            store.set_status(actor, ref, "in_progress")
    return store.get(ref)


def inspected(store, actor, ref, status):
    """After an inspection: accepted pieces become stock, and rejected ones a defect record."""
    ins = store.get(ref)
    d = ins["data"]
    accepted = d["accepted_quantity"] if status == "passed" else 0
    if d.get("type") == "incoming" and d.get("part"):
        change = accepted - (d.get("stocked") or 0)
        if change:
            part = store.get(d["part"])
            count = part["data"].get("on_hand", part["data"].get("stock")) or 0
            if count + change < 0:
                raise RuleError(f"{part['ref']} has only {count:g} in stock, so these pieces were already used")
            store.record(actor, part["ref"], on_hand=count + change)
            store.record(actor, ref, stocked=accepted)
    bad = d.get("quantity", 0) - accepted if status == "passed" else d.get("quantity") or 1 if status == "failed" else 0
    if bad and not any(x["kind"] == "defect" for x in ins["links"]):
        store.create(actor, "defect", f"{ins['title']}: {bad:g} rejected", data={k: v for k, v in {"found_at": "incoming" if d.get("type") == "incoming" else "assembly", "severity": "high" if status == "failed" else "medium",
                     "part": d.get("part"), "aircraft": d.get("aircraft"), "quantity": bad}.items() if v}, links=[ref, *([d["part"]] if d.get("part") else []), *([d["aircraft"]] if d.get("aircraft") else [])])


def overview(store) -> dict:
    defects = store.items("defect")
    count = lambda key: Counter(d["data"].get(key) or "Not set" for d in defects).most_common(8)  # noqa: E731
    done = [i for i in store.items("inspection") if i["status"] in ("passed", "failed") and i["data"].get("quantity")]
    seen, good = sum(i["data"]["quantity"] for i in done), sum(i["data"].get("accepted_quantity", 0) for i in done if i["status"] == "passed")
    return {"work_orders": store.items("work_order"), "instructions": [i for i in store.items("work_instruction") if i["status"] == "approved"], "inspections": [i for i in store.items("inspection") if i["status"] == "planned"],
            "open_defects": [d for d in defects if d["status"] != "closed"], "defects_by_part": count("part"), "defects_by_cause": count("cause"), "inspected": seen, "accepted": good,
            "instruments": [{"ref": i["ref"], "title": i["title"], "due": i["data"].get("calibration_due"), "problem": _why(store, i["ref"])} for i in store.items("instrument") if i["status"] == "in_use"]}


def _why(store, ref):
    from .gates import calibrated
    return calibrated(store, ref)
