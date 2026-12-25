"""The platform's own automations, offered as one more connector so that they use the same approvals and log."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from .hub import LOCAL
from .store import RuleError


class LocalConnector:
    """Looks like a hub.Connector, but runs Python functions in this app."""

    def __init__(self):
        self.id, self.state, self.error, self.tools = LOCAL, "on", "", {}
        self.cfg = {"label": "Aerora automation", "area": "automation", "about": "Multi-step work across your tools.",
                    "policy": {"read": [], "critical": [], "deny": []}, "actions": []}
        self._functions, self._running = {}, set()

    def add(self, name, risk, description, properties, function, required=()):
        """`function(run_id, args)` may be async. `risk` is read, write or critical."""
        schema = {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}
        self.tools[name] = SimpleNamespace(name=name, description=description, input_schema=schema)
        self._functions[name] = function
        if risk != "write":
            self.cfg["policy"][risk].append(name)

    async def start(self):
        pass

    async def stop(self):
        pass

    async def call(self, tool, args, run_id):
        if tool in self._running:
            raise RuleError(f"{tool} is already running. Wait for it to finish")
        self._running.add(tool)
        try:
            result = self._functions[tool](run_id, args)
            return await result if asyncio.iscoroutine(result) else result
        finally:
            self._running.discard(tool)
