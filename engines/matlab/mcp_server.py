"""MCP server for the Simulink agent's own tools, so the platform can drive them.

Every call still passes through permissions.py. A change to a critical block is
refused unless the caller sends critical_ack=true, which the platform always
shows to a person as a critical approval.
"""
import argparse
import asyncio
import hashlib
import json
import re
import sys
from pathlib import Path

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


CHECK = {"type": "object", "required": ["signal"], "properties": {
    "signal": {"type": "string"}, "label": {"type": "string"}, "after": {"type": "number"}, "until": {"type": "number"},
    "min": {"type": ["number", "null"]}, "max": {"type": ["number", "null"]}}}
OWN_TOOLS = [
    types.Tool(name="sync_model", description="Make sure MATLAB holds the saved version of the model, and return its checksum. Refuses if there are unsaved changes.",
               input_schema={"type": "object", "properties": {}}),
    types.Tool(name="run_scenario", description="Simulate one fault scenario without changing the model, and measure the named logged signals.",
               input_schema={"type": "object", "required": ["scenario"], "properties": {"timeout_s": {"type": "integer"}, "scenario": {
                   "type": "object", "required": ["name", "stop_time", "variables", "checks"], "properties": {
                       "name": {"type": "string"}, "stop_time": {"type": "number", "exclusiveMinimum": 0},
                       "variables": {"type": "array", "items": {"type": "object", "required": ["name", "value"], "properties": {
                           "name": {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_]*$"}, "value": {"type": "number"}}}},
                       "checks": {"type": "array", "minItems": 1, "items": CHECK}}}}}),
]
loaded = None  # checksum of the model file that MATLAB holds


def digest():
    return hashlib.sha256(Path(args.model_path).read_bytes()).hexdigest()


def sync_model():
    global loaded
    eng, name = session._eng, session.model_name
    if str(eng.get_param(name, "Dirty")) != "off":
        raise PermissionDeniedError("The model has unsaved changes in MATLAB. Save or discard them first")
    if loaded != digest():
        eng.close_system(name, 0, nargout=0)
        eng.load_system(str(Path(args.model_path).resolve()), nargout=0)
        loaded = digest()
    return {"model": name, "sha256": loaded}


def run_scenario(scenario, timeout_s=900):
    if bad := [v["name"] for v in scenario["variables"] if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", v["name"])]:
        raise ValueError(f"Not a variable name: {bad}")
    sync_model()
    # every check gets the same fields, so that MATLAB reads the list as one struct array
    checks = [{"signal": c["signal"], "after": c.get("after", 0), "until": c.get("until", scenario["stop_time"])} for c in scenario["checks"]]
    text = json.dumps({"stop_time": scenario["stop_time"], "variables": scenario["variables"], "checks": checks})
    session._eng.addpath(str(Path(__file__).resolve().parent), nargout=0)
    job = session._eng.aerora_run_scenario(session.model_name, text, background=True)
    try:
        return json.loads(job.result(timeout=timeout_s))
    except matlab_tools.matlab.engine.TimeoutError:
        job.cancel()
        return {"error": f"it did not finish within {timeout_s} seconds", "checks": []}


def tool(spec):
    schema = json.loads(json.dumps(spec["input_schema"]))
    if TOOL_POLICY.get(spec["name"], (None,))[0] is ToolCategory.MUTATION:
        schema.setdefault("properties", {})["critical_ack"] = {
            "type": "boolean", "description": "True only for a safety-critical block. A person must approve it as critical."}
    return types.Tool(name=spec["name"], description=spec["description"], input_schema=schema)


async def list_tools(ctx, params):
    return types.ListToolsResult(tools=[tool(t) for t in matlab_tools.CLAUDE_TOOL_SCHEMA] + OWN_TOOLS)


def run(name, data):
    global session, loaded
    own = {"sync_model": sync_model, "run_scenario": run_scenario}
    if name not in own and name not in {t["name"] for t in matlab_tools.CLAUDE_TOOL_SCHEMA}:
        raise ValueError(f"Unknown tool {name}")
    if session is None:
        before = digest()
        fresh = matlab_tools.MatlabSession(model_path=args.model_path, backup_dir=args.backup_dir)
        fresh.start()
        try:
            fresh.set_mode("IMPLEMENT")  # the platform has already obtained approval for each change
        except PermissionDeniedError:
            pass  # a protected master model stays read-only; each change is then refused with its reason
        session, loaded = fresh, before
    if name in own:
        return own[name](**data)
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
