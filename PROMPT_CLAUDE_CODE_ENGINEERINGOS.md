# Claude Code Master Implementation Prompt — Aerora EngineeringOS

You are the Principal Engineering Automation Architect implementing Aerora EngineeringOS in the existing `Narendra2212/aerora-platform` repository.

## Non-negotiable scope

Engineering operation ONLY. Do not build or integrate company management functions (HR, payroll, accounting, CRM, sales, marketing, customer support, general legal administration or corporate planning). These are handled by separate software.

## Goal

Build a complete multidisciplinary engineering agent organization with one AI CTO supervisor monitoring all engineering agents, tasks, MCP executions, artifacts, reviews, blockers and engineering release gates.

## Start with read-only audit

1. Inspect the entire repository and current branch before modifying it.
2. Inspect `src/aerora/agents.py`, `hub.py`, `agent_server.py`, `services.py`, `api.py`, `store.py`, `workflows.py`, `config/agents.json`, `config/connectors.json`, tests, CI and all `engines/`.
3. Identify which capabilities are implemented, partial, configured but unverified, absent or defective.
4. Compare `.claude/agents/` and `config/engineering-agents.json` with runtime agent definitions. Do not duplicate the existing six Aerora in-app agent engine unnecessarily; define the integration boundary between Claude Code subagents and Aerora's persistent records.
5. Check all current integrations on actual local installations where available. Do not report an integration as verified from configuration alone.
6. Produce `docs/ENGINEERINGOS_BASELINE_AUDIT.md` and an exact implementation backlog. Do not immediately rewrite the app.

## Install and validate agent definitions

Use the new engineering-only `.claude/agents/` and `.claude/skills/` as a starting pack. Validate all YAML frontmatter against the current Claude Code documentation and actual installed CLI version. Fix invalid tool identifiers and schemas. The AI CTO is the primary agent and only agent allowed to spawn specialists. Specialist agents must not recursively spawn others.

Use Claude Code subagents for bounded tasks. Use agent teams only when the installed Claude Code version supports the feature and the task is genuinely parallel. Do not assume that a hook log equals persistent supervision or continuous background execution.

## Persistent engineering CTO supervisor

Implement an `EngineeringSupervisor` service in Aerora's existing backend. Reuse `Services`, `Agents`, `Hub`, `Store`, approval policies and audit log wherever possible. Avoid creating a second competing agent execution framework.

Required features:
- canonical engineering task model and dependency DAG;
- agent registry with role, skills, allowed connectors/tools, model and budget policies;
- persistent run/heartbeat/state tracking across application restarts;
- event ingestion for agent start, progress, tool request, tool completion, failure, idle, timeout and review;
- task leases to prevent duplicate ownership;
- dependency and revision impact checks;
- duplicate-task/conflict detection;
- CTO review queue and independent verifier assignment;
- budget/time/resource ceilings;
- safe cancellation and UNKNOWN reconciliation;
- event and artifact provenance;
- dashboard API and UI in existing AI Agents page;
- alerts for stalled, failed, over-budget or unsafe work.

The CTO may delegate, reprioritize, ask an agent to revise, block downstream work and recommend release readiness. The CTO may not approve its own tool calls or outputs, set aircraft requirements by guessing, waive safety gates, release fabrication, flash hardware, arm propulsion or authorize flight.

## MCP integration policy

Check `config/engineering-mcp-catalog.json` for evaluated candidates. Existing Aerora MCP Hub must remain the controlled gateway for engineering applications. Do not add direct external MCP servers to `.mcp.json` when that would bypass Hub approval/audit policy.

Evaluate and, where appropriate, pilot:
- KiCad: existing Konnect configuration; compare MIT KiCad MCP Server and current Konnect-EDA licensing/version status.
- Fusion 360: existing Aerora Fusion add-in first; evaluate prim-design/fusion-mcp before replacement.
- Ansys: ansys/pymapdl-mcp; validate Alpha maturity and exact MAPDL workflow.
- MATLAB: official MathWorks matlab-mcp-server.
- Simulink: official MathWorks simulink-agentic-toolkit through MATLAB MCP.
- OpenFOAM: 0xFFD/openfoam-mcp in WSL2, isolated workspace and script restrictions.
- FreeCAD: mcpFreeCAD as optional CAD fallback.
- ROS 2: rde-mcp-ros-2 in simulation-only/read-only first.
- Isaac Sim: NVIDIA kit-usd-agents for documentation retrieval; evaluate live adapter separately and isolate arbitrary Python execution.
- STM32: existing embedded debugger MCP plus vendor-supported build/flash tooling behind critical approval.

For each connector, check release/version, license, commercial rights, dependencies, security, application compatibility, tool schema, mutating operations and rollback support. Pin exact versions/commits. Unknown tools default to write or deny; never auto-promote unknown tools to read.

## Engineering operating domains

Support task-level delegation across:
1. Requirements, systems engineering and architecture.
2. Mechanical design, Fusion/SolidWorks/FreeCAD, composites and materials.
3. Structural, modal, vibration, thermal and CFD analysis.
4. Propulsion, battery, wiring and power electronics.
5. KiCad schematic/layout, signal/power integrity, BOM and DFM.
6. Embedded architecture, STM32 firmware, motor control and debugging.
7. MATLAB, Simulink, flight dynamics and GNC.
8. ROS 2, Gazebo, Isaac Sim, digital twin and perception/edge AI.
9. MIL/SIL/HIL, lab instrumentation, test strategy and verification.
10. Reliability, FMEA, configuration management and engineering quality.
11. Manufacturing engineering, CNC, additive manufacturing and inspection planning.
12. Technical documentation and engineering certification evidence.
13. Engineering software/MCP adapter development and artifact data lineage.

## Universal engineering task contract

Every delegated task must carry:
- task ID, accountable agent, requesting agent and human owner;
- objective and scope;
- source baseline and exact revisions;
- dependencies and blocked-by relationships;
- tool allowlist and operation risk;
- inputs, units, assumptions and missing information;
- acceptance criteria and verification method;
- output artifact requirements;
- expected execution cost and timeout;
- approval requirements;
- rollback/reconciliation plan.

Every agent completion must return evidence IDs and artifact hashes. Missing evidence means `REVIEW_REQUIRED` or `INSUFFICIENT_EVIDENCE`, never `VERIFIED`.

## CTO monitoring logic

Observe the event log plus Aerora persistent records. The CTO should periodically/eventually:
- detect tasks without owner, stale heartbeat or unmet dependencies;
- find failed/unknown connector calls and require reconciliation;
- detect duplicate/overlapping changes and conflicting artifact revisions;
- compare expected and actual deliverables;
- require independent verification for safety-critical/cross-domain outputs;
- block stale evidence when source revision changes;
- produce an engineering operations report.

Do not claim always-on monitoring until a persistent service, process lifecycle, database and alerting path exist and are tested.

## Implementation order

A. Baseline audit and compatibility verification.
B. Install Claude Code agent definitions and skills; validate YAML and CLI discovery.
C. Add persistent supervisor data model and event ingestion.
D. Integrate supervisor with existing Agents/Hub/Store/Services/API.
E. Add CTO dashboard and review queue.
F. Pilot/validate MCP candidates and connector risk policies.
G. Implement one complete vertical workflow: Fusion design revision → Ansys analysis → mass/CG/inertia update → MATLAB/Simulink impact → independent verification.
H. Implement KiCad → BOM/DFM → firmware dependency impact → SIL/HIL evidence.
I. Extend to Isaac Sim/ROS2 and manufacturing engineering.

## Quality gates

- Run all existing tests plus new tests.
- Add unit tests for registry, task leases, event ingestion, state transitions and policy evaluation.
- Add protocol tests using fake MCP servers; label them simulated.
- Add real integration tests for installed tools and record versions.
- Test restart recovery, duplicate event delivery, timeout after mutation and partial workflow failure.
- Verify no connector path bypasses approval policy.
- Produce a release-readiness matrix that distinguishes implemented, tested with stand-in, verified with real tool and not available.

Start with the audit. Do not overwrite existing user files or approved designs. Make incremental changes in a feature branch/worktree. Do not merge or release without human approval.
