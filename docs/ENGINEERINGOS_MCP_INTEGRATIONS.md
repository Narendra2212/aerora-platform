# EngineeringOS MCP integrations

All tools go through Aerora's Hub. `.mcp.json` has only the `aerora` server. `config/connectors.json` is the configuration; `config/engineering-mcp-catalog.json` is research about candidates.

**No engineering program was connected in this work.** The tests use a small MCP server of their own (`tests/fake_mcp.py`).

| Connector | At first | Source and version | Licence | Verified with the real program |
|---|---|---|---|---|
| `kicad` | On | Konnect, **not pinned**: the `konnect.exe` on your computer | AGPL-3.0 for the archived repository; the successor differs | No |
| `fusion` | On | This repository | Own code | No |
| `fusion-official` | Off | Built into Fusion | Autodesk terms | No |
| `simulink` | On | This repository | Own code; MathWorks licences needed | No |
| `matlab` | On | `matlab-mcp-server`, **not pinned** | Not checked | No |
| `simulation` | On | This repository | Own code; Isaac Sim and AWS terms | No |
| `suppliers` | Off | `partuno` 4.0.1 | Not checked | No |
| `structures` | Off | `ansys-mapdl-mcp` 0.3.2 | Apache-2.0; Ansys licence needed | No |
| `airflow` | Off | `openfoam-mcp`, pinned commit | MIT | No |
| `debugger` | Off | `embedded-debugger-mcp`, pinned commit | Not checked | No |
| `ros2`, `gazebo` | Off | **No server chosen** | - | No |

A person still has to review every licence before commercial use. SolidWorks and FreeCAD have specialists and no connector; their tasks are done by hand.

## States on the Connectors tab

| State | Meaning |
|---|---|
| Disabled | Turned off in the configuration. The setup steps are shown |
| Not ready | The program, address or an environment variable is missing on this computer |
| Not checked | Nobody has started it from here |
| Reachable | It answered and listed its tools. **This does not show that its results are right** |
| Unreachable | It did not answer; the error is shown |

A task whose connector is disabled, not ready or unreachable is blocked with that reason. If a connector's tool list changes after a check, that is a finding.

## Add a connector

1. Choose a server, read its code and licence, and pin a release or commit.
2. Add it to `config/connectors.json` with `"enabled": false` and its `registry` details.
3. Name its read-only tools under `read`, and dangerous ones under `critical` or `deny`. Everything else waits for approval.
4. Turn it on in `connectors.local.json` on one computer, and press Check.
5. Try it on a copy of a design before real use.

The earlier audit recorded KiCad CLI 10.0.6 and an installed Fusion on the owner's computer. It did not find MATLAB, Ansys, OpenFOAM, ROS 2 or Isaac Sim there.
