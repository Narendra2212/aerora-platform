# EngineeringOS release readiness

| Capability | Status | Evidence |
|---|---|---|
| Engineering agent pack structure | Unit tested / structural check | Validator checks 51 agent definitions, 21 existing skill references, manifest parity, CTO-only spawning, static MCP names and valid JSON. |
| CTO-only specialist spawning | Implemented | `Agent` removed from 50 specialist frontmatter files; CTO retains it; verifier disallows it. CLI loading still unverified. |
| Persistent task/lease/event/review foundation | Implemented | Additive Store tables, app-lifecycle monitor, task lease/dependency/conflict checks, safe cancellation and human UNKNOWN reconciliation. |
| Evidence integrity | Implemented, partial | Review decisions validate existing Aerora evidence records and current SHA-256; no separate artifact lineage registry. |
| Agent registry | Implemented, runtime unverified | 51 prompt definitions plus six in-app roles; no live Claude Code agent session has verified execution. |
| Supervisor, workflow and API tests | Unit and API tested | Included in the root suite; it covers leases, event deduplication, evidence hashes, workflow DAG generation, registry, cancellation, reconciliation and API workflow routes. |
| Workflow task DAG plans | Implemented; workflow execution not implemented | Two versioned templates create persistent plans; tool calls and agent delegation are not started. |
| Root full regression | Passed | `python -m pytest -q`: 118 passed. |
| KiCad tests | Passed | CI command: 1 passed. |
| MATLAB tests | Passed | CI command: 114 passed. |
| Isaac Sim scene test | Skipped | 1 skipped because the real simulator environment is not available. |
| Always-on independent supervisor | Not implemented | The monitor runs inside Aerora's process and stops when Aerora closes; there is no independent daemon. |
| Runtime MCP tool names and schema | Blocked / not verified | `claude mcp list` did not return a completed discovery result. |
| Real-tool integrations | Blocked / not verified | No local tool/application health checks performed. |
| EngineeringOS dashboard | Implemented, partial | AI Agents page displays registry, task/review/workflow queues and possible duplicate tasks; no dependency graph, connector health or artifact drill-down. |
| Cross-domain workflows | Planned, not executed | Durable task plans exist for both vertical workflows; no solver, model, PCB, firmware or HIL step has executed. |

This branch is an early foundation, not release ready. No connector, engineering analysis, fabrication output, hardware action or flight capability is certified by these changes.
