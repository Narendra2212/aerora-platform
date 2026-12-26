"""Checks that this copy of Aerora can run an AI agent: `aerora --self-check`.

A local stand-in answers in place of Claude, and all records go to a temporary folder. Nothing is sent, billed or approved,
and your own records and sign-in are not used.
"""
from __future__ import annotations

import asyncio
import json
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import hilsim
from .agents import Agents
from .hub import Hub
from .store import RuleError, Store

WHO = "system:self-check"
SCRIPT = [("tool_use", {"type": "tool_use", "id": "tu_1", "name": "create_record", "input": {"kind": "issue", "title": "Self-check"}}),
          ("end_turn", {"type": "text", "text": "Done"})]


def _events(stop, block):
    text = block["type"] == "text"
    start = {"type": "text", "text": ""} if text else block | {"input": {}}
    delta = {"type": "text_delta", "text": block["text"]} if text else {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
    message = {"id": "m", "type": "message", "role": "assistant", "model": "stand-in", "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 1}}
    return [("message_start", {"message": message}), ("content_block_start", {"index": 0, "content_block": start}), ("content_block_delta", {"index": 0, "delta": delta}),
            ("content_block_stop", {"index": 0}), ("message_delta", {"delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 10}}), ("message_stop", {})]


def _stand_in(script):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for name, data in _events(*script.pop(0)):
                self.wfile.write(f"event: {name}\ndata: {json.dumps({'type': name, **data})}\n\n".encode())

        def log_message(self, *a):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


async def _job(store, port):
    import anthropic
    web = anthropic.DefaultAsyncHttpxClient(trust_env=False)  # a company proxy must not see or block this
    client = anthropic.AsyncAnthropic(api_key="self-check", base_url=f"http://127.0.0.1:{port}", max_retries=0, http_client=web)
    hub = Hub(store, {})
    agents = Agents(store, hub, {}, client=client)
    store.save_setting("agents.settings", {"on": True})
    try:
        rid = agents.start(WHO, "planning", "Create one test issue")["id"]
        await asyncio.wait([agents._tasks[rid]], timeout=60)
        return agents.get(rid)
    finally:
        await agents.close()
        await hub.close()


def run(workspace: Path) -> str:
    """Raises if an agent cannot work in this copy."""
    server = _stand_in(list(SCRIPT))
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            store = Store(Path(folder) / "check.db", workspace)
            try:
                job = asyncio.run(_job(store, server.server_port))
                made = [(i["title"], i["status"]) for i in store.items("issue")]
            finally:
                store.db.close()
    finally:
        server.shutdown()
        server.server_close()
    if job["status"] != "done" or made != [("Self-check", "open")]:
        raise RuleError(f"The test agent did not finish: {job['status']}. {job['note']}")
    hilsim.Aircraft({"motors": [], "home": [0, 0, 0]}).sensor_message()  # the packaged app must carry its magnetic field table
    return "The AI agents can run in this copy of Aerora"
