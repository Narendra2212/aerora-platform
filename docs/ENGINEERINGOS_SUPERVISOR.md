# EngineeringOS supervisor foundation

## Current implementation

`aerora.engineeringos.EngineeringSupervisor` is composed by `Services` and uses the existing `Store` SQLite database and audit chain. Its responsibility is durable orchestration state; `Agents` remains the current LLM executor and `Hub` remains the only connector execution and approval gateway.

The additive schema contains `engineering_tasks`, `engineering_events`, `engineering_reviews`, `engineering_workflows` and `engineering_task_evidence`. Existing user records and runs are not rewritten. Startup schema application uses the store's existing `CREATE TABLE IF NOT EXISTS` pattern.

Implemented operations:

- Create a task with an accountable agent, requesting agent, human owner, baseline, dependencies and the required task contract fields.
- Claim a task for its accountable agent with a bounded lease and renew the lease with a heartbeat.
- Block claims while dependencies are incomplete; expired active leases become `unknown` through an explicit timeout event.
- Ingest lifecycle events with stable event IDs and idempotent duplicate handling.
- Validate evidence references against Aerora evidence records and current file checksums before accepting a verified review.
- Detect duplicate objectives on the same baseline; block/unblock downstream tasks as dependencies change.
- Request safe cancellation and reconcile an `unknown` outcome with a human decision and evidence.
- Persist and launch versioned task DAGs from two engineering workflow templates.
- Run a monitor loop inside Aerora's application lifecycle; persist its heartbeat and state and alert on expired leases or dependency blocks.
- Run the monitor as a separate process with `aerora-supervisor --workspace <repository>`. It uses the same Aerora database as the desktop app, and an OS file lock ensures only one monitor ticks that database at a time. The desktop monitor waits in standby and takes over if the standalone process exits.
- Expose read-only CTO MCP tools for EngineeringOS status, task lists, individual tasks and per-task event history. These call Aerora's authenticated API; they do not grant a specialist identity or mutation capability.
- Let an Aerora administrator issue and revoke high-entropy, agent-bound tokens. Tokens are stored as hashes, their identity cannot be overridden by `X-Agent`, and the shared CTO token cannot claim specialist tasks.
- Expose specialist MCP tools for task claim, heartbeat, lifecycle events and evidence attachment. Each write requires the specialist's own issued token and is checked against task ownership.
- Show the agent registry, workflow runs, task dependency links, review queue, attached evidence, event history and current Hub connector states in the existing AI Agents page.

The standalone monitor can outlive the desktop app when launched as a separate process. Production auto-start and restart policy still need to be configured in the host's service manager. Person-issued tokens provide a safe identity boundary for manually launched specialist sessions, but the CTO's `Agent` subagent launch does not provision or pass those tokens. Workflow launch creates task plans but does not invoke specialist agents or connectors. Agent/model budget accounting, connector mutation reconciliation, and automated worker delegation remain outstanding. Evidence hashes are checked against current Aerora evidence records; there is no separate artifact registry or revision lineage model yet.

For a local run, install the project and start `aerora-supervisor --workspace <repository>`. On Windows, `scripts/install_engineeringos_supervisor_task.ps1` registers a per-user logon task with retries; `scripts/uninstall_engineeringos_supervisor_task.ps1` removes it. The daemon stays in standby if Aerora already owns the lock and takes over when the desktop app exits.

An administrator can issue a scoped token from AI Agents. The raw token is displayed once. Pass it as `AERORA_TOKEN` when launching that agent's Claude Code session; the shared `.mcp.json` configuration then uses the bound identity. Never put the token in Git, task text or audit notes. Revoke it from AI Agents if it is lost. Task mutation tools reject the shared CTO token.

## API

All routes use the existing API authentication and audit model:

| Method and route | Purpose |
|---|---|
| `GET /api/engineeringos` | Task counts, tasks, recent events, queued reviews and current Hub connector states. |
| `GET /api/engineeringos/tasks` | List tasks. |
| `POST /api/engineeringos/tasks` | Create a contract-bearing task. |
| `GET /api/engineeringos/tasks/{task_id}` | Read one task. |
| `POST /api/engineeringos/tasks/{task_id}/lease` | Claim or heartbeat a lease. |
| `POST /api/engineeringos/tasks/{task_id}/events` | Ingest an idempotent lifecycle event. |
| `GET /api/engineeringos/tasks/{task_id}/events` | Read the persisted event history for one task. |
| `POST /api/engineeringos/tasks/{task_id}/evidence` | Attach a current Aerora evidence record and its hash to a task. |
| `POST /api/engineeringos/tasks/{task_id}/cancel` | Cancel queued work or request safe cancellation of active work. |
| `POST /api/engineeringos/tasks/{task_id}/reconcile` | Human reconciliation of an `unknown` outcome. |
| `GET /api/engineeringos/reviews` | List reviews, optionally by status. |
| `POST /api/engineeringos/reviews` | Assign an independent reviewer. |
| `POST /api/engineeringos/reviews/{review_id}/decide` | Assigned reviewer records a review result. |
| `GET /api/engineeringos/agents` | Read the 51-definition manifest and six in-app runtime roles, without claiming prompt definitions are runtime-verified. |
| `GET /api/engineeringos/agents/tokens` | Administrator-only list of specialist token IDs and status; token secrets are never returned. |
| `POST /api/engineeringos/agents/{agent}/token` | Administrator-only one-time issue of an agent-bound specialist token. |
| `DELETE /api/engineeringos/agents/tokens/{token_id}` | Administrator-only token revocation. |
| `GET /api/engineeringos/workflow-templates` | Read the two versioned workflow templates. |
| `GET, POST /api/engineeringos/workflows` | List workflow runs or instantiate a dependency task plan from supplied inputs and baseline. |
| `GET /api/engineeringos/workflows/{workflow_id}` | Read one workflow run. |

These records do not approve Hub calls or release engineering artifacts. Existing human approvals remain separate.
