"""Bill of materials, weight, flight logs, documents, build records and reports."""
import csv
import datetime as dt
import io
import json

import docx
import pytest

import dataflash
from aerora import bom, dgca_docs, flightlog, reports, weight
from aerora.seed import seed_if_empty
from aerora.store import RuleError

ME = "human:me"


def symbol(ref, value, mpn="", extra=""):
    return f'(symbol (lib_id "x:y") (in_bom yes) (dnp no) {extra} (property "Reference" "{ref}") (property "Value" "{value}") (property "Footprint" "R:R_0402") (property "MFR PT" "{mpn}") (instances (project "p" (path "/a" (reference "{ref}")))))'


def test_kicad_bom_updates_and_protects_approved_parts(store, ws):
    sch = ws / "hardware" / "b.kicad_sch"
    sch.write_text("(kicad_sch (lib_symbols (symbol \"x:y\" (property \"Reference\" \"R\"))) " + symbol("R10", "10k", "RC0402") + symbol("R2", "10k \\\"1%\\\"", "RC0402") + symbol("U1", "MCU") + symbol("#PWR1", "GND")
                   + symbol("R9", "NC").replace("(dnp no)", "(dnp yes)") + ")", encoding="utf-8")
    out = bom.import_kicad(store, ME, "hardware/b.kicad_sch")
    assert out["lines"] == out["added"] == 2 and out["without_part_number"] == 1
    r, u = store.items("part")
    assert r["data"]["quantity"] == 2 and r["data"]["references"] == "R2 R10"
    assert bom.import_kicad(store, ME, "hardware/b.kicad_sch")["unchanged"] == 2
    store.set_status(ME, r["ref"], "approved")
    sch.write_text("(kicad_sch " + symbol("R10", "10k", "RC0402") + ")", encoding="utf-8")
    out = bom.import_kicad(store, ME, "hardware/b.kicad_sch")
    assert out["approved_but_different"] == [r["ref"]] and out["no_longer_used"] == [u["ref"]]
    assert store.get(r["ref"])["data"]["quantity"] == 2 and store.get(u["ref"])["status"] == "obsolete"


def test_prices_and_totals_show_gaps(store, ws):
    a = store.create(ME, "part", "R", data={"mpn": "RC0402", "quantity": 10, "assembly": "ESC"})["ref"]
    store.create(ME, "part", "U", data={"mpn": "STM32", "quantity": 1, "assembly": "ESC"})
    (ws / "p.csv").write_text("MPN,Unit cost INR,Stock\nrc0402,\"1,000.5\",4\nother,1,1\n")
    assert bom.import_prices(store, ME, "p.csv") == {"updated": 1, "approved_skipped": [], "not_in_bom": 1}
    t = bom.totals(store)["ESC"]
    assert t["cost_inr"] == 10005 and t["no_cost"] == 1 and t["short"] == [a]


def test_weight_margin_never_looks_better_than_it_is(store):
    add = lambda **d: store.create(ME, "mass", "x", data=d)["ref"]  # noqa: E731
    add(configurations="Empty, Battery with full tank", mass_kg=17, tolerance_pct=0, x_mm=0, y_mm=0, z_mm=0)
    add(configurations="Battery with full tank", mass_kg=7.5, x_mm=100, y_mm=0, z_mm=-50)
    empty, full, *rest = weight.compute(store)["configurations"]
    assert empty["verdict"] == "within limit" and full["verdict"] == "at risk" and full["worst_case_kg"] == 25.25
    assert full["cg_mm"] == [30.6, 0, -15.3] and rest[0]["verdict"] == "no data"
    gap = add(configurations="all")
    assert weight.compute(store)["configurations"][0]["verdict"] == "incomplete"
    store.update(ME, gap, data={"mass_kg": 1})
    assert weight.compute(store)["configurations"][1]["verdict"] == "over limit"


def log_csv(ws, name, change=lambda r: r, seconds=60):
    rows = [change({"time_s": t / 5, "voltage": 44, "battery": 80, "gps_fix": 3, "satellites": 14, "altitude": 10, "roll": 0, "roll_target_deg": 0}) for t in range(seconds * 5)]
    rows = [r for r in rows if r]
    with (ws / name).open("w", newline="") as f:
        w = csv.DictWriter(f, rows[0])
        w.writeheader()
        w.writerows(rows)
    return name


def test_clean_flight_log_has_no_problem(store, ws):
    out = flightlog.import_log(store, ME, log_csv(ws, "ok.csv"))
    assert not out["problems"] and "High vibration" in out["not_in_log"] and not out["issues"]
    with pytest.raises(RuleError, match="already imported"):
        flightlog.import_log(store, ME, "ok.csv")


@pytest.mark.parametrize("change,problem", [
    (lambda r: r | {"battery": 15} if r["time_s"] > 50 else r, "Battery too low"),
    (lambda r: r | {"voltage": 39} if r["time_s"] > 30 else r, "Battery voltage drop"),
    (lambda r: r | {"gps_fix": 1} if 20 < r["time_s"] < 25 else r, "GPS loss"),
    (lambda r: r | {"altitude": 30} if r["time_s"] > 30 else r, "Altitude jump"),
    (lambda r: r | {"roll": 25} if 10 < r["time_s"] < 13 else r, "Roll does not follow its target"),
    (lambda r: None if 20 < r["time_s"] < 26 else r, "Data gap")])
def test_flight_problems_become_linked_issues(store, ws, change, problem):
    test = store.create(ME, "test", "Hover", data={"type": "flight"})["ref"]
    out = flightlog.import_log(store, ME, log_csv(ws, "bad.csv", change), [test])
    assert list(out["problems"]) == [problem]
    issue = store.get(out["issues"][0])
    assert {x["kind"] for x in issue["links"]} == {"evidence", "flight", "test"}


def test_short_events_and_a_late_first_fix_are_not_problems(store, ws):
    out = flightlog.import_log(store, ME, log_csv(ws, "a.csv", lambda r: r | {"gps_fix": 0} if r["time_s"] < 8 else r | {"roll": 40} if r["time_s"] == 20 else r))
    assert not out["problems"]


def test_telemetry_log(store, ws):
    import struct

    from pymavlink.dialects.v20 import ardupilotmega as m
    mav, gcs, data = m.MAVLink(None, srcSystem=1), m.MAVLink(None, srcSystem=255), io.BytesIO()

    def put(t, link, msg):
        data.write(struct.pack(">Q", int((1_790_000_000 + t) * 1e6)) + msg.pack(link))
    for t in range(60):
        put(t, gcs, gcs.heartbeat_encode(m.MAV_TYPE_GCS, 0, 0, 0, 0))
        if not 30 < t < 40:  # the aircraft is silent, the ground station is not
            put(t, mav, mav.heartbeat_encode(m.MAV_TYPE_HEXAROTOR, 3, 0, 0, 0))
            put(t, mav, mav.sys_status_encode(0, 0, 0, 0, 44000, 100, 10 if t > 55 else 80, 0, 0, 0, 0, 0, 0))
    (ws / "f.tlog").write_bytes(data.getvalue())
    out = flightlog.import_log(store, ME, "f.tlog")
    assert set(out["problems"]) == {"Battery too low", "Data gap"} and out["problems"]["Data gap"]["detail"] == "no data for 10.0 s"


def ardupilot(motor=1500, **change):
    rows = [("PARM", 0, f"SERVO{n}_FUNCTION", 32 + n) for n in range(1, 7)] + [("PARM", 0, "MOT_PWM_MIN", 1000), ("PARM", 0, "MOT_PWM_MAX", 2000), ("ARM", 5, 1), ("ARM", 50, 0)]
    for t in range(1, 60):
        carried = 45 if t < 5 or t > 50 else 1  # someone carries the disarmed aircraft
        rows += [("ATT", t, 0, carried if t != 20 and t != 21 and t != 22 else change.get("roll", 1), 0, 1), ("BAT", t, 0, 44, 10, 80), ("BAT", t, 1, 5, 0, 1), ("GPS", t, 0, 3, 14), ("GPS", t, 1, 1, 2),
                 ("POS", t, 500, 10), ("VIBE", t, 0, 5, 5, 5), ("VIBE", t, 1, 90, 5, 5), ("RCOU", t, *[1500] * 5, motor, 2000, 2000)]
    return rows


def test_ardupilot_log(store, ws):
    dataflash.write(ws / "good.BIN", ardupilot())
    out = flightlog.import_log(store, ME, "good.BIN")
    # The second battery, GPS and sensor, outputs without a motor, and tilting while disarmed are not problems.
    assert out["problems"] == {} and not out["not_in_log"] and out["duration_min"] == round(58 / 60, 2)
    dataflash.write(ws / "bad.bin", ardupilot(motor=1990, roll=30))
    out = flightlog.import_log(store, ME, "bad.bin")
    assert set(out["problems"]) == {"Motor output at its limit", "Roll does not follow its target"} and out["problems"]["Roll does not follow its target"]["at_s"] == 19


def test_ardupilot_log_without_motor_assignment(store, ws):
    dataflash.write(ws / "f.bin", [r for r in ardupilot(motor=2000) if r[0] != "PARM"])
    assert "Motor output at its limit" in flightlog.import_log(store, ME, "f.bin")["not_in_log"]


@pytest.mark.parametrize("name", ["x.ulg", "x.bin"])
@pytest.mark.parametrize("content", [b"not a log", b""])
def test_damaged_log_is_explained(store, ws, name, content):
    (ws / name).write_bytes(content)
    with pytest.raises(RuleError, match="could not be read|no flight data"):
        flightlog.import_log(store, ME, name)
    assert not store.items("flight")


def text_of(path):
    d = docx.Document(path)
    return "\n".join([p.text for p in d.paragraphs] + [c.text for t in d.tables for r in t.rows for c in r.cells])


def test_dgca_documents_mark_gaps_and_keep_written_text(store, ws):
    seed_if_empty(store)
    ref = next(d["ref"] for d in store.items("document") if d["data"]["group"] == "I")
    store.update(ME, ref, body="## Pre-flight checklist\n1. Check ₹, अ and <b>props</b>\n\n## Night work\nNot allowed", data={"number": "PX1-OPS-SOP"})
    store.create(ME, "part", "Motor", data={"quantity": 6})
    out = dgca_docs.build(store, ME)
    assert len(out["documents"]) == 14 and out["gaps"] > 60
    docs = {d["group"]: d["files"] for d in out["documents"]}
    assert all((ws / f).stat().st_size > 5000 for fs in docs.values() for f in fs)
    sop = text_of(ws / docs["I"][0])
    assert "<b>props</b>" in sop and "Night work" in sop and "PX1-OPS-SOP" in sop and "[MISSING: crew roles" in sop and "[MISSING: numbered checklist]" in sop
    assert "[MISSING: one agreed value for: Maximum take-off mass, Paint tank" in text_of(ws / docs["A"][0])
    assert "manufacturer, mpn, supplier, country" in text_of(ws / docs["N"][0])
    assert (ws / docs["A"][1]).read_bytes().startswith(b"%PDF")
    assert len((ws / out["gaps_file"]).read_text(encoding="utf-8-sig").splitlines()) == out["gaps"] + 1


def test_aircraft_release_needs_a_complete_build_record(store, ws):
    ac = store.create(ME, "aircraft", "Aircraft 1", data={"serial_number": "PX1-001"})["ref"]
    with pytest.raises(RuleError, match="already used"):
        store.create(ME, "aircraft", "Copy", data={"serial_number": "px1-001"})
    cmp_ = store.create(ME, "component", "Motor 1", data={"serial_number": "M1"}, links=[ac])["ref"]
    with pytest.raises(RuleError, match="CMP-001 is received.*configuration is not set"):
        store.set_status(ME, ac, "inspected")
    with pytest.raises(RuleError, match="accepted before"):
        store.set_status(ME, cmp_, "installed")
    store.set_status(ME, cmp_, "accepted")
    store.set_status(ME, cmp_, "installed")
    store.update(ME, ac, data={"configuration": "Tether", "firmware_version": "1.0"})
    store.set_status(ME, ac, "inspected")
    with pytest.raises(RuleError, match="no acceptance tests.*weighed mass"):
        store.set_status(ME, ac, "released")
    out = reports.build_record(store, ME, ac)
    text = text_of(ws / out["files"][0])
    assert "acceptance tests" in out["gaps"] and "This aircraft is not released" in docx.Document(ws / out["files"][0]).sections[0].header.paragraphs[0].text and "M1" in text


def test_progress_finds_late_and_blocked_work(store, ws):
    task = store.create(ME, "task", "Late", data={"due": "2020-01-01", "owner": "A"})["ref"]
    issue = store.create(ME, "issue", "Bad", data={"severity": "critical"})["ref"]
    store.create(ME, "milestone", "First flight", links=[task, issue])
    done = store.create(ME, "task", "Done", data={"due": "2020-01-01"})["ref"]
    store.set_status(ME, done, "done")
    p = reports.progress(store)
    assert [t["ref"] for t in p["overdue"]] == [task] and p["finished"][0]["ref"] == done
    assert p["blocked_milestones"][0]["why"] == [f"{task} is overdue", f"{issue} is a critical issue"]
    out = reports.weekly(store, ME)
    assert "First flight" in text_of(ws / out["files"][0]) and dt.datetime.fromisoformat(store.setting("weekly.last")["at"])
    json.dumps(reports.progress(store))
