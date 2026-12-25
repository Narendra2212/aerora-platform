"""Word and PDF drafts of the 14 DGCA document groups, filled from the records.

Each section takes, in this order, the text a person wrote for it, the matching
records, or a clearly marked gap. The outline is Aerora's own working outline:
DGCA and the testing agency decide the final structure.
"""
from __future__ import annotations

import datetime as dt
import json
import re

from . import documents
from .bom import totals
from .dgca import GROUPS, _csv
from .store import RuleError, Store
from .weight import compute

NOTICE = ("DRAFT FOR INTERNAL REVIEW. Not a DGCA approval, type certificate or statement of compliance. Gaps are marked MISSING. "
          "The outline is Aerora's working outline, to be confirmed with the testing agency.")


class Sources:
    def __init__(self, store: Store):
        self.store = store

    def records(self, kind, keep=lambda i: True, fields=(), heads=()):
        rows = [[i["ref"], i["title"], *(i["data"].get(f, "") if f != "body" else i["body"] for f in fields), i["status"].replace("_", " ")]
                for i in self.store.items(kind) if keep(i)]
        return [("table", ["ID", "Title", *heads, "Status"], rows)] if rows else []

    def reqs(self, *areas):
        return lambda: self.records("requirement", lambda i: not areas or i["data"].get("area") in areas, ["source", "method"], ["Source", "Method"])

    def tests(self, *types, area=None):
        return lambda: self.records("test", lambda i: (not types or i["data"].get("type") in types) and (not area or i["data"].get("area") == area),
                                    ["type", "procedure", "criteria", "result"], ["Type", "Procedure", "Pass criteria", "Result"])

    def issues(self, *areas):
        return lambda: self.records("issue", lambda i: i["status"] != "closed" and (not areas or i["data"].get("area") in areas), ["severity", "area"], ["Severity", "Area"])

    def changes(self):
        return self.records("change", fields=["reason", "impact"], heads=["Reason", "Impact"])

    def specification(self):
        cfg = json.loads((self.store.workspace / "config" / "aircraft.json").read_text(encoding="utf-8"))
        rows = [[s["item"], s["value"], s["source"]] for s in cfg.get("specification", [])]
        names = [r[0] for r in rows]
        clash = sorted({n for n in names if len({r[1] for r in rows if r[0] == n}) > 1})
        return ([("table", ["Item", "Value", "Source"], rows)] if rows else []) + \
            ([("missing", f"one agreed value for: {', '.join(clash)}. The sources disagree")] if clash else [])

    def balance(self):
        w = compute(self.store)
        rows = [[c["configuration"], c["mass_kg"], c["worst_case_kg"], c["margin_kg"], ", ".join(map(str, c["cg_mm"] or [])) or "not known", c["verdict"]]
                for c in w["configurations"] if c["items"]]
        gaps = [("missing", f"{c['configuration']}: {p}") for c in w["configurations"] if c["items"] for p in c["problems"]]
        return [("table", ["Configuration", "Mass kg", "Worst case kg", f"Margin to {w['limit_kg']} kg", "CG x, y, z mm", "Result"], rows), *gaps] if rows else []

    def boards(self):
        rows = []
        for p in sorted((self.store.workspace / "reports" / "pcb").glob("*")):
            found = sorted(p.glob("*/summary.json"))
            if found:
                r = json.loads(found[-1].read_text(encoding="utf-8"))
                rows.append([p.name, r["checked_at"], ", ".join(r["blockers"]) or "clean"])
        return [("table", ["Board", "Checked", "Result"], rows)] if rows else []

    def firmware(self):
        last = self.store.setting("firmware.last")
        if not last:
            return []
        return [("p", f"Last run {last['at']}, model SHA-256 {last['model_sha256']}, evidence {last['evidence']}. Overall: {'passed' if last['passed'] else 'NOT PASSED'}."),
                ("table", ["Scenario", "Result", "Problems"], [[r["name"], r["status"], "; ".join(r["problems"])] for r in last["results"]])]

    def parts(self):
        out = self.records("part", lambda i: i["status"] != "obsolete", ["manufacturer", "mpn", "supplier", "country", "quantity"], ["Manufacturer", "Part number", "Supplier", "Country", "Qty"])
        return out + ([("table", ["Assembly", "Lines", "Pieces", "Cost INR", "Mass g", "Without cost", "Without mass"],
                        [[a, t["lines"], t["pieces"], round(t["cost_inr"], 2), round(t["mass_g"], 1), t["no_cost"], t["no_mass"]] for a, t in totals(self.store).items()])] if out else [])

    def part_gaps(self):
        rows = [[p["ref"], p["title"], ", ".join(m)] for p in self.store.items("part") if p["status"] != "obsolete"
                if (m := [f for f in ("manufacturer", "mpn", "supplier", "country", "quantity") if not p["data"].get(f)])]
        return [("missing", f"{len(rows)} parts have incomplete origin or quantity data"), ("table", ["Part", "Title", "Missing"], rows)] if rows else \
            [("p", "Every part has a manufacturer, part number, supplier, country and quantity.")] if self.store.items("part") else []

    def aircraft(self):
        return self.records("aircraft", fields=["serial_number", "configuration", "firmware_version", "weighed_mass_kg"], heads=["Serial number", "Configuration", "Firmware", "Mass kg"])

    def flights(self):
        return self.records("flight", lambda i: i["status"] != "planned", ["date", "location", "configuration", "duration_min", "outcome"], ["Date", "Location", "Configuration", "Minutes", "Outcome"])

    def risks(self):
        rows = [[r["ref"], r["title"], r["data"].get("cause", ""), r["data"].get("effect", ""), *(r["data"].get(k, "-") for k in ("severity", "occurrence", "detection")), r.get("rpn", "-"),
                 r["data"].get("mitigation", ""), r["status"]] for r in self.store.items("risk")]
        return [("table", ["ID", "Failure mode", "Cause", "Effect", "S", "O", "D", "RPN", "Mitigation", "Status"], rows)] if rows else []

    def risk_gaps(self):
        rows = [r["ref"] for r in self.store.items("risk") if r.get("rpn") is None or not r["data"].get("mitigation")]
        return [("missing", f"scores or a mitigation for {', '.join(rows)}")] if rows else [("p", "Every failure mode has scores and a mitigation.")] if self.store.items("risk") else []

    def open_actions(self):
        return self.records("risk", lambda i: i["status"] == "open", ["mitigation"], ["Mitigation"])

    def matrix(self):
        rows = []
        for r in self.store.items("requirement"):
            tests = [x for x in self.store.get(r["ref"])["links"] if x["kind"] == "test"]
            rows.append([r["ref"], r["title"], ", ".join(f"{t['ref']} {t['status']}" for t in tests) or "NO TEST", r["status"]])
        return [("table", ["Requirement", "Title", "Tests", "Status"], rows)] if rows else []


def outline(s: Sources) -> dict[str, list]:
    """Per group: (section, what belongs there, where it can come from)."""
    n = None
    return {
        "A": [("Purpose and intended use", "what the aircraft is for, where it may fly and its operating limits", n), ("Specification", "main dimensions, masses and performance", s.specification),
              ("System architecture", "block diagram and description of power, control, communication and payload", n), ("Weight and balance", "mass and centre of gravity for each configuration", s.balance),
              ("Structure and materials", "airframe materials, load cases and strength results", n), ("Electronics design status", "design checks of each circuit board", s.boards),
              ("Requirements", "design requirements", s.reqs()), ("Design changes", "change history", s.changes), ("Known design issues", "open issues", s.issues())],
        "B": [("Independence of the reviewer", "who did the verification, and proof that they did not do the design", n), ("Scope and method", "what was verified and how", n),
              ("Requirement to test matrix", "requirements with their tests", s.matrix), ("Findings", "findings and how each one was closed", s.issues()), ("Conclusion", "signed conclusion of the independent reviewer", n)],
        "C": [("Software items and versions", "firmware, ground station and other software with versions", lambda: s.records("release", fields=["version", "commit"], heads=["Version", "Commit"])),
              ("Security requirements", "requirements for authentication, encryption, updates and data protection", n), ("Command link protection", "how command and telemetry are authenticated and encrypted", n),
              ("Firmware update protection", "how only signed firmware can be installed", n), ("Software requirements", "firmware and ground station requirements", s.reqs("firmware", "gcs")),
              ("Security test results", "results of security tests", s.tests("software")), ("Open software issues", "open issues", s.issues("firmware", "gcs"))],
        "D": [("Test setup and instruments", "instruments with calibration dates", n), ("Ground and bench tests", "tests with criteria and results", s.tests("ground", "bench")), ("Firmware fault simulations", "result of the fault scenarios", s.firmware), ("Conclusion", "signed test conclusion", n)],
        "E": [("Flight test plan and safety", "test area, permissions, crew and safety measures", n), ("Flight tests", "tests with criteria and results", s.tests("flight")), ("Flights", "flight log", s.flights), ("Conclusion", "signed test conclusion", n)],
        "F": [("Laboratories and accreditation", "name and accreditation of each laboratory", n), ("Third-party tests", "tests with results", s.tests("third-party")), ("Laboratory reports", "original signed reports, attached as evidence", n)],
        "G": [("Facility and responsibilities", "production site, people and responsibilities", n), ("Assembly procedure", "step-by-step assembly with torque values and photographs", n), ("Electronics production", "board assembly, inspection and programming", n),
              ("Parts", "parts used in production", s.parts), ("Serial number and traceability", "how serial numbers are assigned", s.aircraft), ("Acceptance test of each aircraft", "end-of-line test procedure and limits", n)],
        "H": [("Quality policy and organisation", "policy, roles and authority to stop production", n), ("Supplier control", "how suppliers are chosen and parts inspected", n), ("Document and change control", "how changes are approved", s.changes),
              ("Nonconforming product", "how defects are recorded and handled", s.issues()), ("Traceability records", "build records", s.aircraft), ("Calibration and internal audits", "calibration schedule and audit plan", n)],
        "I": [("Roles and training", "crew roles and required training", n), ("Site survey and permissions", "checks before arriving and at the site", n), ("Pre-flight checklist", "numbered checklist", n), ("Painting operation", "take-off, painting, refill and landing", n),
              ("Tether operation", "tether handling, limits and exclusion zone", n), ("Emergency procedures", "link loss, power loss, paint leak, person entering the area", n), ("Post-flight checklist", "numbered checklist", n)],
        "J": [("Maintenance organisation", "who may do manufacturer-level work", n), ("Inspection schedule", "intervals by flight hours and calendar time", n), ("Repair procedures", "motor, ESC, flight controller, arm and tether repair", n), ("Parts and life limits", "life limit for each part", n), ("Return to service tests", "tests after repair", n), ("Spare parts", "parts list", s.parts)],
        "K": [("Daily care and cleaning", "cleaning, including paint residue", n), ("Battery care", "charging, storage and damage signs", n), ("User inspection schedule", "what the user checks and when", n), ("Faults the user may fix", "fault table", n), ("When to contact the manufacturer", "limits of user maintenance", n)],
        "L": [("Description of the aircraft", "parts and controls", n), ("Limits", "mass, wind, temperature, height and distance limits", s.specification), ("Weight and balance", "loading table", s.balance), ("Setup and pre-flight", "step-by-step setup", n), ("Flying and painting", "normal operation", n), ("Warnings and failsafes", "what each warning means and what the aircraft does", s.reqs("firmware")), ("Emergency actions", "actions for each emergency", n)],
        "M": [("Method and scoring", "scoring scales for severity, occurrence and detection", n), ("Failure modes", "failure modes", s.risks), ("Incomplete entries", "completeness", s.risk_gaps), ("Open actions", "actions that are still open", s.open_actions)],
        "N": [("Parts list", "all parts", s.parts), ("Incomplete entries", "completeness", s.part_gaps), ("Make, model and origin of main components", "supplier declarations for motors, ESCs, batteries, radio and flight controller", n)],
    }


def written(body: str) -> dict[str, str]:
    """Text a person wrote in a document record, by '## Section' heading."""
    parts = re.split(r"^##\s+(.+?)\s*$", body or "", flags=re.M)
    return {k.lower(): v.strip() for k, v in zip(parts[1::2], parts[2::2]) if v.strip()}


def build(store: Store, actor: str) -> dict:
    now, s = dt.datetime.now(), Sources(store)
    folder = store.workspace / "reports" / "dgca" / f"documents-{now:%Y%m%d-%H%M%S-%f}"
    result, gaps = [], []
    for group, sections in outline(s).items():
        records = [store.get(d["ref"]) for d in store.items("document") if d["data"].get("group") == group and d["status"] != "not_applicable"]
        rec = next((d for d in records if d["status"] != "missing"), records[0] if records else None)
        data, texts, blocks, mine = (rec["data"] if rec else {}), {}, [], []
        for d in records:
            texts |= written(d["body"])
        for heading, need, source in sections:
            blocks.append(("h", heading))
            text, found = texts.pop(heading.lower(), None), source() if source else []
            if text:
                blocks.append(("p", text))
            blocks += found or ([] if text else [("missing", need)])
        for heading, text in texts.items():  # nothing that a person wrote is dropped
            blocks += [("h", heading[:1].upper() + heading[1:]), ("p", text)]
        blocks.append(("h", "Evidence"))
        rows = []
        for e in {e["ref"]: e for d in records for e in d["links"] if e["kind"] == "evidence"}.values():
            try:
                store.check_evidence(e)
                rows.append([e["ref"], e["data"]["path"], e["data"]["sha256"]])
            except RuleError as err:
                blocks.append(("missing", str(err)))
        blocks.append(("table", ["Evidence", "File", "SHA-256"], rows) if rows else ("missing", "evidence files for this document"))
        facts = [(label, data.get(key)) for label, key in (("Document number", "number"), ("Revision", "revision"), ("Prepared by", "prepared_by"), ("Reviewed by", "reviewed_by"))]
        mine += [f"{k.lower()} on the cover page" for k, v in facts if not v]
        mine += [b[1] for b in blocks if b[0] == "missing"]
        facts = [(k, v or "[MISSING]") for k, v in facts] + [("Record", rec["ref"] if rec else "[MISSING]"), ("Record status", rec["status"] if rec else "missing"), ("Generated", f"{now:%d %b %Y %H:%M}")]
        title = f"Group {group}: {GROUPS[group]}"
        files = documents.write(folder, f"Group_{group}_{re.sub(r'[^A-Za-z]+', '_', GROUPS[group])}", title, NOTICE, facts, blocks)
        gaps += [[group, GROUPS[group], g] for g in mine]
        result.append({"group": group, "name": GROUPS[group], "gaps": len(mine), "files": [p.relative_to(store.workspace).as_posix() for p in files]})
    (folder / "GAPS.csv").write_text(_csv(["Group", "Document", "Missing"], gaps), encoding="utf-8-sig", newline="")
    rel = folder.relative_to(store.workspace).as_posix()
    with store.tx():
        store.log(actor, "dgca-documents", rel, {"gaps": len(gaps)})
    store.save_setting("dgca.documents", {"folder": rel, "at": now.isoformat(timespec="minutes"), "documents": result, "gaps": len(gaps), "gaps_file": f"{rel}/GAPS.csv"})
    return store.setting("dgca.documents")
