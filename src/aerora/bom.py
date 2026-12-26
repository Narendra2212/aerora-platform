"""Bill of materials: import from KiCad schematics, supplier price files and Fusion, with totals that show their gaps."""
from __future__ import annotations

import csv
import re
from pathlib import Path

from .boards import Boards
from .store import RuleError, Store

TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([()])|([^\s()"]+)')
MPN = ("MPN", "MFR PT", "Mfr Part", "Manufacturer Part Number", "Manufacturer_Part_Number", "Part Number")
FIELDS = ("quantity", "references", "mpn", "manufacturer", "package", "unit_mass_g", "assembly")


def sexpr(text: str) -> list:
    """KiCad's file format as nested lists."""
    stack = [[]]
    for quoted, bracket, word in TOKEN.findall(text):
        if bracket == "(":
            stack.append([])
        elif bracket == ")":
            done = stack.pop()
            stack[-1].append(done)
        else:
            stack[-1].append(word or re.sub(r"\\(.)", r"\1", quoted))
    if len(stack) != 1 or not stack[0]:
        raise RuleError("The KiCad file is damaged or incomplete")
    return stack[0][0]


def _all(node, name):
    return [x for x in node if isinstance(x, list) and x and x[0] == name]


def symbols(sheets: list[Path]) -> list[dict]:
    """One row per placed part, including parts on sheets that are used more than once."""
    rows = {}
    for sheet in sheets:
        for s in _all(sexpr(sheet.read_text(encoding="utf-8")), "symbol"):
            flag = {k: (v[0][1] if (v := _all(s, k)) else None) for k in ("dnp", "in_bom")}
            props = {p[1]: p[2] for p in _all(s, "property")}
            refs = {r[1] for i in _all(s, "instances") for proj in _all(i, "project") for path in _all(proj, "path") for r in _all(path, "reference")}
            for ref in refs or {props.get("Reference", "")}:
                if ref and not ref.startswith("#") and flag["dnp"] != "yes" and flag["in_bom"] != "no":
                    rows[ref] = props  # units of one part share a reference
    return [{"ref": r, **p} for r, p in rows.items()]


def kicad_rows(store: Store, rel: str) -> tuple[str, list[dict]]:
    pcb, sch = Boards(store).design(rel)
    if not sch:
        raise RuleError("This design has no schematic")
    groups = {}
    for s in symbols(Boards.sheets(sch)):
        mpn = next((s[k].strip() for k in MPN if s.get(k, "").strip()), "")
        package = s.get("Footprint", "").split(":")[-1]
        key = mpn.lower() or f"{s.get('Value', '')}|{package}".lower()
        g = groups.setdefault(key, {"title": s.get("Value") or mpn or "No value", "mpn": mpn, "package": package, "manufacturer": s.get("Manufacturer", ""),
                                    "assembly": sch.stem, "source_key": f"kicad:{sch.stem}:{key}", "refs": []})
        g["refs"].append(s["ref"])
    natural = lambda r: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", r)]  # noqa: E731
    return sch.stem, [{**{k: v for k, v in g.items() if k != "refs"}, "quantity": len(g["refs"]), "references": " ".join(sorted(g["refs"], key=natural))} for g in groups.values()]


def upsert(store: Store, actor: str, source: str, rows: list[dict]) -> dict:
    """Add new parts and update imported ones. Approved parts are never changed, only reported."""
    out = {"added": 0, "updated": 0, "unchanged": 0, "approved_but_different": [], "no_longer_used": []}
    with store.tx():
        known = {p["data"]["source_key"]: p for p in store.items("part") if p["data"].get("source_key", "").startswith(source + ":")}
        for row in rows:
            data = {k: row[k] for k in FIELDS if row.get(k) not in (None, "")}
            old = known.pop(row["source_key"], None)
            if old is None:
                store.create(actor, "part", row["title"], data=data | {"source_key": row["source_key"]})
                out["added"] += 1
            elif all(old["data"].get(k) == (float(v) if isinstance(v, (int, float)) else v) for k, v in data.items()):
                out["unchanged"] += 1
            elif old["status"] == "approved":
                out["approved_but_different"].append(old["ref"])
            else:
                store.update(actor, old["ref"], data=data)
                out["updated"] += 1
        for old in known.values():
            out["no_longer_used"].append(old["ref"])
            if old["status"] == "candidate":
                store.set_status(actor, old["ref"], "obsolete", "No longer in the design")
    return out


def import_kicad(store: Store, actor: str, rel: str) -> dict:
    stem, rows = kicad_rows(store, rel)
    return {"design": stem, "lines": len(rows), "without_part_number": sum(not r["mpn"] for r in rows)} | upsert(store, actor, f"kicad:{stem}", rows)


def import_prices(store: Store, actor: str, rel: str) -> dict:
    """Read price, stock and supplier from a CSV with a part number column. Other columns are ignored."""
    names = {"mpn": ("mpn", "part number", "manufacturer part number", "mfr part #"), "unit_cost_inr": ("unit cost inr", "unit price inr", "price inr", "unit_cost_inr"),
             "stock": ("stock", "in stock", "quantity available"), "supplier": ("supplier", "vendor"), "unit_mass_g": ("unit mass g", "mass g", "unit_mass_g")}
    with store.inside(rel).open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        head = {h.strip().lower(): h for h in reader.fieldnames or []}
        cols = {k: next((head[n] for n in ns if n in head), None) for k, ns in names.items()}
        if not cols["mpn"] or not any(cols[k] for k in cols if k != "mpn"):
            raise RuleError("The CSV needs a column 'MPN' and at least one of 'Unit cost INR', 'Stock', 'Supplier' or 'Unit mass g'")
        rows = {r[cols["mpn"]].strip().lower(): r for r in reader if (r[cols["mpn"]] or "").strip()}
    out = {"updated": 0, "approved_skipped": [], "not_in_bom": 0}
    used = set()
    with store.tx():
        for p in store.items("part"):
            key = p["data"].get("mpn", "").lower()
            if key not in rows:
                continue
            used.add(key)
            if p["status"] == "approved":
                out["approved_skipped"].append(p["ref"])
                continue
            store.update(actor, p["ref"], data={k: rows[key][c].replace(",", "").strip() if k != "supplier" else rows[key][c].strip()
                                                for k, c in cols.items() if c and k != "mpn" and (rows[key][c] or "").strip()})
            out["updated"] += 1
    out["not_in_bom"] = len(rows.keys() - used)
    return out


def totals(store: Store) -> dict:
    out = {}
    for p in store.items("part"):
        if p["status"] == "obsolete":
            continue
        d, t = p["data"], out.setdefault(p["data"].get("assembly") or "Not assigned", {"lines": 0, "pieces": 0, "cost_inr": 0, "mass_g": 0, "no_cost": 0, "no_mass": 0, "no_quantity": 0, "short": []})
        n = d.get("quantity") or 0
        t["lines"] += 1
        t["pieces"] += n
        t["cost_inr"] += n * (d.get("unit_cost_inr") or 0)
        t["mass_g"] += n * (d.get("unit_mass_g") or 0)
        t["no_cost"] += d.get("unit_cost_inr") is None
        t["no_mass"] += d.get("unit_mass_g") is None
        t["no_quantity"] += not n
        have = d.get("on_hand", d.get("stock"))  # counted at goods-in, or typed in
        if have is not None and have < n:
            t["short"].append(p["ref"])
    return out
