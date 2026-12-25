"""Stands in for an engineering tool, with the shipped approval rules."""
import json
from pathlib import Path
from types import SimpleNamespace

CONFIG = json.loads((Path(__file__).parents[1] / "config" / "connectors.json").read_text(encoding="utf-8"))


class Stub:
    def __init__(self, cid, answer):
        self.id, self.cfg, self.answer = cid, {**CONFIG[cid], "enabled": True}, answer
        self.state, self.error, self.calls = "on", "", []
        self.tools = type("Any", (dict,), {"__contains__": lambda s, k: True, "__getitem__": lambda s, k: SimpleNamespace(name=k, input_schema={"type": "object"})})()

    async def start(self):
        pass

    async def stop(self):
        pass

    async def call(self, tool, args):
        self.calls.append((tool, args))
        out = self.answer(tool, args)
        if hasattr(out, "__await__"):
            out = await out
        return SimpleNamespace(is_error=False, structured_content=None, content=[SimpleNamespace(type="text", text=out if isinstance(out, str) else json.dumps(out))])
