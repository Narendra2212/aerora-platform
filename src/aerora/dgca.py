"""DGCA readiness: what each document group still needs, and a draft evidence pack."""
from __future__ import annotations

import csv
import datetime as dt
import io
import re
import zipfile
from pathlib import Path

from .store import RuleError, Store

# Groups as recorded in the company's certification repository, which cites DGCA Drone
# Manufacturing Circular 01 of 2025, Annexure I. Confirm the final list with the testing agency.
GROUPS = {
    "A": "Design Document", "B": "Independent Verification and Validation", "C": "Software Security Requirements",
    "D": "Internal Ground Test Reports", "E": "Internal Flight Test Reports", "F": "Third-Party Test Reports",
    "G": "Manufacturing Manual", "H": "Quality Assurance Manual", "I": "Standard Operating Procedures",
    "J": "Manufacturer-Level Maintenance Manual", "K": "User-Level Maintenance Manual", "L": "Flight/User Manual",
    "M": "Failure Mode and Effects Analysis", "N": "Bill of Materials",
}
NOTICE = ("DRAFT FOR INTERNAL REVIEW. This pack shows what evidence exists. It is not a DGCA approval, "
          "a type certificate or a statement of compliance.")


def readiness(store: Store) -> list[dict]:
    docs, out = store.items("document"), []
    for g, name in GROUPS.items():
        mine = [store.get(d["ref"]) for d in docs if d["data"].get("group") == g]
        problems = []
        for d in mine:
            if d["status"] == "approved":
                for e in (x for x in d["links"] if x["kind"] == "evidence"):
                    try:
                        store.check_evidence(e)
                    except RuleError as err:
                        problems.append(str(err))
        done = [d for d in mine if d["status"] in ("approved", "not_applicable")]
        state = ("missing" if not mine or all(d["status"] == "missing" for d in mine) else
                 "problem" if problems else "ready" if len(done) == len(mine) else "in progress")
        out.append({"group": g, "name": name, "state": state, "approved": len(done), "total": len(mine),
                    "problems": problems, "documents": [{k: d[k] for k in ("ref", "title", "status")} for d in mine]})
    return out


def _cell(text) -> str:
    return re.sub(r"\s+", " ", str(text)).replace("|", "\\|")


def _table(head, rows) -> str:
    line = lambda r: "| " + " | ".join(map(_cell, r)) + " |"  # noqa: E731
    return "\n".join([line(head), line(["---"] * len(head)), *map(line, rows)]) if rows else "_None recorded._"


def _csv(head, rows) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    # a leading = + - @ would run as a formula when the file is opened in Excel
    w.writerows([head, *([("'" + str(c)) if str(c)[:1] in ("=", "+", "-", "@") else c for c in r] for r in rows)])
    return buf.getvalue()


def build_pack(store: Store, actor: str) -> dict:
    groups, stamp = readiness(store), dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    files, attached = {}, {}
    index = [["Group", "Document", "State", "Approved"]] + [[g["group"], g["name"], g["state"], f"{g['approved']}/{g['total']}"] for g in groups]
    files["00_INDEX.md"] = f"# DGCA evidence pack\n\n**{NOTICE}**\n\nBuilt {stamp}\n\n" + _table(index[0], index[1:]) + "\n"
    for g in groups:
        parts = [f"# Group {g['group']}: {g['name']}", f"**{NOTICE}**"]
        for doc in g["documents"]:
            d = store.get(doc["ref"])
            parts += [f"## {d['ref']} {d['title']}", f"Status: **{d['status']}** | Revision: {d['data'].get('revision', 'not set')} | "
                      f"Prepared by: {d['data'].get('prepared_by', 'not set')} | Reviewed by: {d['data'].get('reviewed_by', 'not set')}",
                      d["body"] or "_No content yet._"]
            ev = [e for e in d["links"] if e["kind"] == "evidence"]
            rows = []
            for e in ev:
                try:
                    store.check_evidence(e)
                    name = f"evidence/{e['ref']}_{Path(e['data']['path']).name}"
                    attached[name], state = store.inside(e["data"]["path"]), "intact"
                except RuleError as err:
                    name, state = e["data"]["path"], f"PROBLEM: {err}"
                rows.append([e["ref"], name, e["data"]["sha256"], state])
            parts.append(_table(["Evidence", "File", "SHA-256", "State"], rows))
        if not g["documents"]:
            parts.append("**MISSING: no document has been created for this group.**")
        if g["group"] in "DEF":
            kind = {"D": ("ground", "bench"), "E": ("flight",), "F": ("third-party",)}[g["group"]]
            parts += ["## Test register", _table(["Test", "Title", "Status", "Criteria", "Result"],
                [[t["ref"], t["title"], t["status"], t["data"].get("criteria", ""), t["data"].get("result", "")]
                 for t in store.items("test") if t["data"].get("type") in kind])]
        if g["group"] == "M":
            parts += ["## Failure modes", _table(["ID", "Failure mode", "Effect", "S", "O", "D", "RPN", "Mitigation", "Status"],
                [[r["ref"], r["title"], r["data"].get("effect", ""), *(r["data"].get(k, "-") for k in ("severity", "occurrence", "detection")),
                  r.get("rpn", "-"), r["data"].get("mitigation", ""), r["status"]] for r in store.items("risk")])]
        files[f"Group_{g['group']}_{re.sub(r'[^A-Za-z]+', '_', g['name'])}.md"] = "\n\n".join(parts) + "\n"
    matrix = []
    for r in store.items("requirement"):
        full = store.get(r["ref"])
        tests = [t for t in full["links"] if t["kind"] == "test"]
        matrix.append([r["ref"], r["title"], r["data"].get("source", ""), r["status"], " ".join(f"{t['ref']}:{t['status']}" for t in tests) or "NO TEST"])
    files["compliance_matrix.csv"] = _csv(["Requirement", "Title", "Source", "Status", "Tests"], matrix)
    files["bill_of_materials.csv"] = _csv(["Part", "Title", "Manufacturer", "MPN", "Quantity", "Unit cost INR", "Unit mass g", "Status"],
        [[p["ref"], p["title"], *(p["data"].get(k, "") for k in ("manufacturer", "mpn", "quantity", "unit_cost_inr", "unit_mass_g")), p["status"]] for p in store.items("part")])
    folder = store.workspace / "reports" / "dgca"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"dgca-pack-{stamp}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(name, text)
        for name, path in attached.items():
            z.write(path, name)
    rel = target.relative_to(store.workspace).as_posix()
    with store.tx():
        store.log(actor, "dgca-pack", rel, {"groups_ready": sum(g["state"] == "ready" for g in groups)})
    return {"path": rel, "groups_ready": sum(g["state"] == "ready" for g in groups), "groups_total": len(groups)}
