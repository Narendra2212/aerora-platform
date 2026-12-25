"""KiCad boards: find them, check them with kicad-cli, and gate fabrication output."""
from __future__ import annotations

import datetime as dt
import json
import re
import shutil
import subprocess
import zipfile
from collections import Counter
from pathlib import Path

from .store import RuleError, Store, sha256

WINDOWS_CLI = r"C:\Program Files\KiCad\{}\bin\kicad-cli.exe"


def find_cli() -> str | None:
    return shutil.which("kicad-cli") or next(
        (p for v in ("10.0", "9.0") if Path(p := WINDOWS_CLI.format(v)).exists()), None)


def summarize(path: Path) -> dict:
    """Counts read straight from the file, so they work without KiCad installed."""
    text = path.read_text(encoding="utf-8")
    count = lambda name: len(re.findall(rf"^\s{{1,2}}\({name}[\s)]", text, re.M))  # noqa: E731
    copper = set(re.findall(r'\(\d+ "([^"]+\.Cu)"', text[: text.find("(footprint")]))
    return {"footprints": count("footprint"), "tracks": count("segment"), "vias": count("via"),
            "zones": count("zone"), "copper_layers": len(copper)}


class Boards:
    def __init__(self, store: Store):
        self.store, self.root = store, store.workspace
        self._cache = {}

    def _board(self, rel) -> Path:
        path = self.store.inside(rel)
        if path.suffix != ".kicad_pcb" or not path.is_file():
            raise RuleError(f"Not a KiCad board: {rel}")
        return path

    def _reports(self, path: Path) -> Path:
        return self.root / "reports" / "pcb" / path.stem

    def latest(self, path: Path) -> dict | None:
        found = sorted(self._reports(path).glob("*/summary.json"))
        return json.loads(found[-1].read_text(encoding="utf-8")) if found else None

    def list(self) -> list[dict]:
        out = []
        for p in sorted((self.root / "hardware").rglob("*.kicad_sch")):
            board = p.with_suffix(".kicad_pcb")
            out.append({"name": p.stem, "path": p.relative_to(self.root).as_posix(), "has_board": board.exists()})
        for item in (i for i in out if i["has_board"]):
            board = (self.root / item["path"]).with_suffix(".kicad_pcb")
            item["path"], digest, check = board.relative_to(self.root).as_posix(), self._sha(board), self.latest(board)
            item |= {"summary": self._cache.setdefault(("summary", digest), None) or summarize(board), "check": check,
                     "check_is_current": bool(check and check["board_sha256"] == digest)}
            self._cache["summary", digest] = item["summary"]
        return out

    def _sha(self, path):
        st = path.stat()
        key = (path, st.st_mtime_ns, st.st_size)
        if key not in self._cache:
            self._cache[key] = sha256(path)
        return self._cache[key]

    @staticmethod
    def _cli(*args):
        cli = find_cli()
        if not cli:
            raise RuleError("KiCad 9 or later is not installed on this computer (kicad-cli was not found)")
        try:
            done = subprocess.run([cli, *map(str, args)], capture_output=True, text=True, timeout=1800,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            raise RuleError("KiCad did not finish within 30 minutes") from None
        if done.returncode:
            raise RuleError(f"KiCad reported an error: {(done.stderr or done.stdout).strip()[-500:]}")

    def check(self, actor, rel) -> dict:
        """Run DRC (with schematic parity) and ERC, and record the reports as evidence."""
        board = self._board(rel)
        digest, sch = sha256(board), board.with_suffix(".kicad_sch")
        sch_digest = sha256(sch) if sch.exists() else None
        out = self._reports(board) / dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        out.mkdir(parents=True)
        drc_args = ["pcb", "drc", "--format", "json", "--severity-all", "-o", out / "drc.json"]
        self._cli(*drc_args, *(["--schematic-parity"] if sch_digest else []), board)
        drc = json.loads((out / "drc.json").read_text(encoding="utf-8"))
        if "violations" not in drc or "unconnected_items" not in drc:
            raise RuleError("KiCad's report is not in the expected format, so nothing was recorded")
        erc_items = None
        if sch_digest:
            self._cli("sch", "erc", "--format", "json", "--severity-all", "-o", out / "erc.json", sch)
            erc = json.loads((out / "erc.json").read_text(encoding="utf-8"))
            if "sheets" not in erc:
                raise RuleError("KiCad's ERC report is not in the expected format, so nothing was recorded")
            erc_items = [v for s in erc["sheets"] for v in s.get("violations", [])]
        if sha256(board) != digest or (sch_digest and sha256(sch) != sch_digest):
            raise RuleError("The design changed during the check. Save it and check again")
        active = [v for v in drc["violations"] if not v.get("excluded")]
        errors = lambda vs: sum(v.get("severity") == "error" for v in vs)  # noqa: E731
        result = {
            "board": rel, "board_sha256": digest, "schematic_sha256": sch_digest, "checked_at": out.name,
            "errors": errors(active), "warnings": len(active) - errors(active),
            "excluded": len(drc["violations"]) - len(active), "unconnected": len(drc["unconnected_items"]),
            "parity": len(drc.get("schematic_parity", [])) if sch_digest else None,
            "erc_errors": errors(erc_items) if erc_items is not None else None,
            "by_type": dict(Counter(v["type"] for v in active).most_common()),
        }
        result["blockers"] = self._blockers(result)
        (out / "summary.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
        ev = self.store.add_evidence(actor, (out / "summary.json").relative_to(self.root),
                                     f"{board.stem} design check {out.name}", origin="kicad-cli")
        return result | {"evidence": ev["ref"]}

    @staticmethod
    def _blockers(r) -> list[str]:
        out = [f"{r[k]} {name}" for k, name in (("errors", "design rule errors"), ("unconnected", "unconnected items"),
               ("parity", "differences from the schematic"), ("erc_errors", "schematic errors"),
               ("excluded", "excluded violations to review")) if r[k]]
        return out + (["no matching schematic to compare"] if r["schematic_sha256"] is None else [])

    def fabricate(self, actor, rel) -> dict:
        """Export Gerbers, drill, placement and BOM, only from a design whose latest check is clean."""
        if not actor.startswith("human:"):
            raise RuleError("Only a person can release a board for fabrication")
        board = self._board(rel)
        sch, last = board.with_suffix(".kicad_sch"), self.latest(board)
        if not last or last["board_sha256"] != sha256(board) or last["schematic_sha256"] != (sha256(sch) if sch.exists() else None):
            raise RuleError("Check this design first: the last check is missing or out of date")
        if blockers := self._blockers(last):
            raise RuleError("Not ready for fabrication: " + ", ".join(blockers))
        out = self._reports(board) / last["checked_at"] / "fabrication"
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir()
        self._cli("pcb", "export", "gerbers", "-o", f"{out}/", board)
        self._cli("pcb", "export", "drill", "-o", f"{out}/", board)
        self._cli("pcb", "export", "pos", "--format", "csv", "--units", "mm", "-o", out / "placement.csv", board)
        self._cli("sch", "export", "bom", "-o", out / "bom.csv", sch)
        if sha256(board) != last["board_sha256"]:
            raise RuleError("The board changed during the export. Check it again")
        files = sorted(p for p in out.iterdir() if p.is_file())
        if not any(p.suffix.lower().startswith(".g") for p in files) or not any(p.suffix == ".drl" for p in files):
            raise RuleError("KiCad did not produce the Gerber and drill files")
        target = out.parent / f"{board.stem}-fabrication.zip"
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
            for p in files:
                z.write(p, p.name)
            z.writestr("SHA256SUMS.txt", "".join(f"{sha256(p)}  {p.name}\n" for p in files))
        ev = self.store.add_evidence(actor, target.relative_to(self.root), f"{board.stem} fabrication package", origin="kicad-cli")
        return {"path": target.relative_to(self.root).as_posix(), "evidence": ev["ref"]}
