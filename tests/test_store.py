import pytest

from aerora.store import RuleError, Store

ME, BOT = "human:me", "agent:claude"


def test_requirement_needs_a_passed_test_with_intact_evidence(store, ws):
    req = store.create(BOT, "requirement", "Holds altitude")["ref"]
    test = store.create(BOT, "test", "Hover test", links=[req])["ref"]
    with pytest.raises(RuleError, match="Only a person"):
        store.set_status(BOT, req, "approved")
    store.set_status(ME, req, "approved")
    with pytest.raises(RuleError, match="passed tests"):
        store.set_status(ME, req, "verified")
    with pytest.raises(RuleError, match="evidence"):
        store.set_status(ME, test, "passed")
    store.add_evidence(BOT, "log.csv", links=[test])
    store.set_status(ME, test, "passed")
    (ws / "log.csv").write_text("edited")
    with pytest.raises(RuleError, match="changed after"):
        store.set_status(ME, req, "verified")
    (ws / "log.csv").write_text("thrust,60\n")
    assert store.set_status(ME, req, "verified")["status"] == "verified"
    with pytest.raises(RuleError, match="Reopen"):
        store.update(ME, req, title="Something else")
    with pytest.raises(RuleError, match="Reopen"):
        store.unlink(ME, req, test)
    store.set_status(ME, test, "failed")
    assert store.get(req)["status"] == "approved"


def test_agent_cannot_undo_a_persons_decision(store):
    req = store.create(ME, "requirement", "R")["ref"]
    store.set_status(ME, req, "approved")
    with pytest.raises(RuleError, match="Only a person"):
        store.set_status(BOT, req, "draft")


def test_release_is_blocked_by_open_issues(store):
    rel = store.create(ME, "release", "v1", data={"area": "firmware"})["ref"]
    store.create(ME, "issue", "Baro", data={"area": "firmware", "severity": "critical"})
    with pytest.raises(RuleError, match="ISS-001"):
        store.set_status(ME, rel, "released")


def test_input_checks(store):
    for kind, data in (("risk", {"severity": 11}), ("task", {"due": "soon"}), ("task", {"nope": 1}), ("part", {"quantity": "nan"})):
        with pytest.raises(RuleError):
            store.create(ME, kind, "x", data=data)
    with pytest.raises(RuleError, match="inside the workspace"):
        store.add_evidence(ME, "../t.db")
    with pytest.raises(RuleError, match="from a file"):
        store.create(ME, "evidence", "fake")
    assert store.create(ME, "risk", "x", data={"severity": 9, "occurrence": 2, "detection": 5})["rpn"] == 90
    assert len(store.items("task")) == 0 and store.verify_audit() is None


def test_audit_log_shows_tampering(store):
    store.create(ME, "task", "a"), store.create(ME, "task", "b")
    store.db.execute("UPDATE audit SET actor='human:other' WHERE id=1")
    assert store.verify_audit() == 1


def test_backup_and_export(store, ws, tmp_path):
    store.create(ME, "task", "Keep me")
    store.backup(tmp_path / "backups")
    copy = next((tmp_path / "backups").glob("*.db"))
    assert Store(copy, ws).get("TSK-001")["title"] == "Keep me"
    store.export(ME)
    assert "Keep me" in (ws / "records" / "records.json").read_text()


def test_stale_edit_is_refused(store):
    t = store.create(ME, "task", "a")
    store.update(ME, t["ref"], title="b", rev=t["rev"])
    with pytest.raises(RuleError, match="changed by someone else"):
        store.update(ME, t["ref"], title="c", rev=t["rev"])
