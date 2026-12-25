# Two programs share one folder: Aerora (the window) and aerora-agent (the MCP server for Claude).
# They are separate because a windowed program on Windows has no standard input or output.
from PyInstaller.utils.hooks import collect_submodules, copy_metadata

web = [("../src/aerora/web", "aerora/web")] + copy_metadata("mcp")
hidden = collect_submodules("uvicorn") + collect_submodules("mcp.server.mcpserver")
app = Analysis(["app.py"], pathex=["../src"], datas=web, hiddenimports=hidden)
agent = Analysis(["agent.py"], pathex=["../src"], datas=copy_metadata("mcp"), hiddenimports=hidden)
app_exe = EXE(PYZ(app.pure), app.scripts, exclude_binaries=True, name="Aerora", console=False)
agent_exe = EXE(PYZ(agent.pure), agent.scripts, exclude_binaries=True, name="aerora-agent", console=True)
COLLECT(app_exe, app.binaries, app.datas, agent_exe, agent.binaries, agent.datas, name="Aerora")
