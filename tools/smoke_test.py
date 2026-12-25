"""Starts the packaged app and drives it through the packaged MCP server.

    python tools/smoke_test.py dist/Aerora
"""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

folder, ext = Path(sys.argv[1]).resolve(), ".exe" if os.name == "nt" else ""


async def drive(data):
    params = StdioServerParameters(command=str(folder / f"aerora-agent{ext}"), env={"AERORA_DATA": data})
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        assert len((await s.list_tools()).tools) >= 18
        out = await s.call_tool("overview", {})
        assert not out.is_error and len(json.loads(out.content[0].text)["dgca"]) == 14
        refused = await s.call_tool("set_status", {"ref": "REQ-001", "status": "approved"})
        assert refused.is_error and "Only a person" in refused.content[0].text


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as data:
    app = subprocess.Popen([folder / f"Aerora{ext}", "--browser", "--workspace", Path(__file__).parents[1]], env={**os.environ, "AERORA_DATA": data},
                           stdout=subprocess.DEVNULL)
    try:
        info = Path(data) / "agent.json"
        for _ in range(240):
            if info.exists() or app.poll() is not None:
                break
            time.sleep(0.25)
        assert app.poll() is None, f"the app stopped with code {app.returncode}"
        port = json.loads(info.read_text())["port"]
        time.sleep(1)
        page = urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{port}/static/app.js", timeout=20)
        assert b"overviewPage" in page.read()
        asyncio.run(drive(data))
        print("Packaged app works")
    finally:
        app.terminate()
        app.wait(15)
