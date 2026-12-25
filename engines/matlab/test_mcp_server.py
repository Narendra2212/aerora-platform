"""Starts the real MCP wrapper with a stand-in for matlab.engine."""
import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).parent
STUB = '''
class MatlabExecutionError(Exception): pass
class _E:
    def find_system(self, *a, **k): return ['copy']
    def __getattr__(self, name):
        return lambda *a, **k: ""
def start_matlab(*a): print("MATLAB banner that must not reach the protocol"); return _E()
def find_matlab(): return ()
'''


def test_wrapper_lists_tools_and_refuses_unacknowledged_critical_change(tmp_path):
    (tmp_path / "matlab").mkdir()
    (tmp_path / "matlab" / "__init__.py").write_text("")
    (tmp_path / "matlab" / "engine.py").write_text(STUB)
    (tmp_path / "copy.slx").write_text("x")

    async def go():
        params = StdioServerParameters(command=sys.executable, cwd=str(tmp_path), env={"PYTHONPATH": os.pathsep.join([str(tmp_path), str(HERE)])},
                                       args=[str(HERE / "mcp_server.py"), "--model-path", str(tmp_path / "copy.slx"), "--backup-dir", str(tmp_path / "b")])
        async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
            await s.initialize()
            tools = {t.name: t.input_schema["properties"] for t in (await s.list_tools()).tools}
            assert "critical_ack" in tools["set_param"] and "critical_ack" not in tools["get_solver_info"]
            args = {k: "1" for k in tools["set_param"] if k != "critical_ack"}
            args["block_path"] = "copy/Attitude PID/Gain"
            out = await s.call_tool("set_param", args)
            assert out.is_error and "critical" in out.content[0].text.lower(), out.content[0].text
            bad = await s.call_tool("no_such_tool", {})
            assert bad.is_error
    asyncio.run(go())
