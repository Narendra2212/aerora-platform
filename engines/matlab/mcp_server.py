"""MCP server for the Simulink agent's own tools, so the platform can drive them.

Every call still passes through permissions.py. A change to a critical block is
refused unless the caller sends critical_ack=true, which the platform always
shows to a person as a critical approval.
"""
import argparse
import asyncio
import json
import sys

import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

import matlab_tools
from exceptions import PermissionDeniedError
from permissions import TOOL_POLICY, ToolCategory

p = argparse.ArgumentParser()
p.add_argument("--model-path", required=True)
p.add_argument("--backup-dir", default="./backups")
args = p.parse_args()
session = None


def tool(spec):
    schema = json.loads(json.dumps(spec["input_schema"]))
    if TOOL_POLICY.get(spec["name"], (None,))[0] is ToolCategory.MUTATION:
        schema.setdefault("properties", {})["critical_ack"] = {
            "type": "boolean", "description": "True only for a safety-critical block. A person must approve it as critical."}
    return types.Tool(name=spec["name"], description=spec["description"], input_schema=schema)


async def list_tools(ctx, params):
    return types.ListToolsResult(tools=[tool(t) for t in matlab_tools.CLAUDE_TOOL_SCHEMA])


def run(name, data):
    global session
    if name not in {t["name"] for t in matlab_tools.CLAUDE_TOOL_SCHEMA}:
        raise ValueError(f"Unknown tool {name}")
    if session is None:
        fresh = matlab_tools.MatlabSession(model_path=args.model_path, backup_dir=args.backup_dir)
        fresh.start()
        try:
            fresh.set_mode("IMPLEMENT")  # the platform has already obtained approval for each change
        except PermissionDeniedError:
            pass  # a protected master model stays read-only; each change is then refused with its reason
        session = fresh
    session.set_critical_ack(data.pop("critical_ack", False) is True)
    try:
        return matlab_tools.dispatch(session, name, data)
    finally:
        session.set_critical_ack(False)


async def call_tool(ctx, params):
    try:
        result = await asyncio.to_thread(run, params.name, dict(params.arguments or {}))
        text, failed = result if isinstance(result, str) else json.dumps(result, default=str), False
    except Exception as e:  # noqa: BLE001 - reported to the caller as a tool error
        text, failed = f"{type(e).__name__}: {e}", True
    return types.CallToolResult(content=[types.TextContent(type="text", text=text)], is_error=failed)


async def main():
    server = Server("aerora-simulink", on_list_tools=list_tools, on_call_tool=call_tool)
    async with stdio_server() as (read, write):
        sys.stdout = sys.stderr  # MATLAB output must not mix with the protocol stream
        await server.run(read, write, server.create_initialization_options())
    if session is not None:
        session.stop()


asyncio.run(main())
