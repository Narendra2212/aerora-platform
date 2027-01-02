"""Records, links, tool runs and a tamper-evident audit log, in one SQLite file."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

from . import gates
from .errors import RuleError
from .kinds import KINDS

SCHEMA = """
CREATE TABLE IF NOT EXISTS items(ref TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL,
  body TEXT NOT NULL DEFAULT '', data TEXT NOT NULL DEFAULT '{}', rev INTEGER NOT NULL DEFAULT 1,
  created_by TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS items_kind ON items(kind);
CREATE TABLE IF NOT EXISTS links(src TEXT NOT NULL REFERENCES items(ref), dst TEXT NOT NULL REFERENCES items(ref),
  PRIMARY KEY(src, dst));
CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY, connector TEXT NOT NULL, tool TEXT NOT NULL, args TEXT NOT NULL,
  risk TEXT NOT NULL, status TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', requested_by TEXT NOT NULL,
  decided_by TEXT, result TEXT, created_at TEXT NOT NULL, finished_at TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users(name TEXT PRIMARY KEY, role TEXT NOT NULL, password TEXT NOT NULL, agent TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS agent_runs(id INTEGER PRIMARY KEY, role TEXT NOT NULL, task TEXT NOT NULL, status TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
  setup TEXT NOT NULL, messages TEXT NOT NULL, calls TEXT NOT NULL DEFAULT '[]', spent REAL NOT NULL DEFAULT 0, held REAL NOT NULL DEFAULT 0,
  created_by TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, ts TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
  ref TEXT NOT NULL, detail TEXT NOT NULL, prev TEXT NOT NULL, hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS engineering_tasks(
  id TEXT PRIMARY KEY, objective TEXT NOT NULL, accountable_agent TEXT NOT NULL, requesting_agent TEXT NOT NULL,
  human_owner TEXT NOT NULL, status TEXT NOT NULL, baseline TEXT NOT NULL, dependencies TEXT NOT NULL,
  contract TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1, lease_owner TEXT, lease_until TEXT,
  heartbeat_at TEXT, created_by TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS engineering_tasks_status ON engineering_tasks(status, updated_at);
CREATE TABLE IF NOT EXISTS engineering_events(
  event_id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES engineering_tasks(id), event_type TEXT NOT NULL,
  actor TEXT NOT NULL, payload TEXT NOT NULL, occurred_at TEXT NOT NULL, received_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS engineering_events_task ON engineering_events(task_id, occurred_at);
CREATE TABLE IF NOT EXISTS engineering_reviews(
  id INTEGER PRIMARY KEY, task_id TEXT NOT NULL REFERENCES engineering_tasks(id), reviewer TEXT NOT NULL,
  status TEXT NOT NULL, evidence TEXT NOT NULL DEFAULT '[]', note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS engineering_reviews_status ON engineering_reviews(status, created_at);
CREATE TABLE IF NOT EXISTS engineering_workflows(
  id TEXT PRIMARY KEY, template_id TEXT NOT NULL, template_revision TEXT NOT NULL, status TEXT NOT NULL,
  baseline TEXT NOT NULL, inputs TEXT NOT NULL, task_ids TEXT NOT NULL, created_by TEXT NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS engineering_workflows_status ON engineering_workflows(status, created_at);
CREATE TABLE IF NOT EXISTS engineering_task_evidence(
  task_id TEXT NOT NULL REFERENCES engineering_tasks(id), evidence_ref TEXT NOT NULL REFERENCES items(ref),
  sha256 TEXT NOT NULL, role TEXT NOT NULL, attached_by TEXT NOT NULL, attached_at TEXT NOT NULL,
  PRIMARY KEY(task_id,evidence_ref,role));
CREATE INDEX IF NOT EXISTS engineering_task_evidence_ref ON engineering_task_evidence(evidence_ref);
CREATE TABLE IF NOT EXISTS engineering_agent_tokens(
  token_id TEXT PRIMARY KEY, agent_name TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
  created_by TEXT NOT NULL, created_at TEXT NOT NULL, revoked_at TEXT);
CREATE INDEX IF NOT EXISTS engineering_agent_tokens_agent ON engineering_agent_tokens(agent_name,revoked_at);
CREATE TABLE IF NOT EXISTS engineering_agent_events(
  event_id TEXT PRIMARY KEY, event_type TEXT NOT NULL, agent_name TEXT NOT NULL, session TEXT NOT NULL,
  payload TEXT NOT NULL, occurred_at TEXT NOT NULL, received_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS engineering_agent_events_agent ON engineering_agent_events(agent_name, occurred_at);
CREATE TABLE IF NOT EXISTS engineering_findings(
  key TEXT PRIMARY KEY, rule TEXT NOT NULL, severity TEXT NOT NULL, subject TEXT NOT NULL, detail TEXT NOT NULL,
  suggestion TEXT NOT NULL, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, resolved_at TEXT);
CREATE TABLE IF NOT EXISTS engineering_artifacts(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, revision TEXT NOT NULL, type TEXT NOT NULL, domain TEXT NOT NULL,
  storage TEXT NOT NULL, sha256 TEXT NOT NULL, hash_source TEXT NOT NULL, evidence_ref TEXT, task_id TEXT REFERENCES engineering_tasks(id),
  tool TEXT NOT NULL, status TEXT NOT NULL, stale_reason TEXT, created_by TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(name, revision));
CREATE INDEX IF NOT EXISTS engineering_artifacts_task ON engineering_artifacts(task_id);
CREATE TABLE IF NOT EXISTS engineering_artifact_inputs(
  artifact_id TEXT NOT NULL REFERENCES engineering_artifacts(id), input_id TEXT NOT NULL REFERENCES engineering_artifacts(id),
  PRIMARY KEY(artifact_id, input_id));
CREATE TABLE IF NOT EXISTS engineering_sources(name TEXT PRIMARY KEY, revision TEXT NOT NULL, updated_by TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS engineering_connector_health(
  connector TEXT PRIMARY KEY, state TEXT NOT NULL, tools TEXT NOT NULL, schema_hash TEXT NOT NULL, drift TEXT NOT NULL DEFAULT '',
  error TEXT NOT NULL, checked_by TEXT NOT NULL, checked_at TEXT NOT NULL, reachable_at TEXT);
CREATE TABLE IF NOT EXISTS engineering_releases(
  id TEXT PRIMARY KEY, gate TEXT NOT NULL, subject TEXT NOT NULL, task_ids TEXT NOT NULL, status TEXT NOT NULL, checks TEXT NOT NULL,
  note TEXT NOT NULL, recommended_by TEXT NOT NULL, decided_by TEXT, decision_note TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS engineering_requirement_resolutions(
  item TEXT PRIMARY KEY, value TEXT NOT NULL, decision_ref TEXT NOT NULL REFERENCES items(ref), resolved_by TEXT NOT NULL, resolved_at TEXT NOT NULL);
"""

# Columns added after a table first shipped. They are only ever added, so an older database keeps all its rows.
COLUMNS = {
    "runs": {"task_id": "TEXT"},
    "agent_runs": {"task_id": "TEXT"},
    "engineering_events": {"severity": "TEXT NOT NULL DEFAULT 'info'", "source": "TEXT NOT NULL DEFAULT 'reported'"},
    "engineering_workflows": {"template": "TEXT NOT NULL DEFAULT '{}'"},
    "engineering_tasks": {"title": "TEXT NOT NULL DEFAULT ''", "domain": "TEXT NOT NULL DEFAULT ''", "priority": "INTEGER NOT NULL DEFAULT 3",
                          "deadline_at": "TEXT", "started_at": "TEXT", "completed_at": "TEXT", "failure_reason": "TEXT", "blocked_reason": "TEXT",
                          "stale_reason": "TEXT", "hold_reason": "TEXT", "attempt": "INTEGER NOT NULL DEFAULT 1", "lease_id": "TEXT",
                          "waiting_since": "TEXT", "waited_seconds": "REAL NOT NULL DEFAULT 0", "agent_run_id": "INTEGER", "manual": "INTEGER NOT NULL DEFAULT 0"},
}


def now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def is_human(actor: str) -> bool:
    """True for a person who may approve. Engineers on a shared server are "member:" instead."""
    return actor.startswith("human:")


class Store:
    def __init__(self, db: str | Path, workspace: str | Path):
        self.workspace = Path(workspace).resolve()
        self.lock = threading.RLock()
        self.db = sqlite3.connect(db, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self._upgrade()

    def _upgrade(self):
        with self.tx():  # the window and the standalone monitor may open the file at the same moment
            for table, columns in COLUMNS.items():
                have = {r["name"] for r in self.rows(f"PRAGMA table_info({table})")}
                for name, kind in columns.items():
                    if name not in have:
                        self.db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
            self.db.execute("CREATE INDEX IF NOT EXISTS runs_task ON runs(task_id)")
            # "completed" could only be reached through a verified independent review, and is now called what it is.
            self.db.execute("UPDATE engineering_tasks SET status='verified' WHERE status='completed'")

    @contextmanager
    def tx(self):
        """One change and its audit entry commit together or not at all."""
        with self.lock:
            if self.db.in_transaction:
                yield
                return
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
            self.db.execute("COMMIT")

    def rows(self, sql, *params) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, params)]

    def setting(self, key, default=None):
        found = self.rows("SELECT value FROM settings WHERE key=?", key)
        return json.loads(found[0]["value"]) if found else default

    def save_setting(self, key, value):
        with self.tx():
            self.db.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))

    # ---- audit -------------------------------------------------------------
    @staticmethod
    def _digest(prev, ts, actor, action, ref, detail):
        return hashlib.sha256(json.dumps([prev, ts, actor, action, ref, detail]).encode()).hexdigest()

    def log(self, actor, action, ref, detail=None):
        last = self.rows("SELECT hash FROM audit ORDER BY id DESC LIMIT 1")
        prev, ts = last[0]["hash"] if last else "", now()
        text = json.dumps(detail or {}, sort_keys=True, default=str)
        self.db.execute("INSERT INTO audit(ts,actor,action,ref,detail,prev,hash) VALUES(?,?,?,?,?,?,?)",
                        (ts, actor, action, str(ref), text, prev, self._digest(prev, ts, actor, action, str(ref), text)))

    def verify_audit(self) -> int | None:
        """The id of the first altered entry, or None if the chain is intact."""
        prev = ""
        for r in self.rows("SELECT * FROM audit ORDER BY id"):
            if r["prev"] != prev or r["hash"] != self._digest(prev, r["ts"], r["actor"], r["action"], r["ref"], r["detail"]):
                return r["id"]
            prev = r["hash"]
        return None

    # ---- backup and export -------------------------------------------------
    def backup(self, folder: Path, keep=30):
        """One copy per day, made when the app starts."""
        folder.mkdir(exist_ok=True)
        target = folder / f"aerora-{dt.date.today()}.db"
        if not target.exists():
            copy = sqlite3.connect(target)
            with self.lock:
                self.db.backup(copy)
            copy.close()
        for old in sorted(folder.glob("aerora-*.db"))[:-keep]:
            old.unlink()

    def export(self, actor) -> dict:
        """Write every record as sorted JSON, so that Git shows what changed."""
        target = self.workspace / "records" / "records.json"
        target.parent.mkdir(exist_ok=True)
        with self.tx():
            items = self.items()
            links = [[r["src"], r["dst"]] for r in self.rows("SELECT * FROM links ORDER BY src, dst")]
            target.write_text(json.dumps({"items": items, "links": links}, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
            self.log(actor, "export", "records", {"count": len(items)})
        return {"path": "records/records.json", "count": len(items)}

    # ---- records -----------------------------------------------------------
    def _out(self, row):
        item = dict(row)
        item["data"] = json.loads(item["data"])
        d = item["data"]
        if item["kind"] == "risk" and all(d.get(k) for k in ("severity", "occurrence", "detection")):
            item["rpn"] = d["severity"] * d["occurrence"] * d["detection"]
        return item

    def items(self, kind=None, status=None, q=None) -> list[dict]:
        sql, p = "SELECT * FROM items WHERE 1=1", []
        for col, val in (("kind", kind), ("status", status)):
            if val:
                sql, p = sql + f" AND {col}=?", p + [val]
        if q:
            sql, p = sql + " AND instr(lower(ref||' '||title||' '||body||' '||data), lower(?))", p + [q]
        return [self._out(r) for r in self.rows(sql + " ORDER BY kind, length(ref), ref", *p)]

    def get(self, ref) -> dict:
        found = self.rows("SELECT * FROM items WHERE ref=?", ref)
        if not found:
            raise KeyError(ref)
        item = self._out(found[0])
        item["links"] = [self._out(r) for r in self.rows(
            "SELECT * FROM items WHERE ref IN (SELECT dst FROM links WHERE src=? UNION SELECT src FROM links WHERE dst=?) "
            "ORDER BY kind, length(ref), ref", ref, ref)]
        return item

    def _clean(self, kind, data) -> dict:
        out = {}
        for key, val in (data or {}).items():
            spec = KINDS[kind]["fields"].get(key)
            if spec is None:
                raise RuleError(f"{kind} has no field '{key}'")
            if val in (None, ""):
                continue
            if spec == "system":
                pass
            elif isinstance(spec, list):
                if val not in spec:
                    raise RuleError(f"{key} must be one of: {', '.join(spec)}")
            elif spec in ("number", "score", "signed"):
                try:
                    val = int(val) if spec == "score" else float(val)
                except (TypeError, ValueError):
                    raise RuleError(f"{key} must be a number") from None
                if spec == "score" and not 1 <= val <= 10:
                    raise RuleError(f"{key} must be from 1 to 10")
                if spec == "signed" and not -1e9 < val < 1e9:
                    raise RuleError(f"{key} is out of range")
                if spec == "number" and not 0 <= val < 1e15:
                    raise RuleError(f"{key} must be zero or more")
            elif spec == "date":
                try:
                    val = dt.date.fromisoformat(str(val)).isoformat()
                except ValueError:
                    raise RuleError(f"{key} must be a date like 2027-01-31") from None
            else:
                val = str(val)
            out[key] = val
        return out

    @staticmethod
    def _by_hand(kind, data, old):
        """Refuse a hand-written value for a field that only the platform may write, such as a signed step."""
        for key, val in (data or {}).items():
            if KINDS[kind]["fields"].get(key) == "system" and val != old.get(key):
                raise RuleError(f"{key} is written by the platform and cannot be changed by hand")

    def create(self, actor, kind, title, body="", data=None, links=(), system=None) -> dict:
        """`system` holds platform-written fields. Only this package's own code may pass it."""
        if kind not in KINDS:
            raise RuleError(f"Unknown record type '{kind}'")
        self._by_hand(kind, data, {})
        data = {**(data or {}), **(system or {})}
        if kind == "evidence":
            raise RuleError("Add evidence from a file, so that its checksum is recorded")
        return self._insert(actor, kind, title, body, self._clean(kind, data), links)

    def _insert(self, actor, kind, title, body, data, links=()):
        title = (title or "").strip()
        if not title:
            raise RuleError("A title is needed")
        spec, ts = KINDS[kind], now()
        with self.tx():
            self._unique_serial(kind, data)
            n = self.rows("SELECT coalesce(max(cast(substr(ref,?) AS INTEGER)),0)+1 AS n FROM items WHERE kind=?",
                          len(spec["prefix"]) + 2, kind)[0]["n"]
            ref = f"{spec['prefix']}-{n:03d}"
            self.db.execute("INSERT INTO items(ref,kind,title,status,body,data,created_by,created_at,updated_at) "
                            "VALUES(?,?,?,?,?,?,?,?,?)",
                            (ref, kind, title, spec["statuses"][0], body or "", json.dumps(data), actor, ts, ts))
            self.log(actor, "create", ref, {"title": title, "body": body, "data": data})
            for other in links:
                self.link(actor, ref, other)
        return self.get(ref)

    def _unique_serial(self, kind, data, ref=None):
        serial = data.get("serial_number")
        if kind in ("aircraft", "component", "battery", "instrument") and serial:
            for other in self.items(kind):
                if other["ref"] != ref and other["data"].get("serial_number", "").lower() == serial.lower() \
                        and other["data"].get("part") == data.get("part"):
                    raise RuleError(f"Serial number {serial} is already used by {other['ref']}")

    def update(self, actor, ref, title=None, body=None, data=None, rev=None) -> dict:
        with self.tx():
            item = self.get(ref)
            if rev is not None and rev != item["rev"]:
                raise RuleError(f"{ref} was changed by someone else. Reload it and try again")
            if item["status"] in KINDS[item["kind"]]["locked"]:
                raise RuleError(f"{ref} is {item['status']}. Reopen it before changing it")
            self._by_hand(item["kind"], data, item["data"])
            merged = self._clean(item["kind"], {**item["data"], **(data or {})})
            new = {"title": item["title"] if title is None else title.strip(),
                   "body": item["body"] if body is None else body, "data": merged}
            if not new["title"]:
                raise RuleError("A title is needed")
            before = {k: item[k] for k in new}
            self._unique_serial(item["kind"], merged, ref)
            if new != before:
                self.db.execute("UPDATE items SET title=?, body=?, data=?, rev=rev+1, updated_at=? WHERE ref=?",
                                (new["title"], new["body"], json.dumps(merged), now(), ref))
                self.log(actor, "update", ref, {"before": before, "after": new})
        return self.get(ref)

    def record(self, actor, ref, **system) -> dict:
        """Write platform fields, also on a locked record: a receipt changes an approved order, for example."""
        with self.tx():
            item = self.get(ref)
            if wrong := [k for k in system if KINDS[item["kind"]]["fields"].get(k) != "system"]:
                raise RuleError(f"{', '.join(wrong)} is not a platform field")
            data = self._clean(item["kind"], {**item["data"], **system})
            if data != item["data"]:
                self.db.execute("UPDATE items SET data=?, rev=rev+1, updated_at=? WHERE ref=?", (json.dumps(data), now(), ref))
                self.log(actor, "update", ref, {"before": {k: item["data"].get(k) for k in system}, "after": system})
        return self.get(ref)

    def set_status(self, actor, ref, status, note="") -> dict:
        with self.tx():
            item = self.get(ref)
            spec = KINDS[item["kind"]]
            if status not in spec["statuses"]:
                raise RuleError(f"{item['kind']} status must be one of: {', '.join(spec['statuses'])}")
            if status == item["status"]:
                return item
            if not is_human(actor) and (status in spec["human"] or item["status"] in spec["human"]):
                raise RuleError(f"Only a person who can approve may move {ref} from {item['status']} to {status}")
            self._gate(item, status)
            self._write_status(actor, item, status, note)
            gates.after(self, actor, item, status)
            if item["kind"] == "test" and item["status"] == "passed":
                for req in item["links"]:  # a requirement cannot stay verified on a withdrawn test
                    if req["kind"] == "requirement" and req["status"] == "verified":
                        self._write_status(actor, req, "approved", f"{ref} is no longer passed")
        return self.get(ref)

    def _write_status(self, actor, item, status, note):
        self.db.execute("UPDATE items SET status=?, rev=rev+1, updated_at=? WHERE ref=?", (status, now(), item["ref"]))
        self.log(actor, "status", item["ref"], {"from": item["status"], "to": status, "note": note})

    def _gate(self, item, status):
        """What must be true before a record may claim a status."""
        kind, links = item["kind"], item["links"]
        gates.check(self, item, status)
        linked = lambda k: [i for i in links if i["kind"] == k]  # noqa: E731
        if (kind, status) in {("test", "passed"), ("test", "failed"), ("document", "approved"), ("issue", "closed")}:
            evidence = linked("evidence")
            if not evidence:
                raise RuleError(f"{item['ref']} needs linked evidence before it can be {status}")
            for e in evidence:
                self.check_evidence(e)
        if kind == "requirement" and status == "verified":
            tests = linked("test")
            bad = [t["ref"] for t in tests if t["status"] != "passed"]
            if item["status"] != "approved":
                raise RuleError(f"{item['ref']} must be approved before it can be verified")
            if not tests or bad:
                raise RuleError(f"{item['ref']} needs passed tests" + (f"; not passed: {', '.join(bad)}" if bad else ""))
            for t in tests:
                for e in self.get(t["ref"])["links"]:
                    if e["kind"] == "evidence":
                        self.check_evidence(e)
        if kind == "decision" and status == "decided" and not item["data"].get("choice"):
            raise RuleError("Record the choice before marking this decided")
        if kind == "change" and status == "implemented" and item["status"] != "approved":
            raise RuleError("A change must be approved before it is implemented")
        if kind == "risk" and status in ("mitigated", "accepted") and not item["data"].get("mitigation"):
            raise RuleError("Record the mitigation first")
        if kind == "mass" and status == "weighed":
            if not item["data"].get("mass_kg"):
                raise RuleError("Enter the weighed mass first")
            if not linked("evidence"):
                raise RuleError(f"{item['ref']} needs linked evidence, such as the scale record, before it can be weighed")
            for e in linked("evidence"):
                self.check_evidence(e)
        if kind == "component" and status == "installed":
            if item["status"] != "accepted":
                raise RuleError(f"{item['ref']} must be accepted before it is installed")
            if len(linked("aircraft")) != 1:
                raise RuleError(f"Link {item['ref']} to exactly one aircraft first")
        if kind == "aircraft" and status in ("inspected", "released"):
            parts, tests = linked("component"), linked("test")
            problems = [f"{c['ref']} is {c['status']}" for c in parts if c["status"] != "installed"]
            problems += [f"{t['ref']} is {t['status']}" for t in tests if t["status"] != "passed"]
            problems += [f"{i['ref']} is an open {i['data']['severity']} issue" for i in linked("issue")
                         if i["status"] != "closed" and i["data"].get("severity") in ("high", "critical")]
            problems += [f"{k.replace('_', ' ')} is not set" for k in ("serial_number", "configuration", "firmware_version") if not item["data"].get(k)]
            problems += gates.open_work(self, item["ref"])
            if not parts:
                problems.append("no serialised components are linked")
            if status == "released":
                if item["status"] != "inspected":
                    problems.append("it has not been inspected")
                if not tests:
                    problems.append("no acceptance tests are linked")
                if not item["data"].get("weighed_mass_kg"):
                    problems.append("the weighed mass is not set")
            if problems:
                raise RuleError(f"{item['ref']} cannot be {status}: " + "; ".join(problems))
        if kind == "aircraft" and status == "in_service" and item["status"] != "released":
            raise RuleError(f"{item['ref']} must be released first")
        if kind == "aircraft" and status == "in_service" and (problems := gates.open_work(self, item["ref"])):
            raise RuleError(f"{item['ref']} cannot go into service: " + "; ".join(problems))
        if kind == "release" and status == "released":
            reqs = linked("requirement")
            problems = [f"{r['ref']} is {r['status']}" for r in reqs if r["status"] != "verified"]
            if not reqs:
                problems.append("no requirements are linked")
            area = item["data"].get("area")
            if not area:
                problems.append("no area is set")
            problems += [f"{i['ref']} is an unresolved {i['data']['severity']} issue" for i in self.items("issue")
                         if i["status"] != "closed" and i["data"].get("severity") in ("high", "critical")
                         and (i["data"].get("area") == area or i["ref"] in {x["ref"] for x in links})]
            if problems:
                raise RuleError(f"{item['ref']} cannot be released: " + "; ".join(problems))

    def link(self, actor, a, b):
        with self.tx():
            self.get(a), self.get(b)
            if a == b:
                raise RuleError("A record cannot be linked to itself")
            src, dst = sorted((a, b))
            if self.db.execute("INSERT OR IGNORE INTO links VALUES(?,?)", (src, dst)).rowcount:
                self.log(actor, "link", src, {"with": dst})

    def unlink(self, actor, a, b):
        with self.tx():
            for item in (self.get(a), self.get(b)):
                if item["kind"] != "evidence" and item["status"] in KINDS[item["kind"]]["locked"]:
                    raise RuleError(f"{item['ref']} is {item['status']}. Reopen it before removing its links")
            src, dst = sorted((a, b))
            if self.db.execute("DELETE FROM links WHERE src=? AND dst=?", (src, dst)).rowcount:
                self.log(actor, "unlink", src, {"with": dst})

    # ---- evidence ----------------------------------------------------------
    def inside(self, path) -> Path:
        full = (self.workspace / path).resolve()
        if not full.is_relative_to(self.workspace):
            raise RuleError("The file must be inside the workspace folder")
        return full

    def add_evidence(self, actor, path, title="", links=(), origin="") -> dict:
        full = self.inside(path)
        if not full.is_file():
            raise RuleError(f"File not found: {path}")
        rel = full.relative_to(self.workspace).as_posix()
        data = {"path": rel, "sha256": sha256(full), "size": full.stat().st_size, "origin": origin or actor}
        return self._insert(actor, "evidence", title or rel, "", data, links)

    def check_evidence(self, item):
        full = self.inside(item["data"]["path"])
        if not full.is_file():
            raise RuleError(f"{item['ref']}: the file {item['data']['path']} is missing")
        if sha256(full) != item["data"]["sha256"]:
            raise RuleError(f"{item['ref']}: the file {item['data']['path']} changed after it was recorded")
