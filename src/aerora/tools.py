"""Connecting any MCP server from the app. Every tool of a new server needs approval until an administrator marks it as a read."""
from __future__ import annotations

import json
import re
from pathlib import Path

from .hub import LOCAL, Connector, Hub
from .policy import classify
from .store import RuleError, Store

ID = re.compile(r"[a-z][a-z0-9-]{1,30}")
ENV = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,80}")
URL = re.compile(r"https://[^\s@]+|http://(127\.0\.0\.1|localhost)(:\d+)?(/[^\s@]*)?")
LOOKS_SECRET = re.compile(r"(sk-|ghp_|github_pat_|AKIA|xox[abp]-|-----BEGIN)|(api[_-]?key|token|secret|password)=\S+", re.I)


class Tools:
    """Changes connectors.local.json in the app's data folder, and the running hub with it."""

    def __init__(self, store: Store, hub: Hub, data: Path | None):
        self.store, self.hub, self.path = store, hub, data and data / "connectors.local.json"
        self.shipped = set(json.loads((store.workspace / "config" / "connectors.json").read_text(encoding="utf-8")))

    def _local(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path and self.path.exists() else {}

    async def _apply(self, actor, cid, cfg, what):
        """Write the file first, then swap the connector, so that both always agree."""
        if not self.path:
            raise RuleError("This copy of Aerora has no data folder")
        local = self._local()
        if cfg is None:
            local.pop(cid, None)
        else:
            local[cid] = cfg
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(local, indent=1, ensure_ascii=False), encoding="utf-8")
        temp.replace(self.path)
        with self.store.tx():
            self.store.log(actor, what, f"connector-{cid}", {"config": cfg})
        old = self.hub.connectors.pop(cid, None)
        if old:
            await old.stop()
        base = json.loads((self.store.workspace / "config" / "connectors.json").read_text(encoding="utf-8")).get(cid, {"label": cid})
        if cfg is not None or cid in self.shipped:
            self.hub.connectors[cid] = Connector(cid, {**base, **(cfg or {})}, self.hub.expand)

    def _busy(self, cid):
        if self.store.rows("SELECT id FROM runs WHERE connector=? AND status IN ('running','pending')", cid):
            raise RuleError("A call to this tool is running or waiting for approval. Finish it first")

    def _where(self, b) -> dict:
        """How to start or reach the server, checked."""
        url, command = str(b.get("url") or "").strip(), str(b.get("command") or "").strip()
        if bool(url) == bool(command):
            raise RuleError("Give either a program to start or a web address")
        args = b.get("args") or []
        if not isinstance(args, list) or not all(isinstance(a, str) and len(a) < 2000 for a in args) or len(args) > 60:
            raise RuleError("The arguments must be a list of texts")
        if LOOKS_SECRET.search(" ".join([url, command, *args])):
            raise RuleError("Do not put a key or password here. Set it as an environment variable, and enter only the variable's name")
        names = [str(n).strip() for n in b.get("env_from") or [] if str(n).strip()]
        token = str(b.get("token_env") or "").strip()
        if any(not ENV.fullmatch(n) for n in [*names, *([token] if token else [])]):
            raise RuleError("Enter names of environment variables, not their values")
        if url:
            if not URL.fullmatch(url):
                raise RuleError("The address must start with https://, or point to this computer")
            return {"url": url, **({"token_env": token} if token else {})}
        return {"command": command, "args": args, "env_from": names}

    async def add(self, actor, b) -> dict:
        cid, label = str(b.get("id") or "").strip().lower(), str(b.get("label") or "").strip()
        if not ID.fullmatch(cid) or cid == LOCAL or cid in self.shipped or cid in self.hub.connectors:
            raise RuleError("Use a new short name, with small letters, digits and hyphens")
        if not 1 <= len(label) <= 80:
            raise RuleError("Give the tool a name")
        minutes = float(b.get("timeout_min") or 5)
        if not 0.1 <= minutes <= 240:
            raise RuleError("The time limit must be from 0.1 to 240 minutes")
        await self._apply(actor, cid, {"label": label, "area": "added", "about": str(b.get("about") or "")[:400], "setup": "Added on this computer.", **self._where(b), "timeout": round(minutes * 60), "custom": True, "policy": {}}, "add-tool")
        return {"id": cid}

    async def rules(self, actor, cid, rules: dict) -> dict:
        """Set the risk of each tool by its exact name. Patterns are not accepted here, so a new tool never becomes a read by itself."""
        cfg = self._local().get(cid)
        if not cfg or not cfg.get("custom"):
            raise RuleError("Rules can only be set here for a tool that you added. The others are in config/connectors.json")
        self._busy(cid)
        have = {t["name"] for t in await self.hub.tools(cid)}
        if unknown := rules.keys() - have:
            raise RuleError(f"This server has no tool {', '.join(sorted(unknown))}")
        if any(v not in ("read", "write", "critical", "deny") for v in rules.values()) or any(set(n) & set("*?[") for n in rules):
            raise RuleError("Each rule must be read, write, critical or deny")
        await self._apply(actor, cid, cfg | {"policy": {k: sorted(n for n, v in rules.items() if v == k) for k in ("read", "critical", "deny")}}, "set-tool-rules")
        return {"id": cid}

    async def configure(self, actor, cid, b) -> dict:
        """Turn a tool on or off, or set where it is on this computer. Its approval rules stay as they are."""
        if cid not in self.hub.connectors or cid == LOCAL:
            raise RuleError(f"Unknown tool '{cid}'")
        self._busy(cid)
        cfg = dict(self._local().get(cid, {}))
        if "enabled" in b:
            cfg["enabled"] = b["enabled"] is True
        if b.get("command") or b.get("url"):
            where = self._where(b)
            if "args" not in b:  # keep the shipped arguments when only the program moves
                where.pop("args", None)
            cfg = {k: v for k, v in cfg.items() if k not in ("url", "token_env", "command") and (k != "args" or "args" not in b)} | {k: v for k, v in where.items() if k != "env_from" or v}
        await self._apply(actor, cid, cfg, "configure-tool")
        return {"id": cid}

    async def remove(self, actor, cid) -> dict:
        if cid in self.shipped or cid not in self._local():
            raise RuleError("Only a tool that you added can be removed")
        self._busy(cid)
        await self._apply(actor, cid, None, "remove-tool")
        return {"removed": cid}

    def view(self) -> list[dict]:
        local, out = self._local(), []
        for c in self.hub.connectors.values():
            if c.id != LOCAL:
                cfg = c.cfg
                out.append({"id": c.id, "label": cfg["label"], "custom": bool(cfg.get("custom")), "enabled": cfg.get("enabled", True), "command": cfg.get("command", ""), "args": cfg.get("args", []), "url": cfg.get("url", ""), "changed_here": c.id in local,
                            "rules": {t: classify(cfg.get("policy", {}), t, {}) for t in c.tools}})
        return out
