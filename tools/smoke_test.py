"""Starts the packaged app and drives it through the packaged MCP server.

    python tools/smoke_test.py dist/Aerora
"""
import asyncio
import json
import os
import ssl
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pymavlink.dialects.v20 import ardupilotmega as mav

from aerora.store import Store

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
import dataflash  # noqa: E402

root = Path(__file__).resolve().parents[1]
folder, ext = Path(sys.argv[1]).resolve(), ".exe" if os.name == "nt" else ""


async def drive(data):
    params = StdioServerParameters(command=str(folder / f"aerora-agent{ext}"), env={"AERORA_DATA": data})
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        assert len((await s.list_tools()).tools) >= 40
        out = await s.call_tool("overview", {})
        assert not out.is_error and len(json.loads(out.content[0].text)["dgca"]) == 14
        refused = await s.call_tool("set_status", {"ref": "REQ-001", "status": "approved"})
        assert refused.is_error and "Only a person" in refused.content[0].text
        # These need files and modules that the package must carry: templates, fonts and log readers.
        drafts = await s.call_tool("draft_dgca_documents", {})
        assert not drafts.is_error, drafts.content[0].text
        assert all((root / f).stat().st_size > 5000 for d in json.loads(drafts.content[0].text)["documents"] for f in d["files"])
        lists = await s.call_tool("call_connector", {"connector": "aerora", "tool": "make_component_lists", "args": {}, "reason": "smoke test"})
        assert not lists.is_error, lists.content[0].text
        for _ in range(60):
            view = json.loads((await s.call_tool("software_security", {})).content[0].text)
            if view["sbom"]:
                break
            await asyncio.sleep(0.5)
        names = json.loads((root / view["sbom"]["products"][0]["file"]).read_text(encoding="utf-8"))["components"]
        assert {"anthropic", "pyserial", "pymavlink"} <= {c["name"].lower() for c in names}, "the package details are missing"
        for log in (telemetry(), dataflash_log()):
            flight = await s.call_tool("import_flight_log", {"path": log})
            assert not flight.is_error and "Battery too low" in flight.content[0].text, flight.content[0].text


def dataflash_log():
    path = root / "reports" / "smoke" / "flight.bin"
    path.parent.mkdir(parents=True, exist_ok=True)
    dataflash.write(path, [("BAT", t, 0, 44.0, 10.0, 5) for t in range(20)])
    return path.relative_to(root).as_posix()


def telemetry():
    link, path = mav.MAVLink(None, srcSystem=1), root / "reports" / "smoke" / "flight.tlog"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as f:
        for t in range(20):
            for m in (link.heartbeat_encode(mav.MAV_TYPE_HEXAROTOR, 3, 0, 0, 0), link.sys_status_encode(0, 0, 0, 0, 44000, 0, 5, 0, 0, 0, 0, 0, 0)):
                f.write(struct.pack(">Q", int((1_790_000_000 + t) * 1e6)) + m.pack(link))
    return path.relative_to(root).as_posix()


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as data:
    # One AI agent job inside the packaged program, against a local stand-in for Claude.
    check = subprocess.run([folder / f"Aerora{ext}", "--self-check", "--workspace", root], env={**os.environ, "AERORA_DATA": data}, timeout=120)
    report = Path(data) / "self-check.txt"
    assert check.returncode == 0, report.read_text(encoding="utf-8") if report.exists() else f"code {check.returncode}"
    first = Store(Path(data) / "aerora.db", root)
    first.save_setting("server", {"on": True, "port": 18443, "names": ["localhost"]})
    first.db.close()
    app = subprocess.Popen([folder / f"Aerora{ext}", "--browser", "--workspace", root], env={**os.environ, "AERORA_DATA": data},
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
        trust = ssl.create_default_context(cafile=Path(data) / "tls" / "aerora-cert.pem")
        team = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=trust))
        assert b"Aerora" in team.open("https://localhost:18443/", timeout=20).read()
        asyncio.run(drive(data))
        print("Packaged app works")
    finally:
        app.terminate()
        app.wait(15)
