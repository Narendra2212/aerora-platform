# EngineeringOS release readiness

| Capability | Status | Evidence |
|---|---|---|
| Engineering agent pack structure | Unit tested / structural check | Validator checks 51 agent definitions, 21 existing skill references, manifest parity, CTO-only spawning, static MCP names and valid JSON. |
| CTO-only specialist spawning | Implemented | `Agent` removed from 50 specialist frontmatter files; CTO retains it; verifier disallows it. CLI loading still unverified. |
| Persistent task/lease/event/review foundation | Implemented | Additive Store tables, app-lifecycle monitor, task lease/dependency/conflict checks, safe cancellation and human UNKNOWN reconciliation. |
| Evidence integrity | Implemented, partial | Review decisions validate existing Aerora evidence records and current SHA-256; no separate artifact lineage registry. |
| Agent registry | Implemented, runtime unverified | 51 prompt definitions plus six in-app roles; no live Claude Code agent session has verified execution. |
| Specialist identity boundary | Implemented; manual runtime setup required | Administrator-issued tokens are hashed, revocable and bound to one registry agent. Specialist task writes reject the shared CTO token. The CTO does not yet pass scoped tokens into spawned subagents. |
| Supervisor, workflow and API tests | Unit and API tested | Covers connector state in the overview and per-task event history; the CTO MCP wrappers for status/tasks/detail/events are statically validated and unit tested. |
| Workflow task DAG plans | Implemented; workflow execution not implemented | Two versioned templates create persistent plans; tool calls and agent delegation are not started. |
| Root full regression | Passed | `python -m pytest -q`: 121 passed in 158.47 seconds after the Phase B dashboard/API and read-only CTO MCP updates. |
| KiCad tests | Passed | CI command: 1 passed. |
| MATLAB tests | Passed | CI command: 114 passed. |
| Isaac Sim scene test | Skipped | 1 skipped because the real simulator environment is not available. |
| Independent supervisor process | Implemented; Windows logon task configured on this workstation | The standalone monitor has a per-user logon task with retry policy and a shared lock. Desktop and daemon each wait for lock ownership and can take over after the other exits. |
| Runtime MCP tool names and schema | Blocked / not verified | `claude mcp list` did not return a completed discovery result. |
| Real-tool integrations | Partially inventoried; not verified | KiCad CLI 10.0.6 is installed. MATLAB, Ansys, OpenFOAM, ROS 2 and Isaac Sim commands were absent from PATH; Fusion was listed as installed but not running. No Aerora MCP handshake, license check or project tool call was completed. |
| EngineeringOS dashboard | Implemented, partial | AI Agents page displays registry, workflow/review queues, an interactive keyboard-accessible dependency graph, task baselines/contracts, event history, attached evidence and live Hub connector states. |
| Cross-domain workflows | Planned, not executed | Durable task plans exist for both vertical workflows; no solver, model, PCB, firmware or HIL step has executed. |

This branch is an early foundation, not release ready. No connector, engineering analysis, fabrication output, hardware action or flight capability is certified by these changes.
