"""Repair loop for KiCad designs.

A repair works on a copy, never on the real design. The copy is checked, and only
a copy that is better in at least one way and worse in none can be offered for
approval. After approval the real files are replaced and checked again; if that
check is worse, the originals come back.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import re
import shutil
from pathlib import Path

from . import issues
from .boards import Boards, compare
from .store import RuleError, sha256

RULES = (".kicad_pro", ".kicad_dru")


def references(pcb: Path) -> set[str]:
    return set(re.findall(r'\(property "Reference" "([^"]+)"', pcb.read_text(encoding="utf-8")))


class Repairs:
    def __init__(self, store, boards: Boards):
        self.store, self.boards = store, boards
        self.folder = store.workspace / "reports" / "repair"

    def _state(self, repair_id) -> dict:
        path = self.folder / repair_id / "state.json"
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", repair_id) or not path.is_file():
            raise RuleError(f"Unknown repair '{repair_id}'")
        return json.loads(path.read_text(encoding="utf-8"))

    def _save(self, state):
        path = self.folder / state["id"] / "state.json"
        path.write_text(json.dumps(state, indent=1), encoding="utf-8")
        return state

    def list(self) -> list[dict]:
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(self.folder.glob("*/state.json"), reverse=True)][:50]

    def _files(self, pcb, sch) -> list[Path]:
        base = pcb or sch
        files = [p for p in (pcb, *self.boards.sheets(sch), *(base.with_suffix(s) for s in RULES),
                             base.parent / "sym-lib-table", base.parent / "fp-lib-table") if p and p.is_file()]
        if any(p.parent != base.parent for p in files):
            raise RuleError("This schematic uses sheets from another folder, which a repair does not support")
        return files

    def start(self, run_id, args) -> dict:
        rel = args["design"]
        pcb, sch = self.boards.design(rel)
        last = self.boards.latest(pcb or sch)
        if not last or last["files"] != self.boards.fingerprint(pcb, sch):
            last = issues.check_design(self.store, self.boards, "system:repair", rel)
        if not self.boards.blockers(last, pcb, sch):
            raise RuleError("The latest check is clean, so there is nothing to repair")
        stem = (pcb or sch).stem
        rid = f"{stem}-{dt.datetime.now():%Y%m%d-%H%M%S-%f}"
        work = self.folder / rid / "work"
        work.mkdir(parents=True)
        files = self._files(pcb, sch)
        for p in files:
            shutil.copy2(p, work / p.name)
        self._save({"id": rid, "design": rel, "status": "working", "original": {p.name: sha256(p) for p in files}, "before": last})
        return {"repair_id": rid, "edit_these_copies": [(work / p.name).relative_to(self.store.workspace).as_posix() for p in files if p.suffix not in RULES],
                "problems": last["blockers"], "error_types": last["error_types"], "erc_types": last["erc_types"],
                "next": "Edit only the copies, with KiCad or as text. Do not change design rules or exclude violations. Then call test_repair."}

    def _copy(self, state) -> tuple[Path | None, Path | None, Path]:
        work = self.folder / state["id"] / "work"
        stem = Path(state["design"]).stem
        pcb, sch = work / f"{stem}.kicad_pcb", work / f"{stem}.kicad_sch"
        return (pcb if pcb.is_file() else None), (sch if sch.is_file() else None), work

    def test(self, run_id, args) -> dict:
        state = self._state(args["repair_id"])
        if state["status"] not in ("working", "ready", "not better"):
            raise RuleError(f"This repair is {state['status']}")
        pcb, sch, work = self._copy(state)
        present = {n: sha256(work / n) for n in state["original"] if (work / n).is_file()}
        if missing := state["original"].keys() - present.keys():
            raise RuleError(f"The copy is missing {', '.join(sorted(missing))}")
        if touched := [n for n in present if n.endswith(RULES) and present[n] != state["original"][n]]:
            raise RuleError(f"A repair may not change design rules or exclusions: {', '.join(touched)}. Restore the file from the original")
        extra = {p.name for p in work.iterdir() if p.suffix in (".kicad_dru", ".kicad_sch") and p.name not in state["original"]}
        if extra:
            raise RuleError(f"A repair may not add files: {', '.join(sorted(extra))}")
        changed = sorted(n for n in present if present[n] != state["original"][n])
        if not changed:
            raise RuleError("The copy is the same as the original")
        after = self.boards.measure(pcb, sch, self.folder / state["id"] / f"check-{dt.datetime.now():%H%M%S-%f}")
        diff = compare(state["before"], after)
        if pcb:
            old, new = references(self.boards.design(state["design"])[0]), references(pcb)
            if old != new:
                diff["worse"].append(f"parts on the board changed: removed {sorted(old - new) or 'none'}, added {sorted(new - old) or 'none'}")
        good = bool(diff["better"]) and not diff["worse"]
        self._save(state | {"status": "ready" if good else "not better", "tested": present, "after": after, "diff": diff, "changed": changed})
        return {"repair_id": state["id"], "ready_to_apply": good, **diff, "changed_files": changed, "still_open": after["blockers"],
                "next": f"Call apply_repair with checksum {self._checksum(present)}. A person must approve it." if good else
                        "The original is untouched. Keep editing the copies and test again."}

    @staticmethod
    def _checksum(files) -> str:
        import hashlib
        return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()[:16]

    async def apply(self, run_id, args) -> dict:
        return await asyncio.shield(asyncio.to_thread(self._apply, args))  # never stop half way through replacing files

    def _apply(self, args) -> dict:
        state = self._state(args["repair_id"])
        if state["status"] != "ready":
            raise RuleError(f"This repair is {state['status']}, so it cannot be applied")
        _, _, work = self._copy(state)
        if self._checksum(state["tested"]) != args["checksum"] or {n: sha256(work / n) for n in state["original"]} != state["tested"]:
            raise RuleError("The copy changed after it was tested. Test it again")
        pcb, sch = self.boards.design(state["design"])
        home = (pcb or sch).parent
        if {n: sha256(home / n) for n in state["original"] if (home / n).is_file()} != state["original"]:
            raise RuleError("The real design changed after this repair was started. Start a new repair")
        if locks := [p.name for p in home.glob("~*.lck")]:
            raise RuleError(f"Close the design in KiCad first ({', '.join(locks)})")
        backup = self.folder / state["id"] / "original"
        backup.mkdir(exist_ok=True)
        for name in state["changed"]:
            shutil.copy2(home / name, backup / name)
        self._save(state | {"status": "applying"})
        try:
            for name in state["changed"]:
                self._replace(work / name, home / name)
            result = self.boards.check("system:repair", state["design"])
            diff = compare(state["before"], result)
            reason = "; ".join(diff["worse"]) or ("" if diff["better"] else "the check did not improve")
        except Exception as e:
            result, reason = None, f"the check could not be completed ({e})"
        if reason:
            self._restore(state, home, backup)
            raise RuleError(f"The repair was undone and the original is back: {reason}")
        summary = issues.from_check(self.store, "system:repair", (pcb or sch).stem, issues.area_of(state["design"]), result)
        self._save(state | {"status": "applied", "after": result, "diff": diff})
        with self.store.tx():
            self.store.log("system:repair", "repair-applied", state["design"], {"repair": state["id"], **diff})
        return {"applied": state["changed"], **diff, "issues": summary, "still_open": result["blockers"],
                "backup": backup.relative_to(self.store.workspace).as_posix()}

    def _restore(self, state, home, backup):
        for name in state["changed"]:
            self._replace(backup / name, home / name)
        self._save(state | {"status": "undone"})
        with self.store.tx():
            self.store.log("system:repair", "repair-undone", state["design"], {"repair": state["id"]})

    def recover(self):
        """Put the originals back if the app closed while a repair was being applied."""
        for state in self.list():
            if state["status"] == "applying":
                pcb, sch = self.boards.design(state["design"])
                self._restore(state, (pcb or sch).parent, self.folder / state["id"] / "original")

    @staticmethod
    def _replace(source: Path, target: Path):
        temp = target.with_name(target.name + ".aerora-new")
        shutil.copyfile(source, temp)
        os.replace(temp, target)

    def register(self, wf):
        rid = {"repair_id": {"type": "string"}}
        wf.add("start_repair", "read", "Copy a KiCad design (.kicad_pcb, or .kicad_sch if there is no board yet) to a work folder, where you can edit the copy to fix its errors.",
               {"design": {"type": "string"}}, lambda r, a: asyncio.to_thread(self.start, r, a), ["design"])
        wf.add("test_repair", "read", "Check the edited copy with KiCad and compare it with the original. Repeat until it is better and nothing is worse.",
               rid, lambda r, a: asyncio.to_thread(self.test, r, a), ["repair_id"])
        wf.add("apply_repair", "write", "Replace the real design with the tested copy, check it again, and undo it if the result is worse.",
               rid | {"checksum": {"type": "string"}}, self.apply, ["repair_id", "checksum"])
