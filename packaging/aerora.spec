# Two programs share one folder: Aerora (the window) and aerora-agent (the MCP server for Claude).
# They are separate because a windowed program on Windows has no standard input or output.
from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

# The package details (names, versions, licences) are what the software component list is made from.
# python-docx finds its templates from its own source folder, so that folder must exist in the package.
web = [("../src/aerora/web", "aerora/web"), ("../src/aerora/fonts", "aerora/fonts")] + copy_metadata("aerora-platform", recursive=True) + collect_data_files("docx", include_py_files=True)
hidden = collect_submodules("uvicorn") + collect_submodules("mcp.server.mcpserver") + ["pymavlink.dialects.v10.ardupilotmega", "pymavlink.dialects.v20.ardupilotmega", "pymavlink.mavutil", "serial", "serial.tools.list_ports"]
app = Analysis(["app.py"], pathex=["../src"], datas=web, hiddenimports=hidden)
agent = Analysis(["agent.py"], pathex=["../src"], datas=copy_metadata("mcp"), hiddenimports=hidden)
app_exe = EXE(PYZ(app.pure), app.scripts, exclude_binaries=True, name="Aerora", console=False)
agent_exe = EXE(PYZ(agent.pure), agent.scripts, exclude_binaries=True, name="aerora-agent", console=True)
COLLECT(app_exe, app.binaries, app.datas, agent_exe, agent.binaries, agent.datas, name="Aerora")
