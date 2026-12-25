import json
import zipfile
from pathlib import Path

import pytest

from aerora import boards as boards_mod, dgca
from aerora.boards import Boards
from aerora.seed import seed_if_empty
from aerora.store import RuleError

ME = "human:me"


def test_dgca_pack_marks_what_is_missing(store, ws):
    seed_if_empty(store)
    assert {g["state"] for g in dgca.readiness(store)} == {"missing"}
    doc = store.items("document")[0]["ref"]
    store.set_status(ME, doc, "draft")
    with pytest.raises(RuleError, match="evidence"):
        store.set_status(ME, doc, "approved")
    store.add_evidence(ME, "log.csv", links=[doc])
    store.set_status(ME, doc, "approved")
    store.create(ME, "requirement", "=HYPERLINK(1)")
    pack = dgca.build_pack(store, ME)
    with zipfile.ZipFile(ws / pack["path"]) as z:
        assert pack["groups_ready"] == 1 and "evidence/EVD-001_log.csv" in z.namelist()
        assert "DRAFT" in z.read("00_INDEX.md").decode() and "| B |" in z.read("00_INDEX.md").decode()
        assert "'=HYPERLINK" in z.read("compliance_matrix.csv").decode()
    (ws / "log.csv").write_text("edited")
    assert dgca.readiness(store)[0]["state"] == "problem"


@pytest.fixture
def board(store, ws, monkeypatch):
    (ws / "hardware" / "b.kicad_pcb").write_text('(kicad_pcb\n\t(layers\n\t\t(0 "F.Cu" signal)\n\t\t(2 "B.Cu" signal)\n\t)\n\t(footprint "x"\n\t)\n\t(via\n\t)\n)')
    (ws / "hardware" / "b.kicad_sch").write_text("(kicad_sch)")
    state = {"violations": [{"type": "clearance", "severity": "error"}]}

    def cli(*args):
        args = list(map(str, args))
        out = Path(args[args.index("-o") + 1])
        if args[1] == "drc":
            out.write_text(json.dumps({"violations": state["violations"], "unconnected_items": [], "schematic_parity": []}))
        elif args[1] == "erc":
            out.write_text(json.dumps({"sheets": [{"violations": []}]}))
        elif args[2] in ("gerbers", "drill"):
            (out / ("b-F_Cu.gtl" if args[2] == "gerbers" else "b.drl")).write_text("data")
        else:
            out.write_text("data")
    monkeypatch.setattr(Boards, "_cli", staticmethod(cli))
    return Boards(store), state


def test_fabrication_only_from_a_clean_current_check(board, ws):
    b, state = board
    path = "hardware/b.kicad_pcb"
    assert b.list()[0]["summary"] == {"footprints": 1, "tracks": 0, "vias": 1, "zones": 0, "copper_layers": 2}
    with pytest.raises(RuleError, match="Check this design first"):
        b.fabricate(ME, path)
    assert b.check(ME, path)["blockers"] == ["1 design rule errors"]
    with pytest.raises(RuleError, match="Not ready"):
        b.fabricate(ME, path)
    state["violations"] = []
    assert b.check(ME, path)["blockers"] == []
    with pytest.raises(RuleError, match="Only a person"):
        b.fabricate("agent:claude", path)
    out = b.fabricate(ME, path)
    assert "SHA256SUMS.txt" in zipfile.ZipFile(ws / out["path"]).namelist()
    with (ws / path).open("a") as f:
        f.write(" ")
    with pytest.raises(RuleError, match="out of date"):
        b.fabricate(ME, path)


def test_missing_kicad_is_explained(store, ws, monkeypatch):
    (ws / "hardware" / "b.kicad_pcb").write_text("(kicad_pcb)")
    monkeypatch.setattr(boards_mod, "find_cli", lambda: None)
    with pytest.raises(RuleError, match="not installed"):
        Boards(store).check(ME, "hardware/b.kicad_pcb")
