"""Weekly progress report and aircraft build record, as Word and PDF."""
from __future__ import annotations

import datetime as dt
import json
import re

from . import documents
from .dgca import readiness
from .store import RuleError, Store
from .weight import compute


def progress(store: Store, today: dt.date | None = None) -> dict:
    today = today or dt.date.today()
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)).isoformat()
    tasks, late = store.items("task"), lambda i: bool(i["data"].get("due")) and i["data"]["due"] < today.isoformat() and i["status"] != "done"  # noqa: E731
    soon = (today + dt.timedelta(days=7)).isoformat()
    miles = []
    for m in store.items("milestone"):
        if m["status"] == "done":
            continue
        links = store.get(m["ref"])["links"]
        why = [f"{x['ref']} is blocked" for x in links if x["kind"] == "task" and x["status"] == "blocked"]
        why += [f"{x['ref']} is overdue" for x in links if x["kind"] == "task" and late(x)]
        why += [f"{x['ref']} is a {x['data']['severity']} issue" for x in links if x["kind"] == "issue" and x["status"] != "closed" and x["data"].get("severity") in ("high", "critical")]
        why += [f"{x['ref']} is not decided" for x in links if x["kind"] == "decision" and x["status"] == "open"]
        if late(m):
            why.insert(0, f"it was due on {m['data']['due']}")
        if why:
            miles.append({"ref": m["ref"], "title": m["title"], "why": why})
    log = [r | {"detail": json.loads(r["detail"])} for r in store.rows("SELECT ts,action,ref,detail FROM audit WHERE ts>=? ORDER BY id", since)]
    done = {r["ref"] for r in log if r["action"] == "status" and r["detail"].get("to") in ("done", "closed", "verified", "passed", "approved", "implemented", "decided", "released")}
    known = {i["ref"]: i for i in store.items()}
    brief = lambda i: {"ref": i["ref"], "title": i["title"], "owner": i["data"].get("owner", ""), "due": i["data"].get("due", "")}  # noqa: E731
    return {"today": today.isoformat(), "overdue": [brief(t) for t in sorted(filter(late, tasks), key=lambda t: t["data"]["due"])],
            "due_soon": [brief(t) for t in tasks if t["status"] != "done" and today.isoformat() <= t["data"].get("due", "") <= soon],
            "blocked": [brief(t) | {"by": t["data"].get("blocked_by", "")} for t in tasks if t["status"] == "blocked"], "blocked_milestones": miles,
            "finished": [{"ref": r, "title": known[r]["title"], "status": known[r]["status"]} for r in sorted(done) if r in known],
            "new_issues": [{"ref": i["ref"], "title": i["title"], "severity": i["data"].get("severity", "")} for i in store.items("issue") if i["created_at"] >= since],
            "no_due_date": sum(t["status"] != "done" and not t["data"].get("due") for t in tasks), "tasks": len(tasks), "tasks_done": sum(t["status"] == "done" for t in tasks),
            "waiting": len(store.rows("SELECT id FROM runs WHERE status='pending'")), "decisions": [brief(d) for d in store.items("decision") if d["status"] == "open"],
            "dgca_ready": sum(g["state"] == "ready" for g in readiness(store)), "last": store.setting("weekly.last")}


def weekly(store: Store, actor: str) -> dict:
    p, now = progress(store), dt.datetime.now()
    table = lambda heads, rows, none: ("table", heads, rows) if rows else ("p", none)  # noqa: E731
    blocks = [("p", f"{p['tasks_done']} of {p['tasks']} tasks are done. {len(p['overdue'])} are overdue. {p['dgca_ready']} of 14 DGCA groups are ready. {p['waiting']} approvals are waiting."),
              ("h", "Blocked milestones"), table(["ID", "Milestone", "Why"], [[m["ref"], m["title"], "; ".join(m["why"])] for m in p["blocked_milestones"]], "None that the records show."),
              ("h", "Overdue tasks"), table(["ID", "Task", "Owner", "Due"], [[t["ref"], t["title"], t["owner"], t["due"]] for t in p["overdue"]], "None."),
              ("h", "Blocked tasks"), table(["ID", "Task", "Owner", "Blocked by"], [[t["ref"], t["title"], t["owner"], t["by"]] for t in p["blocked"]], "None."),
              ("h", "Due in the next seven days"), table(["ID", "Task", "Owner", "Due"], [[t["ref"], t["title"], t["owner"], t["due"]] for t in p["due_soon"]], "None."),
              ("h", "Finished this week"), table(["ID", "Record", "Status"], [[t["ref"], t["title"], t["status"]] for t in p["finished"]], "Nothing was finished."),
              ("h", "New issues this week"), table(["ID", "Issue", "Severity"], [[t["ref"], t["title"], t["severity"]] for t in p["new_issues"]], "None."),
              ("h", "Decisions waiting"), table(["ID", "Decision"], [[t["ref"], t["title"]] for t in p["decisions"]], "None.")]
    if p["no_due_date"]:
        blocks.append(("p", f"{p['no_due_date']} open tasks have no due date, so they can never show as overdue."))
    files = documents.write(store.workspace / "reports" / "weekly", f"weekly-{now:%Y%m%d-%H%M%S-%f}", f"Weekly progress, {now:%d %b %Y}", "Aerora Dynamics, internal", [("Period", f"7 days to {now:%d %b %Y}")], blocks)
    last = {"at": now.isoformat(timespec="minutes"), "files": [f.relative_to(store.workspace).as_posix() for f in files]}
    store.save_setting("weekly.last", last)
    with store.tx():
        store.log(actor, "weekly-report", last["files"][0], {"overdue": len(p["overdue"])})
    return last | {"overdue": len(p["overdue"]), "blocked_milestones": len(p["blocked_milestones"])}


def build_record(store: Store, actor: str, ref: str) -> dict:
    a = store.get(ref)
    if a["kind"] != "aircraft":
        raise RuleError(f"{ref} is not an aircraft")
    of = lambda kind: [x for x in a["links"] if x["kind"] == kind]  # noqa: E731
    d, limit = a["data"], compute(store)["limit_kg"]
    fields = [(k.replace("_", " ").capitalize(), d.get(k)) for k in ("serial_number", "uin", "configuration", "firmware_version", "gcs_version", "build_date", "built_by", "inspected_by", "weighed_mass_kg")]
    gaps = [f"{k.lower()}" for k, v in fields if v in (None, "")]
    blocks = [("p", a["body"])] if a["body"] else []

    def section(title, need, heads, rows):
        blocks.append(("h", title))
        if rows:
            blocks.append(("table", heads, rows))
        else:
            blocks.append(("missing", need))
            gaps.append(need)

    section("Installed components", "serialised components", ["ID", "Component", "Serial number", "Lot", "Part", "Status"],
            [[c["ref"], c["title"], c["data"].get("serial_number", "MISSING"), c["data"].get("lot", ""), c["data"].get("part", ""), c["status"]] for c in of("component")])
    section("Acceptance tests", "acceptance tests", ["ID", "Test", "Criteria", "Result", "Status"], [[t["ref"], t["title"], t["data"].get("criteria", ""), t["data"].get("result", ""), t["status"]] for t in of("test")])
    blocks.append(("h", "Mass"))
    mass = d.get("weighed_mass_kg")
    if mass is None:
        blocks.append(("missing", "the weighed mass"))
    else:
        blocks.append(("p", f"Weighed mass as recorded: {mass:g} kg. The limit for take-off, with paint and battery, is {limit:g} kg." + (" THE RECORDED MASS IS OVER THE LIMIT." if mass > limit else "")))
    for title, kind, none in (("Issues", "issue", "No issue is linked."), ("Flights", "flight", "No flight is linked."), ("Changes", "change", "No change is linked.")):
        rows = [[x["ref"], x["title"], x["status"].replace("_", " ")] for x in of(kind)]
        blocks += [("h", title), ("table", ["ID", "Title", "Status"], rows) if rows else ("p", none)]
    rows = []
    for e in of("evidence"):
        try:
            store.check_evidence(e)
            rows.append([e["ref"], e["data"]["path"], e["data"]["sha256"], "intact"])
        except RuleError as err:
            rows.append([e["ref"], e["data"]["path"], e["data"]["sha256"], f"PROBLEM: {err}"])
    blocks += [("h", "Evidence"), ("table", ["ID", "File", "SHA-256", "State"], rows) if rows else ("missing", "evidence files")]
    history = store.rows("SELECT ts,actor,detail FROM audit WHERE ref=? AND action='status' ORDER BY id", ref)
    blocks += [("h", "Release history"), ("table", ["When (UTC)", "Who", "From", "To"], [[h["ts"][:16], h["actor"].split(":", 1)[-1], (x := json.loads(h["detail"])).get("from"), x.get("to")] for h in history]) if history else ("p", "No status change yet.")]
    draft = a["status"] in ("building", "inspected")
    notice = "DRAFT. This aircraft is not released." if draft else "Internal build record. Not a certificate of airworthiness or a DGCA approval."
    name = f"{ref}-{re.sub(r'[^A-Za-z0-9-]+', '_', d.get('serial_number', 'no-serial'))}-{dt.datetime.now():%Y%m%d-%H%M%S-%f}"
    files = documents.write(store.workspace / "reports" / "builds", name, f"Build record {d.get('serial_number', ref)}", notice,
                            [("Record", ref), ("Aircraft", a["title"]), ("Status", a["status"].replace("_", " ")), *((k, v if v not in (None, "") else "[MISSING]") for k, v in fields)], blocks)
    with store.tx():
        store.log(actor, "build-record", ref, {"file": files[0].name})
    return {"files": [f.relative_to(store.workspace).as_posix() for f in files], "gaps": gaps}
