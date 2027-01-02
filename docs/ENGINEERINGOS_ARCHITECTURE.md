# EngineeringOS architecture

EngineeringOS is part of Aerora. It adds no second agent engine, database, tool gateway or approval system.

```text
People ── AI agents page ── Aerora API ──┬── EngineeringSupervisor   tasks, events, leases, reviews, workflows
                                         │     ├── Monitor           findings, timeline, report, Claude Code hook log
                                         │     ├── Artifacts         revisions, lineage, what is out of date
                                         │     └── Governance        open requirements, release gates, connector state
                                         ├── Execution ── Agents     starts the existing Claude agent loop for a task
                                         ├── Hub                     the only way to an engineering tool; approvals
                                         └── Store                   one SQLite file with the audit chain

Claude Code session ── aerora MCP server ── the same Aerora API, with a token that makes it one agent
aerora-supervisor (separate program) ── the same database; it watches and reconciles, and starts nothing
```

| File in `src/aerora` | Responsibility |
|---|---|
| `engineeringos.py` | Task contract, states, dependencies, leases, events, reviews, workflows, tokens, the monitor loop |
| `engineering_execution.py` | Starts the CTO, a specialist or the verifier through `Agents`; limits; pause for approval and resume; recovery |
| `engineering_monitor.py` | The checks that produce findings; timeline; operations report; hook log |
| `engineering_artifacts.py` | Artifact types, revisions, checksums, lineage, impact |
| `engineering_governance.py` | Requirement conflicts, release gates, connector health |
| `engineeringos_daemon.py` | `aerora-supervisor`, the separate monitor |
| `web/engineering.js` | The dashboard on the AI agents page |

Configuration: `config/engineering-agents.json`, `engineering-workflows.json`, `engineering-gates.json`, `connectors.json`.

## Design decisions

- **One writer for task states.** All moves go through one table of allowed moves. A move, its event and its audit entry are one transaction.
- **The Hub decides about tools.** It asks the supervisor whether a task allows the call, then applies its own policy and approvals.
- **Two ways to run an agent.** Aerora's own agents are started by Aerora. A Claude Code session is started by a person with that agent's token.
- **Automatic starts are off at first.** Until a person turns them on, people start each agent themselves.
- **Limits of monitoring.** Nothing is monitored while both Aerora and `aerora-supervisor` are stopped. The page then says that the supervisor is not running.

## Database changes

Migrations only add. New tables: `engineering_agent_events`, `engineering_findings`, `engineering_artifacts`, `engineering_artifact_inputs`, `engineering_sources`, `engineering_connector_health`, `engineering_releases`, `engineering_requirement_resolutions`. New columns go into the existing task, event, workflow and run tables (`COLUMNS` in `store.py`). The old task state `completed` becomes `verified`, because it could only be reached through a verified review. `test_an_old_database_is_upgraded_and_keeps_its_records` covers this. An older Aerora version does not know the new states, so back up the database before you go back to one.
