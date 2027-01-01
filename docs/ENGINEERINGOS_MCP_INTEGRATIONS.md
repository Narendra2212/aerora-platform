# EngineeringOS MCP integration status

The MCP catalog is candidate research, not a live connection configuration. Aerora's existing Hub remains the controlled gateway. `config/connectors.json` is the runtime configuration; the EngineeringOS catalog does not add external servers to `.mcp.json`.

| Connector area | Source configuration | Local inventory and runtime validation |
|---|---|---|
| KiCad / Konnect | Configured | KiCad CLI 10.0.6 is installed. Aerora MCP handshake and project-specific tool calls were not run. |
| Fusion local add-in | Configured | Fusion appears in the installed-app inventory but was not running. Add-in and MCP handshake were not checked. |
| Fusion official | Disabled | No live connection check. |
| MATLAB / Simulink | Configured | `matlab` was not found on PATH. License and MATLAB Engine were not validated. |
| Isaac Sim / AWS | Configured with lifecycle actions | `isaac-sim` was not found on PATH. Credentials, account, worker and cost path were not exercised. |
| Ansys MAPDL | Disabled | `ansys` and `mapdl` were not found on PATH. License and exact workflow were not validated. |
| OpenFOAM / WSL2 | Disabled | OpenFOAM commands were not found on PATH. WSL executable exists; distro and OpenFOAM installation were not checked. |
| ROS 2 | Candidate | `ros2` was not found on PATH. |
| Embedded debugger | Disabled | Not checked; no hardware operation performed. |
| Suppliers | Disabled | Not checked; no credentials or live query. |

`claude mcp list` timed out after 20 seconds. The local command inventory does not prove that Aerora connectors start or expose their configured schemas. Before a pilot, pin a release/commit, inspect current license and dependencies, validate actual tool schemas, define exact risk rules and test against an isolated workspace. No candidate is marked real-tool verified.
