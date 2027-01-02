"""Connects to engineering tools over MCP and runs calls through the approval policy."""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import sys
import tempfile
from contextlib import asynccontextmanager, suppress
from pathlib import Path

import jsonschema
from mcp import ClientSession, MCPError, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
from mcp.types import CONNECTION_CLOSED, REQUEST_TIMEOUT

from .policy import classify, effective
from .store import RuleError, Store, is_human, now

START_TIMEOUT = 60
MAX_RESULT = 200_000
LOCAL = "aerora"  # the platform's own workflows, see workflows.py


def expand(text: str, workspace: Path) -> str:
    python = sys.executable if not getattr(sys, "frozen", False) else (shutil.which("python") or "python")
    text = text.replace("${workspace}", str(workspace)).replace("${python}", python)
    return os.path.expandvars(text)


class Connector:
    """One live MCP session. The session lives in its own task, because the SDK
    requires a connection to be opened and closed by the same task."""

    def __init__(self, cid, cfg, expand):
        self.id, self.cfg, self.expand = cid, cfg, expand
        self.state, self.error, self.tools, self._stderr = "off", "", {}, ""
        self._session = self._task = self._stop = None
        self._lifecycle = asyncio.Lock()
        self.busy = asyncio.Lock()  # CAD and MATLAB sessions are stateful: one call at a time

    def missing(self) -> str:
        """What is plainly not there on this computer, without starting anything. Nothing missing does not mean that it works."""
        cfg = self.cfg
        if cfg.get("url"):
            return f"The {cfg['token_env']} environment variable is not set" if cfg.get("token_env") and not os.environ.get(cfg["token_env"]) else ""
        if not cfg.get("command"):
            return "No program or address is set for it"
        if not shutil.which(command := self.expand(cfg["command"])):
            return f"Program not found: {command}"
        unset = [v for v in re.findall(r"%(\w+)%", " ".join(self.expand(a) for a in cfg.get("args", []))) if v not in os.environ]
        return f"The {unset[0]} environment variable is not set" if unset else ""

    @asynccontextmanager
    async def _transport(self):
        cfg = self.cfg
        if cfg.get("url"):
            env = cfg.get("token_env")
            if env and not os.environ.get(env):
                raise RuleError(f"Set the {env} environment variable first")
            headers = {"Authorization": f"Bearer {os.environ[env]}"} if env else {}
            async with create_mcp_http_client(headers=headers) as http:
                async with streamable_http_client(cfg["url"], http_client=http) as streams:
                    yield streams[0], streams[1]
            return
        if not cfg.get("command"):
            raise RuleError(f"No program or address is set for {cfg['label']}. {cfg.get('setup', '')}".strip())
        command = self.expand(cfg["command"])
        if not shutil.which(command):
            raise RuleError(f"Program not found: {command}")
        params = StdioServerParameters(command=command, args=[self.expand(a) for a in cfg.get("args", [])],
                                       cwd=self.expand(cfg["cwd"]) if cfg.get("cwd") else None,
                                       env={k: self.expand(v) for k, v in cfg.get("env", {}).items()}
                                       | {k: os.environ[k] for k in cfg.get("env_from", []) if k in os.environ})
        with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as errors:
            try:
                async with stdio_client(params, errlog=errors) as streams:
                    yield streams[0], streams[1]
            finally:
                errors.seek(0)
                self._stderr = " ".join(errors.read().strip().splitlines()[-4:])[-700:]

    async def _run(self, ready):
        try:
            async with self._transport() as (read, write), ClientSession(read, write) as session:
                await session.initialize()
                tools = await self._list(session)
                self._session, self.tools, self.state, self.error = session, tools, "on", ""
                if not ready.done():
                    ready.set_result(None)
                await self._stop.wait()
        except BaseException as e:
            while isinstance(e, BaseExceptionGroup):
                e = e.exceptions[0]
            self.error = " ".join(filter(None, [str(e) or type(e).__name__, self._stderr]))
            if not ready.done():
                ready.set_exception(RuleError(f"{self.cfg['label']} did not start: {self.error}"))
        finally:
            self._session, self.state = None, "error" if self.error else "off"

    async def start(self):
        async with self._lifecycle:
            if self.state == "on":
                return
            self.state, self.error, self._stderr, self._stop = "starting", "", "", asyncio.Event()
            ready = asyncio.get_running_loop().create_future()
            self._task = asyncio.create_task(self._run(ready))
            try:
                await asyncio.wait_for(asyncio.shield(ready), START_TIMEOUT)
            except TimeoutError:
                self._task.cancel()
                ready.cancel()
                self.error = "no answer"
                raise RuleError(f"{self.cfg['label']} did not answer within {START_TIMEOUT} seconds") from None

    async def stop(self):
        async with self._lifecycle:
            if self._task and not self._task.done():
                self._stop.set()
                await asyncio.wait([self._task], timeout=10)
                self._task.cancel()

    async def call(self, tool, args):
        if self.state != "on":
            await self.start()
        async with self.busy:
            result = await self._session.call_tool(tool, args, read_timeout_seconds=self.cfg.get("timeout", 300))
            if self.cfg.get("tools_change"):  # some servers offer more tools once they are connected to their program
                with suppress(MCPError):
                    self.tools = await self._list(self._session)
            return result

    @staticmethod
    async def _list(session):
        tools, cursor = {}, None
        while True:
            page = await session.list_tools(cursor=cursor) if cursor else await session.list_tools()
            tools |= {t.name: t for t in page.tools}
            cursor = getattr(page, "next_cursor", None)
            if not cursor:
                return tools


class Hub:
    def __init__(self, store: Store, connectors: dict):
        self.store = store
        self.connectors = {k: Connector(k, v, self.expand) for k, v in connectors.items()}
        self._tasks = {}
        self.guards = []  # callables(connector, tool, args) that raise RuleError to refuse a call
        self.on_event = lambda kind, run: None
        self.authorizers = []  # callables(actor, connector, tool, args, risk, task_id) that raise RuleError to refuse a request
        self.approval_checks = []  # callables(run) that raise RuleError when a stored call may no longer be approved
        self.observers = []  # callables(run), told after each change of a run's status
        with store.tx():  # a call cut off by a crash may or may not have taken effect
            for r in store.rows("SELECT id FROM runs WHERE status='running'"):
                self._finish(r["id"], "unknown", "The app closed while this was running. Check the tool before trying again.")

    def _changed(self, rid):
        """Tell the observers. One that fails must not change what happened to the call, so it is only logged."""
        for observer in self.observers:
            try:
                observer(self.run(rid))
            except Exception as e:  # noqa: BLE001
                with self.store.tx():
                    self.store.log("system", "observer-error", f"run-{rid}", {"error": f"{type(e).__name__}: {e}"[:300]})

    def expand(self, text: str) -> str:
        return expand(text, self.store.workspace)

    def known(self) -> dict:
        """Each connector's settings, with a function that says what is missing for it."""
        return {cid: c.cfg | {"missing": getattr(c, "missing", lambda: "")} for cid, c in self.connectors.items()}

    def _connector(self, cid) -> Connector:
        if cid not in self.connectors:
            raise RuleError(f"Unknown connector '{cid}'")
        c = self.connectors[cid]
        if not c.cfg.get("enabled", True):
            raise RuleError(f"{c.cfg['label']} is turned off. {c.cfg.get('setup', '')}".strip())
        return c

    def overview(self) -> list[dict]:
        return [{"id": c.id, "label": c.cfg["label"], "area": c.cfg.get("area", ""), "about": c.cfg.get("about", ""),
                 "setup": c.cfg.get("setup", ""), "enabled": c.cfg.get("enabled", True), "state": c.state,
                 "error": c.error, "tools": len(c.tools), "actions": c.cfg.get("actions", [])}
                for c in self.connectors.values()]

    async def tools(self, cid) -> list[dict]:
        c = self._connector(cid)
        await c.start()
        return [{"name": t.name, "description": t.description or "", "input_schema": t.input_schema,
                 "risk": effective(c.cfg.get("policy", {}), t, {}, own=cid == LOCAL)} for t in c.tools.values()]

    # ---- calls -------------------------------------------------------------
    async def request(self, actor, cid, tool, args=None, reason="", task_id=None) -> dict:
        c, args = self._connector(cid), args or {}
        await c.start()
        if tool not in c.tools:
            raise RuleError(f"{c.cfg['label']} has no tool '{tool}'")
        try:
            jsonschema.validate(args, c.tools[tool].input_schema)
        except jsonschema.ValidationError as e:
            raise RuleError(f"Wrong input for {tool}: {e.message}") from None
        risk = effective(c.cfg.get("policy", {}), c.tools[tool], args, own=cid == LOCAL)
        for guard in self.guards:
            guard(cid, tool, args)
        if risk == "deny":
            raise RuleError(f"{tool} is not allowed by the platform's policy")
        for authorize in self.authorizers:
            authorize(actor, cid, tool, args, risk, task_id)
        with self.store.tx():
            rid = self.store.db.execute(
                "INSERT INTO runs(connector,tool,args,risk,status,reason,requested_by,created_at,task_id) VALUES(?,?,?,?,?,?,?,?,?)",
                (cid, tool, json.dumps(args, sort_keys=True), risk, "running" if risk == "read" else "pending",
                 reason, actor, now(), task_id)).lastrowid
            self.store.log(actor, "request", f"run-{rid}", {"connector": cid, "tool": tool, "args": args, "risk": risk, "reason": reason} | ({"task": task_id} if task_id else {}))
        self._changed(rid)
        if risk == "read" and cid == LOCAL:
            self._spawn(rid)  # a workflow can take minutes, so the caller polls it
            await asyncio.wait([self._tasks[rid]], timeout=2)
        elif risk == "read":
            await self._execute(rid)
        else:
            self.on_event("approval", self.run(rid))
        return self.run(rid)

    def _spawn(self, rid):
        task = self._tasks[rid] = asyncio.get_running_loop().create_task(self._execute(rid))
        task.add_done_callback(lambda t: (self._tasks.pop(rid, None), t.cancelled() or t.exception()))

    def cancel(self, actor, rid) -> dict:
        if not is_human(actor):
            raise RuleError("Only a person can stop a run")
        if rid not in self._tasks or self.run(rid)["connector"] != LOCAL:
            raise RuleError("Only a running workflow can be stopped")
        with self.store.tx():
            self.store.log(actor, "stop", f"run-{rid}")
        self._tasks[rid].cancel()
        return self.run(rid)

    async def peek(self, cid, tool, args=None) -> dict | str:
        """A read that is not recorded, for workflows that poll."""
        c = self._connector(cid)
        if classify(c.cfg.get("policy", {}), tool, args or {}) != "read":
            raise RuleError(f"{tool} is not a read")
        return self._value(await c.call(tool, args or {}))

    async def child(self, parent, cid, tool, args=None):
        """One step of an approved workflow. It is recorded, and any result but success raises."""
        c, args, run = self._connector(cid), args or {}, self.run(parent)
        await c.start()
        if tool not in c.tools:
            raise RuleError(f"{c.cfg['label']} has no tool '{tool}'")
        risk = effective(c.cfg.get("policy", {}), c.tools[tool], args, own=cid == LOCAL)
        if risk == "deny":
            raise RuleError(f"{tool} is not allowed by the platform's policy")
        with self.store.tx():
            rid = self.store.db.execute(
                "INSERT INTO runs(connector,tool,args,risk,status,reason,requested_by,decided_by,created_at,task_id) VALUES(?,?,?,?,'running',?,?,?,?,?)",
                (cid, tool, json.dumps(args, sort_keys=True), risk, f"Step of run {parent}", f"workflow:run-{parent}",
                 run["decided_by"] or run["requested_by"], now(), run["task_id"])).lastrowid
            self.store.log(f"workflow:run-{parent}", "request", f"run-{rid}", {"connector": cid, "tool": tool, "args": args, "risk": risk})
        text = await self._execute(rid)  # the full answer: the stored one may be cut
        done = self.run(rid)
        if done["status"] != "done":
            raise RuleError(f"{tool} ended as {done['status']}: {(done['result'] or '')[-600:]}")
        try:
            return json.loads(text)
        except ValueError:
            return text

    def progress(self, rid, text):
        with self.store.tx():
            old = self.run(rid)["result"] or ""
            self.store.db.execute("UPDATE runs SET result=? WHERE id=?", ((old + f"{now()[11:19]} {text}\n")[-MAX_RESULT:], rid))

    @staticmethod
    def _text(result):
        parts = [getattr(p, "text", None) or f"[{p.type} content]" for p in result.content]
        return "\n".join(parts) or json.dumps(result.structured_content or {})

    def _value(self, result):
        text = self._text(result)
        if result.is_error:
            raise RuleError(text[-600:])
        try:
            return json.loads(text)
        except ValueError:
            return text

    def decide(self, actor, rid, approve: bool, confirm="") -> dict:
        """Approve or reject the stored call. It then runs exactly as stored, at most once."""
        if not is_human(actor):
            raise RuleError("Only a person can approve a call")
        with self.store.tx():
            run = self.run(rid)
            if run["status"] != "pending":
                raise RuleError(f"This call is already {run['status']}")
            if approve and run["risk"] == "critical" and confirm != run["tool"]:
                raise RuleError(f"This is a critical action. Type {run['tool']} to confirm")
            for check in self.approval_checks if approve else ():
                check(run)
            self.store.db.execute("UPDATE runs SET status=?, decided_by=?, finished_at=? WHERE id=?",
                                  ("running" if approve else "rejected", actor, None if approve else now(), rid))
            self.store.log(actor, "approve" if approve else "reject", f"run-{rid}")
        self._changed(rid)
        if approve:
            self._spawn(rid)
        return self.run(rid)

    async def _execute(self, rid):
        run = self.run(rid)
        c = self.connectors[run["connector"]]
        if run["connector"] == LOCAL:
            return await self._workflow(c, run)
        try:
            for guard in self.guards if not run["requested_by"].startswith("workflow:") else ():
                guard(run["connector"], run["tool"], run["args"])
            if c.state != "on":  # nothing has been sent yet, so this is a clean failure
                await c.start()
        except Exception as e:
            self._finish(rid, "failed", str(e))
            return
        try:
            result = await c.call(run["tool"], run["args"])
            text = self._text(result)
            self._finish(rid, "failed" if result.is_error else "done", text)
            return text
        except MCPError as e:
            if e.error.code in (CONNECTION_CLOSED, REQUEST_TIMEOUT):
                self._lost(rid, run, e)
            else:  # the tool did answer, with an error
                self._finish(rid, "failed", str(e))
        except BaseException as e:
            self._lost(rid, run, e)
            if not isinstance(e, Exception):
                raise

    async def _workflow(self, c, run):
        rid = run["id"]
        steps = lambda: (self.run(rid)["result"] or "")  # noqa: E731
        try:
            result = await c.call(run["tool"], run["args"], rid)
            self._finish(rid, "done", steps() + (result if isinstance(result, str) else json.dumps(result, indent=1, ensure_ascii=False)))
        except asyncio.CancelledError:
            self._finish(rid, "failed", steps() + "Stopped before it finished.")
            raise
        except Exception as e:
            self._finish(rid, "failed", steps() + (str(e) or type(e).__name__))

    def _lost(self, rid, run, e):
        # The tool may have acted even though no answer arrived, so never call this a failure or retry it.
        self._finish(rid, "unknown" if run["risk"] != "read" else "failed",
                     f"No answer from the tool ({str(e) or type(e).__name__}). Check its state before trying again.")

    def _finish(self, rid, status, result):
        if len(result) > MAX_RESULT:
            result = result[:MAX_RESULT] + f"\n[Cut: {len(result) - MAX_RESULT} more characters]"
        with self.store.tx():
            self.store.db.execute("UPDATE runs SET status=?, result=?, finished_at=? WHERE id=?", (status, result, now(), rid))
            self.store.log("system", "finish", f"run-{rid}", {"status": status})
        self._changed(rid)
        if status in ("failed", "unknown"):
            self.on_event(status, self.run(rid))

    def _run_out(self, r):
        return {**r, "args": json.loads(r["args"])}

    def run(self, rid) -> dict:
        found = self.store.rows("SELECT * FROM runs WHERE id=?", rid)
        if not found:
            raise KeyError(f"run-{rid}")
        return self._run_out(found[0])

    def runs(self, status=None, limit=100) -> list[dict]:
        where, p = ("WHERE status=?", [status]) if status else ("", [])
        return [self._run_out(r) for r in self.store.rows(f"SELECT * FROM runs {where} ORDER BY id DESC LIMIT ?", *p, limit)]

    async def close(self):
        workflows = [t for r, t in self._tasks.items() if self.run(r)["connector"] == LOCAL]
        for t in workflows:
            t.cancel()  # each one cleans up, for example by stopping the GPU worker
        await asyncio.gather(*workflows, return_exceptions=True)
        await asyncio.gather(*(c.stop() for c in self.connectors.values()), return_exceptions=True)


def load_connectors(workspace: Path, data_dir: Path) -> dict:
    """The shared file, with this computer's own paths and switches laid over it."""
    base = json.loads((workspace / "config" / "connectors.json").read_text(encoding="utf-8"))
    if LOCAL in base:
        raise RuleError(f"'{LOCAL}' is reserved for the platform's own workflows")
    local = data_dir / "connectors.local.json"
    if local.exists():
        for cid, extra in json.loads(local.read_text(encoding="utf-8")).items():
            if cid in base and "policy" in extra:
                raise RuleError("Approval rules belong in config/connectors.json, where changes are reviewed in Git")
            base[cid] = {**base.get(cid, {"label": cid}), **extra}
    return base
