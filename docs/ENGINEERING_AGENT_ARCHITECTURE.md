# Aerora EngineeringOS — Engineering-Only Agent Architecture

## Scope boundary

This system runs engineering operations only: systems engineering, product design, mechanical/CAD, materials, structural/CFD/thermal, electronics/PCB/power, firmware, flight controls, robotics, simulation, AI perception/edge deployment, test/verification, reliability, configuration, manufacturing engineering, technical documentation and engineering certification evidence.

It intentionally excludes HR, payroll, accounting, finance management, sales, marketing, CRM, legal administration, customer support and general business operations. Existing company-management software remains authoritative for those functions.

## Agent fleet

- **Supervisor:** `aerora-cto` — the only agent allowed to spawn other agents. It is intended to run as the primary Claude Code agent (`claude --agent aerora-cto`).
- **Specialists:** 50 dedicated agents defined in `.claude/agents/`. They do not spawn nested agents and do not approve their own work.
- **Reusable workflows:** 21 engineering skills in `.claude/skills/`.

The agents are role definitions, not 40 continuously running processes. Claude Code creates agents when the CTO delegates a task. Lifecycle hooks record event metadata. Persistent company-wide scheduling/monitoring requires a separate Aerora backend supervisor service; the hook log alone is not an always-on daemon.

## Existing Aerora architecture to preserve

The current repo already includes a Python desktop app, `Agents`, `Hub`, `Store`, `Services`, `agent_server`, a single Aerora MCP server and connector policies. Preserve these systems. New external MCP servers should be registered as Aerora Hub connectors and run through Hub approval/audit rather than being exposed directly to Claude Code.

Current configured engineering connectors identified from the repo include KiCad/Konnect, Fusion local, Fusion official (disabled), Simulink, MATLAB, AWS/Isaac simulation, Ansys MAPDL (disabled), OpenFOAM/WSL (disabled), and a hardware debugger (disabled). Supplier lookup exists as an engineering component research connector. Live availability must be checked at runtime.

## AI CTO control loop

1. Observe events (agent start/stop, task completion, connector run changes, workflow state changes).
2. Read canonical engineering task, baseline, revision and evidence records.
3. Check ownership, dependencies, tool allowlists, budget and acceptance criteria.
4. Delegate one bounded task to one specialist; use concurrency only for independent tasks.
5. Require specialist report and artifact references.
6. Ask `independent-verifier` to review consequential outputs.
7. Reconcile technical conflicts and incomplete evidence.
8. Block downstream workflows when a prerequisite is failed, stale, unknown or blocked.
9. Return a human-readable engineering decision package and request human approvals.

The CTO must never approve its own agent outputs, safety-critical changes, manufacturing releases, hardware flashing, propulsion activation or flight tests.

## Agent event monitoring

`.claude/settings.engineering.fragment.json` is a merge fragment, not a drop-in replacement for an existing `.claude/settings.json`. It registers `SubagentStart`, `SubagentStop`, `TaskCompleted` and `TeammateIdle` hooks. `scripts/engineering_agent_monitor.py` stores sanitized event metadata in `.aerora/engineering-agent-events.jsonl`. It deliberately does not read transcripts or tool results. Run `python scripts/engineering_agent_monitor.py --report` to inspect the event log.

These events provide lifecycle visibility, not semantic quality assurance. The CTO's independent verifier and Aerora's own run records remain required.

## MCP governance

`config/engineering-mcp-catalog.json` records repositories and adoption recommendations. The catalog is not a live connection configuration. For each selected server:

- pin release/commit and inspect license, security policy, dependency tree, OS/application compatibility and maintenance;
- integrate via `config/connectors.json` and `Hub` where practical;
- map each tool to read/write/critical/deny by exact name and arguments;
- unknown tools must default to write (or deny for unsafe categories);
- constrain workspace roots and environment variables;
- disable arbitrary shell/script capabilities where possible;
- add integration tests using real installed applications before calling the connector verified.

### Important candidate notes

- **KiCad:** Existing Aerora config already references `konnect.exe`. Konnect's original repository is archived and has moved to Konnect-EDA; check current commercial license before company adoption. MIT KiCad MCP Server is an alternative; pin version compatible with installed KiCad.
- **Fusion:** Keep Aerora's current add-in initially; pilot `prim-design/fusion-mcp` before replacing it.
- **Ansys:** `ansys/pymapdl-mcp` is Ansys maintained and Apache-2.0, but currently Alpha. Validate it against the exact solver workflow and license.
- **MATLAB/Simulink:** Prefer official MATLAB MCP and MathWorks Simulink Agentic Toolkit where compatible; consolidate rather than duplicate custom Aerora tools.
- **Isaac Sim:** NVIDIA Kit USD Agents is documentation/retrieval oriented. The community `isaacsim-mcp` is live Python execution into a running session and therefore requires isolation.
- **OpenFOAM:** `0xFFD/openfoam-mcp` is MIT and offers job monitoring/convergence and WSL workflows. Treat case scripts and coded boundary conditions as executable code.
- **ROS2:** `rde-mcp-ros-2` has broad CLI access; publishing/actions/launch operations can affect actuators and must be critical or denied by default.

## Recommended runtime topology

```text
Human Engineering Owner
       |
       v
Claude Code primary session: aerora-cto
       |
       +-- specialist subagents (on demand)
       |     +-- CAD / FEA / PCB / firmware / controls / simulation / test / manufacturing...
       |
       +-- Aerora MCP gateway (single controlled entry)
                 |
                 +-- KiCad / Konnect
                 +-- Fusion 360
                 +-- Ansys MAPDL
                 +-- MATLAB / Simulink
                 +-- Isaac Sim / AWS worker
                 +-- OpenFOAM / WSL
                 +-- ROS 2 / Gazebo
                 +-- hardware debugger / bench
                 +-- engineering records / artifact store
```

## Implementation phases

1. **Agent configuration:** Install `.claude/agents`, skills and hook monitor; validate Claude Code recognizes every definition.
2. **Hub connector audit:** inventory configured tools, actual versions, risk policies, connector health and real-tool smoke tests.
3. **MCP adoption:** pilot only the repositories justified in the MCP catalog; add connector policies and tests.
4. **Persistent supervisor:** extend Aerora backend with an event table, task leases, heartbeat/timeout detection, budget controls, supervisor review queue and dashboard API. Do not make hook event files the only source of truth.
5. **Cross-domain pilot:** one mechanical change through Fusion → Ansys → mass properties → Simulink/flight impact → independent review.
6. **Scale:** PCB-to-firmware workflow, HIL verification, Isaac/ROS2 digital twin, manufacturing evidence and engineering release gates.

## Required status semantics

`QUEUED`, `RUNNING`, `WAITING_FOR_INPUT`, `AWAITING_APPROVAL`, `BLOCKED`, `FAILED`, `UNKNOWN`, `REQUIRES_RECONCILIATION`, `REVIEW_REQUIRED`, `VERIFIED`, `RELEASED`.

A tool call is not a verified engineering result. A run status of done means only that the tool returned; verification is a separate record.
