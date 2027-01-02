# EngineeringOS implementation status

## Current checkpoint

Phase A and the first supervisor foundation are in progress on `codex/engineeringos-phase-a`, based on revision `1ae6596de19c777ed7812c3346aa3b868851eb30`. The source audit is recorded in [ENGINEERINGOS_BASELINE_AUDIT.md](ENGINEERINGOS_BASELINE_AUDIT.md).

| Workstream | Status | Evidence |
|---|---|---|
| Baseline source audit | Implemented | Audit document created from the local checkout and source inspection. |
| Agent pack integration | Implemented | 51 agents, 21 skills, manifest, catalog, architecture doc and monitor copied into the branch. |
| Agent pack structural validation | Passed | Validator now checks manifest/file parity, all skill references, CTO-only spawning and static MCP names against Aerora's server source. It reports 51 agents, 21 skills and valid JSON. |
| Claude Code CLI tool/frontmatter validation | Blocked / not verified | CLI discovery and live `mcp__aerora__...` names have not been checked. |
| Durable task, lease, event and review foundation | Implemented; targeted tests passed | Additive SQLite tables and `EngineeringSupervisor`; evidence is checked against Store hashes; monitor loop starts/stops with Aerora; cancellation and UNKNOWN reconciliation are recorded. See [ENGINEERINGOS_SUPERVISOR.md](ENGINEERINGOS_SUPERVISOR.md). |
| Agent registry | Implemented; runtime unverified | 51 manifest entries and six in-app roles exposed through API; prompt definitions are not reported as executable runtime agents. |
| Workflow task plans | Implemented; execution blocked/unimplemented | Two revision-linked templates create durable task DAGs after required inputs are supplied. They do not run connectors or specialists. |
| Independent EngineeringOS monitor | Implemented; Windows logon task configured on this workstation | The standalone daemon and desktop monitor use cross-process database locking and take over when the other exits. The logon task has restart retries. |
| API and AI Agents page | Implemented, partial | The UI shows an interactive, keyboard-accessible dependency graph that opens task evidence details, plus connector state and workflow/review queues. It remains an orchestration view; it does not execute tasks. |
| CTO MCP visibility into durable tasks | Implemented, runtime unverified | Added read-only status, task list, task detail and task event tools backed by Aerora's authenticated API. Live MCP discovery remains unverified. |
| Specialist task identity and lifecycle MCP | Implemented, session runtime unverified | Admin-issued agent-bound tokens gate task claim, heartbeat, lifecycle event and evidence tools. Automatic scoped-token provisioning for CTO-spawned subagents is still missing. |
| Real connector/application validation | Blocked / not verified | Local installations, licenses and credentials not inspected. |
| Root full regression | Passed | `python -m pytest -q`: 121 passed in 157.39 seconds after the interactive dependency graph dashboard update. |
| Build | Not run | A Windows desktop installer build was not attempted. |

No task is marked verified without evidence. The audit document describes source presence, not product readiness.
