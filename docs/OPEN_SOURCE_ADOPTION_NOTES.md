# Open-source adoption notes

## Priority order
1. Reuse existing Aerora connectors where they already exist.
2. Prefer official vendor MCP/agentic toolkits for licensed applications.
3. Adopt a maintained open-source MCP server if its license and version fit.
4. Build a thin Aerora adapter/wrapper only when there is a concrete gap.
5. Build a new MCP server from scratch only if no suitable maintained solution exists.

## Candidate assessment
- `mixelpixx/KiCAD-MCP-Server`: MIT; KiCad 9/10. The upstream README announces KiCad 11 migration beginning Jan 1 2027. Pin the release matched to the installed KiCad version. The project's Konnect successor has different licensing and commercial terms.
- `mixelpixx/Konnect`: original code AGPL-3.0 and archived; successor is Konnect-EDA. Confirm company license and exact distribution terms before commercial use.
- `prim-design/fusion-mcp`: promising open-source Fusion control path. Compare with existing Aerora Fusion add-in; verify current license, supported Fusion build and live API stability.
- `ansys/pymapdl-mcp`: Ansys-maintained, Apache-2.0, Alpha classification in repository metadata. Verify solver workflow, license entitlement and release maturity.
- `matlab/matlab-mcp-server`: official MathWorks server. Respect MATLAB product/toolbox licenses.
- `matlab/simulink-agentic-toolkit`: official MathWorks toolkit for Simulink agent workflows. Evaluate its overlap with Aerora's custom engine.
- `0xFFD/openfoam-mcp`: MIT. Good WSL/Linux candidate; case scripts and coded boundary conditions are executable code.
- `tspspi/mcpFreeCAD`: candidate FreeCAD bridge. Verify current repository license, code security and FreeCAD compatibility.
- `Ranch-Hand-Robotics/rde-mcp-ros-2`: candidate ROS 2 CLI MCP. Read-only operations first; topic publishing, service calls, actions and launch operations require strict policy.
- `NVIDIA-Omniverse/kit-usd-agents`: Isaac Sim/OpenUSD documentation and semantic retrieval MCP; not equivalent to a live simulation-control server.
- `mochan-b/isaacsim-mcp`: community live-session candidate requiring a running Isaac Sim VS Code code executor; it permits Python execution inside Isaac Sim. Isolate and critically gate it.
- `OpenMDAO/OpenMDAO`: use as a Python multidisciplinary optimization library, not as an MCP server. Wrap only narrowly defined optimization jobs with validated inputs.

## Do not auto-install
No external repository is automatically installed or trusted by this pack. Pin an exact commit/release, inspect LICENSE, security policy, CI, dependencies and tool behavior first.
