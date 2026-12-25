"""Parametric CAD: change named parameters in Fusion, then read mass and centre of gravity and export STEP."""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

from .store import RuleError, sha256

VALUE = re.compile(r"-?\d+(\.\d+)? (mm|cm|m|deg)")

READ = """
params = {p.name: p.expression for p in design.userParameters}
__return__ = json.dumps({"document": app.activeDocument.name, "parameters": params})
"""
CHANGE = """
wanted = json.loads(%s)
def _broken():
    design.computeAll()
    out = []
    for i in range(design.timeline.count):
        item = design.timeline.item(i)
        try:
            if item.healthState == adsk.fusion.FeatureHealthStates.ErrorFeatureHealthState:
                out.append(item.name)
        except RuntimeError:
            pass
    return out
_old = {}
_before = _broken()
_error = None
try:
    for _name, _value in wanted.items():
        _p = design.userParameters.itemByName(_name)
        _old[_name] = _p.expression
        _p.expression = _value
    _new = [n for n in _broken() if n not in _before]
    if _new:
        _error = "These features fail with the new values: " + ", ".join(_new[:10])
except Exception as _e:
    _error = str(_e)
if _error:
    for _name, _value in _old.items():
        design.userParameters.itemByName(_name).expression = _value
    design.computeAll()
__return__ = json.dumps({"error": _error, "old": _old})
"""
MEASURE = """
_p = rootComp.getPhysicalProperties(adsk.fusion.CalculationAccuracy.HighCalculationAccuracy)
_c = _p.centerOfMass
__return__ = json.dumps({"mass_kg": _p.mass, "cg_mm": [_c.x * 10, _c.y * 10, _c.z * 10], "volume_cm3": _p.volume})
"""
EXPORT = """
_m = design.exportManager
__return__ = json.dumps({"ok": _m.execute(_m.createSTEPExportOptions(json.loads(%s), rootComp))})
"""
PARTS = """
_n = {}
for _o in rootComp.allOccurrences:
    _n[_o.component.id] = _n.get(_o.component.id, 0) + 1
_out = []
for _c in design.allComponents:
    if _c == rootComp or _c.bRepBodies.count == 0 or _c.id not in _n:
        continue
    _mass = sum(_b.physicalProperties.mass for _b in _c.bRepBodies)
    _out.append({"id": _c.id, "name": _c.name, "part_number": _c.partNumber, "quantity": _n[_c.id], "mass_g": _mass * 1000,
                 "material": _c.material.name if _c.material else ""})
__return__ = json.dumps({"document": app.activeDocument.name, "parts": _out, "loose_bodies": rootComp.bRepBodies.count})
"""


class Cad:
    def __init__(self, store, hub):
        self.store, self.hub = store, hub

    async def _script(self, run, code) -> dict:
        out = await self.hub.child(run, "fusion", "execute_python", {"code": code})
        value = out.get("return_value") if isinstance(out, dict) else None
        if not value:
            raise RuleError(f"Fusion did not return a result: {str(out)[:300]}")
        return json.loads(value)

    def table(self) -> dict:
        """The values in the parameter table, ready to send to Fusion."""
        out = {}
        for p in self.store.items("parameter"):
            d = p["data"]
            if d.get("fusion_name") and d.get("value") is not None and d.get("unit"):
                out[d["fusion_name"]] = f"{d['value']:g} {d['unit']}"
        return out

    def _allowed(self, wanted):
        known = {p["data"].get("fusion_name"): p for p in self.store.items("parameter")}
        for name, value in wanted.items():
            if name not in known:
                raise RuleError(f"{name} is not in the CAD parameter table. Add it with its limits first")
            if not VALUE.fullmatch(value):
                raise RuleError(f"{name} must be a number and a unit, like '800 mm'")
            d, (number, unit) = known[name]["data"], value.split(" ")
            if unit != d.get("unit"):
                raise RuleError(f"{name} must be given in {d.get('unit')}")
            if d.get("minimum") is None or d.get("maximum") is None:
                raise RuleError(f"{known[name]['ref']} needs a minimum and a maximum first")
            if not d["minimum"] <= float(number) <= d["maximum"]:
                raise RuleError(f"{name} must be from {d['minimum']:g} to {d['maximum']:g} {unit}")

    async def update(self, run, args) -> dict:
        wanted = args["parameters"]
        self._allowed(wanted)
        now = await self._script(run, READ)
        if missing := wanted.keys() - now["parameters"].keys():
            raise RuleError(f"The open Fusion design '{now['document']}' has no user parameter named {', '.join(sorted(missing))}")
        self.hub.progress(run, f"Changing {len(wanted)} parameters in {now['document']}")
        changed = await self._script(run, CHANGE % json.dumps(json.dumps(wanted)))
        if changed["error"]:
            raise RuleError(f"The old values were put back. {changed['error']}")
        after = await self._script(run, READ)
        if after["document"] != now["document"]:
            raise RuleError("Another Fusion document was opened during the run. Check both documents")
        measured = await self._script(run, MEASURE)
        folder = self.store.workspace / "reports" / "cad" / f"{dt.datetime.now():%Y%m%d-%H%M%S-%f}"
        folder.mkdir(parents=True)
        step = folder / (re.sub(r"[^A-Za-z0-9_-]+", "_", now["document"]) + ".step")
        await self._script(run, EXPORT % json.dumps(json.dumps(str(step))))
        if not step.is_file() or not step.stat().st_size:
            raise RuleError("The model was changed, but Fusion did not write the STEP file")
        report = {"document": now["document"], "old": changed["old"], "new": {k: after["parameters"][k] for k in wanted}, **measured,
                  "step": step.name, "step_sha256": sha256(step)}
        (folder / "result.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
        actor = f"workflow:run-{run}"
        refs = [self.store.add_evidence(actor, Path(p).relative_to(self.store.workspace), f"{now['document']}: {t}", origin="Fusion")["ref"]
                for p, t in ((step, "STEP export"), (folder / "result.json", "parameters, mass and centre of gravity"))]
        item = self._weight_item(actor, now["document"], measured, refs[1])
        self.store.save_setting("cad.last", {"run": run, **report, "weight_item": item})
        return report | {"evidence": refs, "weight_item": item,
                         "next": "Fusion's mass is only right if every body has the correct material. The Fusion document is not saved yet: review it, then save it."}

    def _weight_item(self, actor, document, measured, evidence) -> str:
        key = f"fusion:{document}"
        x, y, z = measured["cg_mm"]
        data = {"mass_kg": measured["mass_kg"], "x_mm": x, "y_mm": y, "z_mm": z, "source_key": key}
        old = next((i for i in self.store.items("mass") if i["data"].get("source_key") == key and i["status"] != "weighed"), None)
        if old:
            self.store.update(actor, old["ref"], data=data)
            self.store.link(actor, old["ref"], evidence)
            return old["ref"]
        ref = self.store.create(actor, "mass", f"Fusion model {document}", "Set the configurations to include it in the weight and balance.",
                                data | {"tolerance_pct": 10}, [evidence])["ref"]
        self.store.set_status(actor, ref, "calculated")
        return ref

    async def parts(self, run, args) -> dict:
        from .bom import upsert
        found = await self._script(run, PARTS)
        rows = [{"source_key": f"fusion:{found['document']}:{p['id']}", "title": p["name"], "quantity": p["quantity"], "unit_mass_g": round(p["mass_g"], 3),
                 "mpn": p["part_number"] if p["part_number"] != p["name"] else "", "package": p["material"], "assembly": found["document"]} for p in found["parts"]]
        out = upsert(self.store, f"workflow:run-{run}", f"fusion:{found['document']}", rows)
        return out | ({"warning": f"{found['loose_bodies']} bodies are not in a component, so they are not in the list"} if found["loose_bodies"] else {})

    def register(self, wf):
        wf.add("update_cad", "critical", "Set named user parameters in the open Fusion design, then update mass, centre of gravity and the STEP file. Puts the old values back if a feature fails.",
               {"parameters": {"type": "object", "minProperties": 1, "additionalProperties": {"type": "string"}}}, self.update, ["parameters"])
        wf.add("import_fusion_parts", "write", "Read parts, quantities and masses from the open Fusion design into the bill of materials.", {}, self.parts)
