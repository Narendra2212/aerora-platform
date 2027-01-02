# EngineeringOS release readiness

Date: 2027-01-02. **The software is ready for a supervised trial. It is not proven with a real model or real engineering programs, and it certifies nothing about the aircraft.**

| Capability | Implemented | Unit tested | Integration tested | Mock tested | Real-tool verified |
|---|---|---|---|---|---|
| Supervisor, leases, events, recovery | Yes | Yes | Yes | - | Not applicable |
| Separate monitor process | Yes | Yes | Yes, as a real process on Linux | - | Windows logon task: not tested here |
| Registry of 51 agents | Yes | Yes | Yes | - | Definitions load in Claude Code 2.1.358 |
| Agent runs by Aerora | Yes | Yes | Yes | Yes | **No**: no real model call |
| Claude Code session with a specialist token | Yes | Yes | MCP tools against the real API | - | **No** |
| Claude Code hook log | Yes | Yes | Yes | - | Hooks wrote real lines in this session |
| Approvals, tool policy, tokens | Yes | Yes | Yes | Yes | Not applicable |
| Artifacts, lineage, stale work | Yes | Yes | Yes | - | No real design files |
| Independent review, release gates | Yes | Yes | Yes | Yes | Not applicable |
| 14 workflows | Yes | Yes | Order, blocking and review | Yes | **No** |
| Dashboard | Yes | Paths checked against the API | Yes, in Chromium | - | Not applicable |
| KiCad, Fusion, MATLAB, Simulink, Isaac Sim connectors | Configured | Policy only | No | No | **No** |
| Ansys, OpenFOAM, debugger, suppliers | Configured, off | Policy only | No | No | **Blocked**: software, licences or hardware |
| ROS 2, Gazebo | **Not implemented**: no server chosen | - | - | - | Blocked |
| SolidWorks, FreeCAD connectors | **Not implemented** | - | - | - | By hand only |

## Decisions for the engineering owner

1. Maximum take-off mass: the records say 24 kg and 25 kg.
2. Paint tank: the records say 5.75 L and 6.0 L.
3. Centre of gravity limits are missing in `config/aircraft.json`.
4. Bench test limits are missing in `config/hil.json`.
5. Licence reviews for every external connector, and versions for Konnect and the MATLAB server.
6. Which ROS 2 and Gazebo servers to use, if any.

Work that needs 1, 3 or 4 waits until they are settled. Record 1 and 2 as a decision, then settle them on the Operations tab. Put 3 and 4 into the configuration files.

## Known limits

- Nothing is monitored while Aerora and `aerora-supervisor` are both stopped.
- Aerora does not see a changed Fusion, KiCad or MATLAB file until its new revision is recorded.
- Subagents of the CTO inside Claude Code have no specialist identity.
- Aerora records model cost for its own agents only, not for Claude Code sessions.
- A gate checks that evidence exists, is current and was reviewed. It does not judge the engineering.
