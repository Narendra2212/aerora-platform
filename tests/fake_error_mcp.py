"""An MCP server whose only tool replies with a protocol error."""
import asyncio

import mcp.types as types
from mcp import MCPError
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server


async def list_tools(ctx, params):
    return types.ListToolsResult(tools=[types.Tool(name="act", input_schema={"type": "object"})])


async def call_tool(ctx, params):
    raise MCPError(code=-32001 - 100, message="aws is missing")


async def main():
    server = Server("fake", on_list_tools=list_tools, on_call_tool=call_tool)
    async with stdio_server() as (r, w):
        await server.run(r, w, server.create_initialization_options())


asyncio.run(main())
