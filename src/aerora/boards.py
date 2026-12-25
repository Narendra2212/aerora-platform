"""KiCad designs: find them, check them with kicad-cli, compare checks and gate fabrication output."""
from __future__ import annotations

import datetime as dt
import json
import re
import shutil
import subprocess
import zipfile
from collections import Counter
from pathlib import Path

from .store import RuleError, Store, is_human, sha256

WINDOWS_CLI = r"C:\Program Files\KiCad\{}\bin\kicad-cli.exe"
COUNTS = {"errors": "design rule errors", "unconnected": "unconnected items", "parity": "differences from the schematic",
          "erc_errors": "schematic errors", "excluded": "excluded violations to review"}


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


def compare(old: dict, new: dict) -> dict:
    """What got better and what got worse, by total and by violation type."""
    better, worse = [], []
    pairs = [(name, old.get(k) or 0, new.get(k) or 0) for k, name in COUNTS.items()]
    for group, label in (("error_types", "design rule"), ("erc_types", "schematic")):
        a, b = old.get(group, {}), new.get(group, {})
        pairs += [(f"{t.replace('_', ' ')} ({label})", a.get(t, 0), b.get(t, 0)) for t in sorted(a.keys() | b.keys())]
    for name, a, b in pairs:
        if a != b:
            (better if b < a else worse).append(f"{name}: {a} to {b}")
    return {"better": better, "worse": worse}


class Boards:
    def __init__(self, store: Store):
        self.store, self.root = store, store.workspace
        self._cache = {}

    def design(self, rel) -> tuple[Path | None, Path | None]:
        """The board and schematic of a design, given either file. One of them may not exist."""
        path = self.store.inside(rel)
        if path.suffix not in (".kicad_pcb", ".kicad_sch") or not path.is_file():
            raise RuleError(f"Not a KiCad design: {rel}")
        pcb, sch = path.with_suffix(".kicad_pcb"), path.with_suffix(".kicad_sch")
        return (pcb if pcb.is_file() else None), (sch if sch.is_file() else None)

    def reports(self, path: Path) -> Path:
        return self.root / "reports" / "pcb" / path.stem

    def latest(self, path: Path) -> dict | None:
        found = sorted(self.reports(path).glob("*/summary.json"))
        return json.loads(found[-1].read_text(encoding="utf-8")) if found else None

    @staticmethod
    def sheets(sch: Path | None) -> list[Path]:
        """The schematic and the sheets it uses."""
        done, todo = [], [sch] if sch else []
        while todo:
            p = todo.pop()
            if p in done or not p.is_file():
                continue
            done.append(p)
            todo += [(p.parent / f).resolve() for f in re.findall(r'\(property "Sheetfile" "([^"]+)"', p.read_text(encoding="utf-8"))]
        return sorted(done)

    def fingerprint(self, pcb, sch) -> dict:
        """Checksums of every file that decides the result, the rules included."""
        base = pcb or sch
        files = [p for p in (pcb, *self.sheets(sch), base.with_suffix(".kicad_pro"), base.with_suffix(".kicad_dru")) if p and p.is_file()]
        return {p.name: self._sha(p) for p in files}

    def _sha(self, path):
        st = path.stat()
        key = (path, st.st_mtime_ns, st.st_size)
        if key not in self._cache:
            self._cache[key] = sha256(path)
        return self._cache[key]

    def list(self) -> list[dict]:
        out, sheets = [], set()
        every = sorted((self.root / "hardware").rglob("*.kicad_sch"))
        for p in every:
            sheets |= set(self.sheets(p)) - {p}
        stems = {p.with_suffix("") for p in every if p.resolve() not in sheets} | {p.with_suffix("") for p in (self.root / "hardware").rglob("*.kicad_pcb")}
        for stem in sorted(stems):
            pcb, sch = (p if p.is_file() else None for p in (Path(f"{stem}.kicad_pcb"), Path(f"{stem}.kicad_sch")))
            check = self.latest(pcb or sch)
            item = {"name": stem.name, "path": (pcb or sch).relative_to(self.root).as_posix(), "has_board": bool(pcb),
                    "check": check, "check_is_current": bool(check and check["files"] == self.fingerprint(pcb, sch))}
            if pcb:
                key = ("summary", self._sha(pcb))
                item["summary"] = self._cache[key] = self._cache.get(key) or summarize(pcb)
            out.append(item)
        return out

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

    def measure(self, pcb: Path | None, sch: Path | None, out: Path) -> dict:
        """Run DRC (with schematic parity) and ERC on these files and count what they find."""
        before = self.fingerprint(pcb, sch)
        out.mkdir(parents=True)
        result = {"files": before, "checked_at": out.name, "errors": None, "warnings": None, "excluded": 0, "unconnected": None,
                  "parity": None, "erc_errors": None, "error_types": {}, "erc_types": {}}
        errors = lambda vs: Counter(v["type"] for v in vs if v.get("severity") == "error" and not v.get("excluded"))  # noqa: E731
        if pcb:
            self._cli("pcb", "drc", "--format", "json", "--severity-all", "-o", out / "drc.json", *(["--schematic-parity"] if sch else []), pcb)
            drc = json.loads((out / "drc.json").read_text(encoding="utf-8"))
            if "violations" not in drc or "unconnected_items" not in drc:
                raise RuleError("KiCad's report is not in the expected format, so nothing was recorded")
            types = errors(drc["violations"])
            result |= {"errors": sum(types.values()), "error_types": dict(types.most_common()),
                       "warnings": sum(v.get("severity") == "warning" and not v.get("excluded") for v in drc["violations"]),
                       "excluded": sum(bool(v.get("excluded")) for v in drc["violations"]),
                       "unconnected": len(drc["unconnected_items"]), "parity": len(drc.get("schematic_parity", [])) if sch else None}
        if sch:
            self._cli("sch", "erc", "--format", "json", "--severity-all", "-o", out / "erc.json", sch)
            erc = json.loads((out / "erc.json").read_text(encoding="utf-8"))
            if "sheets" not in erc:
                raise RuleError("KiCad's ERC report is not in the expected format, so nothing was recorded")
            found = [v for s in erc["sheets"] for v in s.get("violations", [])]
            types = errors(found)
            result |= {"erc_errors": sum(types.values()), "erc_types": dict(types.most_common()),
                       "excluded": result["excluded"] + sum(bool(v.get("excluded")) for v in found)}
        if self.fingerprint(pcb, sch) != before:
            raise RuleError("The design changed during the check. Save it and check again")
        result["blockers"] = self.blockers(result, pcb, sch)
        return result

    @staticmethod
    def blockers(r, pcb, sch) -> list[str]:
        out = [f"{r[k]} {name}" for k, name in COUNTS.items() if r[k]]
        return out + ([] if sch else ["no matching schematic to compare"]) + ([] if pcb else ["no board file yet"])

    def check(self, actor, rel) -> dict:
        """Check a design, compare it with the last check and record the result as evidence."""
        pcb, sch = self.design(rel)
        base = pcb or sch
        last = self.latest(base)
        out = self.reports(base) / dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        result = {"board": rel} | self.measure(pcb, sch, out)
        result["change"] = compare(last, result) if last else None
        (out / "summary.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
        ev = self.store.add_evidence(actor, (out / "summary.json").relative_to(self.root),
                                     f"{base.stem} design check {out.name}", origin="kicad-cli")
        return result | {"evidence": ev["ref"]}

    def fabricate(self, actor, rel) -> dict:
        """Export Gerbers, drill, placement and BOM, only from a design whose latest check is clean."""
        if not is_human(actor):
            raise RuleError("Only a person who can approve may release a board for fabrication")
        pcb, sch = self.design(rel)
        last = self.latest(pcb or sch)
        if not last or last["files"] != self.fingerprint(pcb, sch):
            raise RuleError("Check this design first: the last check is missing or out of date")
        if blockers := self.blockers(last, pcb, sch):
            raise RuleError("Not ready for fabrication: " + ", ".join(blockers))
        out = self.reports(pcb) / last["checked_at"] / "fabrication"
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir()
        self._cli("pcb", "export", "gerbers", "-o", f"{out}/", pcb)
        self._cli("pcb", "export", "drill", "-o", f"{out}/", pcb)
        self._cli("pcb", "export", "pos", "--format", "csv", "--units", "mm", "-o", out / "placement.csv", pcb)
        self._cli("sch", "export", "bom", "-o", out / "bom.csv", sch)
        if self.fingerprint(pcb, sch) != last["files"]:
            raise RuleError("The design changed during the export. Check it again")
        files = sorted(p for p in out.iterdir() if p.is_file())
        if not any(p.suffix.lower().startswith(".g") for p in files) or not any(p.suffix == ".drl" for p in files):
            raise RuleError("KiCad did not produce the Gerber and drill files")
        target = out.parent / f"{pcb.stem}-fabrication.zip"
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
            for p in files:
                z.write(p, p.name)
            z.writestr("SHA256SUMS.txt", "".join(f"{sha256(p)}  {p.name}\n" for p in files))
        ev = self.store.add_evidence(actor, target.relative_to(self.root), f"{pcb.stem} fabrication package", origin="kicad-cli")
        return {"path": target.relative_to(self.root).as_posix(), "evidence": ev["ref"]}
