"""A small MCP server that stands in for CAD, KiCad or AWS in tests."""
import os
import sys

from mcp.server.mcpserver import MCPServer

server = MCPServer("fake")
log = sys.argv[1]


@server.tool()
def get_state() -> str:
    return "state ok"


@server.tool()
def change(size: int) -> str:
    with open(log, "a") as f:
        f.write(f"{size}\n")
    return f"changed to {size}"


@server.tool()
def erase() -> str:
    raise ValueError("cannot erase")


@server.tool()
def crash() -> str:
    os._exit(1)


server.run("stdio")
