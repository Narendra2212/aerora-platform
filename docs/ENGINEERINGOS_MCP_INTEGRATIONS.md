# EngineeringOS MCP integration status

The MCP catalog is candidate research, not a live connection configuration. Aerora's existing Hub remains the controlled gateway. `config/connectors.json` is the runtime configuration; the EngineeringOS catalog does not add external servers to `.mcp.json`.

| Connector area | Source configuration | Runtime validation |
|---|---|---|
| KiCad / Konnect | Configured | Not checked on this machine. |
| Fusion local add-in | Configured | Not checked on this machine. |
| Fusion official | Disabled | Not checked. |
| MATLAB / Simulink | Configured | Not checked; license and MATLAB Engine not validated. |
| Isaac Sim / AWS | Configured with lifecycle actions | Not checked; credentials, account, worker and cost path not exercised. |
| Ansys MAPDL | Disabled | Not checked; license and exact workflow not validated. |
| OpenFOAM / WSL2 | Disabled | Not checked. |
| Embedded debugger | Disabled | Not checked; no hardware operation performed. |
| Suppliers | Disabled | Not checked; no credentials or live query. |

Before a pilot, pin a release/commit, inspect current license and dependencies, validate actual tool schemas, define exact risk rules and test against an isolated workspace. No candidate is marked real-tool verified.
