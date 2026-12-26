"""What must be true before a system, production or fleet record may claim a status. The older rules are in store.py."""
from __future__ import annotations

import datetime as dt

from .errors import RuleError


def _need(item, *keys):
    empty = [k.replace("_", " ") for k in keys if item["data"].get(k) in (None, "")]
    if empty:
        raise RuleError(f"{item['ref']} needs: {', '.join(empty)}")


def _evidence(store, item, what):
    found = [i for i in item["links"] if i["kind"] == "evidence"]
    if not found:
        raise RuleError(f"{item['ref']} needs linked evidence, such as {what}")
    for e in found:
        store.check_evidence(e)


def calibrated(store, ref, day=None) -> str | None:
    """Why this instrument may not be used, or None."""
    try:
        i = store.get(ref)
    except KeyError:
        return f"{ref} is not a known instrument"
    due = i["data"].get("calibration_due")
    if i["kind"] != "instrument":
        return f"{ref} is not an instrument"
    if i["status"] != "in_use":
        return f"{ref} is out of service"
    if not due:
        return f"{ref} has no calibration date"
    return f"{ref} calibration ended on {due}" if due < (day or dt.date.today().isoformat()) else None


CLOSED = {"defect": {"closed"}, "work_order": {"complete", "cancelled"}, "maintenance": {"done"}}


def open_work(store, aircraft: str) -> list[str]:
    """Defects, work orders and maintenance that are still open on an aircraft, by link or by the aircraft field."""
    linked = {i["ref"] for i in store.get(aircraft)["links"]}
    return [f"{i['ref']} ({i['title']}) is {i['status'].replace('_', ' ')}" for kind, closed in CLOSED.items() for i in store.items(kind)
            if i["status"] not in closed and (i["ref"] in linked or i["data"].get("aircraft", "").upper() == aircraft)]


def after(store, actor, item, status):
    """What follows from a status. It runs in the same transaction as the change."""
    if item["kind"] == "inspection":
        from .production import inspected
        inspected(store, actor, item["ref"], status)
    if item["kind"] == "maintenance" and status == "done" and item["data"].get("hours_at_work") is None:
        from .fleet import _flights, usage  # the next interval starts from today's hours
        used = usage(_flights(store), item["data"]["aircraft"].strip().upper())
        store.record(actor, item["ref"], hours_at_work=used["hours"], flights_at_work=used["flights"])


def check(store, item, status):
    kind, d = item["kind"], item["data"]
    if (rule := RULES.get((kind, status))):
        rule(store, item, d)


def _design(store, item, d):
    from . import design
    if missing := design.compute(store, item)["missing"]:
        raise RuleError(f"{item['ref']} is not complete: {'; '.join(missing)}")


def _measured(store, item, d):
    _need(item, "power_w")
    _evidence(store, item, "the measurement log")


def _instruction(store, item, d):
    from .production import steps
    _need(item, "revision")
    if not steps(item["body"]):
        raise RuleError("Write the steps first, one per line, as '1. ...'")


def _work_order(store, item, d):
    if left := [str(n) for n, s in enumerate(d.get("steps") or [], 1) if not s.get("by")]:
        raise RuleError(f"{item['ref']} has steps that are not signed: {', '.join(left)}")
    if open_ := [x["ref"] for x in item["links"] if x["kind"] == "defect" and x["status"] != "closed"]:
        raise RuleError(f"{item['ref']} has open defects: {', '.join(open_)}")


def _inspected(store, item, d):
    _need(item, "type", "quantity", "accepted_quantity", "inspector", "result")
    if d["accepted_quantity"] > d["quantity"]:
        raise RuleError("More pieces are accepted than were inspected")
    if d.get("instrument") and (why := calibrated(store, d["instrument"])):
        raise RuleError(why)
    if d["type"] in ("final", "first article"):
        _evidence(store, item, "the measurement report")


def _defect(store, item, d):
    _need(item, "cause", "disposition", "corrective_action")


def _maintained(store, item, d):
    _need(item, "aircraft", "done_on", "done_by", "work_done")


def _order_approved(store, item, d):
    if item["status"] != "draft":
        raise RuleError(f"{item['ref']} is already {item['status'].replace('_', ' ')}")
    _need(item, "supplier", "lines")
    if (s := store.get(d["supplier"]))["kind"] != "supplier" or s["status"] != "approved":
        raise RuleError(f"{d['supplier']} is not an approved supplier")
    if free := [x["part"] for x in d["lines"] if not x.get("unit_cost_inr")]:
        raise RuleError(f"These lines have no price: {', '.join(free)}")


def _ordered(store, item, d):
    if item["status"] != "approved":
        raise RuleError(f"{item['ref']} must be approved before it is ordered")


def _part_received(store, item, d):
    if not any(x["received"] for x in d.get("lines") or []):
        raise RuleError("Use Receive goods on the Purchasing page")


def _received(store, item, d):
    if not d.get("lines") or any(x["received"] < x["quantity"] for x in d["lines"]):
        raise RuleError(f"{item['ref']} still has lines that were not received")


def _reopen_order(store, item, d):
    if any(x["received"] for x in d.get("lines") or []):
        raise RuleError(f"Goods were already received on {item['ref']}, so it cannot go back to draft or be cancelled")


RULES = {
    ("design", "approved"): _design, ("load", "measured"): _measured, ("interface", "agreed"): lambda s, i, d: _need(i, "from_unit", "to_unit", "type"),
    ("analysis", "reviewed"): lambda s, i, d: (_need(i, "method", "result"), _evidence(s, i, "the solver report")),
    ("work_instruction", "approved"): _instruction, ("work_order", "complete"): _work_order, ("inspection", "passed"): _inspected,
    ("inspection", "failed"): lambda s, i, d: _need(i, "inspector", "result"), ("defect", "closed"): _defect, ("maintenance", "done"): _maintained,
    ("purchase_order", "approved"): _order_approved, ("purchase_order", "ordered"): _ordered, ("purchase_order", "received"): _received,
    ("purchase_order", "part_received"): _part_received,
    ("purchase_order", "draft"): _reopen_order, ("purchase_order", "cancelled"): _reopen_order,
}
