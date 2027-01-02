# EngineeringOS baseline audit

> This is the state **before** the implementation, kept as a record. See [implementation status](ENGINEERINGOS_IMPLEMENTATION_STATUS.md) for today.

## Second audit, 2027-01-02, revision `cb11724`

126 tests passed. These defects of the first supervisor were shown with a script, and are fixed:

1. Asking for a review moved an `unknown` task on, without reconciliation.
2. A rejected review could be decided again.
3. A `started` event went past unfinished dependencies.
4. A task over its budget went back into the queue.
5. The same agent could claim a task twice.
6. An event ID that another task had used was dropped without a message.
7. The `X-Agent` header could claim to be a specialist and verify work.
8. A dead monitor was still shown as running.

**Audit date:** 2027-01-01
**Repository:** `Narendra2212/aerora-platform`
**Audited revision:** `1ae6596de19c777ed7812c3346aa3b868851eb30` (`main`, shallow checkout)
**Working branch:** `codex/engineeringos-phase-a`

## Scope and evidence

This is a source and configuration audit of the checked out repository and supplied EngineeringOS pack. The local Aerora applications and engineering installations were not available to this audit, so configured connectors are not treated as live or verified. No external MCP server was started and no aircraft, board, CAD, firmware or other approved design was changed.

The repository contains a Python 3.11+ Starlette/SQLite application, an MCP agent server, six built-in Claude agent roles, a Hub for connector policy and execution, plus CAD, PCB, MATLAB, simulation, firmware, bench and manufacturing related code. The CI workflow runs the core test suite and separate KiCad, MATLAB and Isaac scene tests on some platforms.

## Capability findings

| Capability | Baseline status | Evidence / limits |
|---|---|---|
| Record model and engineering task records | Implemented | `src/aerora/kinds.py` has task records and a `blocked_by` field; `Store` persists records and links in SQLite. This is not a canonical delegated-task contract or dependency DAG. |
| Existing agent runtime | Implemented | `Agents` runs six configured roles in persistent `agent_runs`, with usage budgeting and resume flow. No CTO supervisor or 51-role runtime registry exists. |
| Tool governance | Implemented, partial for EngineeringOS | `Hub` discovers tool schemas, classifies calls, writes run records, requires human approvals for writes/critical operations and recovers interrupted `running` calls as `unknown`. Integration-specific policy correctness and live availability remain unverified. |
| Approval and audit | Implemented | Human-only approval paths, SQLite audit chain and connector run records are present. The EngineeringOS event/artifact provenance contract is absent. |
| API and UI | Implemented, missing EngineeringOS views | Existing `/api/agents` and AI Agents page support current agent jobs. No EngineeringOS dashboard, DAG, supervisor control or review/verification queue was found. |
| Persistent supervisor | Not implemented | No `EngineeringSupervisor` service, lifecycle, task leases, heartbeats, scheduling or periodic monitoring loop was found. Existing `Services.start/stop` provides an integration point. |
| Event ingestion and reconciliation | Partial | Hub records connector runs, and startup recovers running calls to `unknown`. Agent run states exist. There is no normalized, deduplicated cross-agent lifecycle event store or reconciliation interface. |
| Artifact and evidence | Partial | Evidence records store paths, hashes and size; record links and audit records exist. No task-scoped artifact provenance/revision model or evidence-required delegated completion gate exists. |
| Independent verification | Not implemented as supervisor workflow | The supplied pack defines an independent-verifier prompt, but the six-role runtime does not assign independent verification automatically. |
| Connector availability / real application integration | Configured, unverified | Connector definitions include enabled and disabled tools for KiCad, Fusion, MATLAB/Simulink, simulation/AWS, suppliers, Ansys, OpenFOAM and debugger. No local installations or credentials were checked. |
| Cross-domain workflows | Partial / unverified | Existing workflows cover individual Aerora operations such as board repair, firmware regression, simulation and CAD. The requested Fusion→Ansys→mass/CG→MATLAB and KiCad→BOM/DFM→firmware→SIL/HIL workflows are not established as persistent, evidence-gated workflows. |
| Agent pack | Installed, pack validation passed | 51 frontmatter files and 21 skills are present. Pack validation checks basic frontmatter and JSON shape, not current Claude Code CLI discovery, tool identifiers or runtime compatibility. |

## Authority and safety boundary

The current code already uses separate UI and agent authentication, keeps approvals human-only, and routes connector calls through `Hub`. EngineeringOS must preserve these boundaries. Existing configured critical actions include manufacturing exports, CAD code execution/deletion, MATLAB evaluation, GPU worker lifecycle, debugger writes/flashing and other operations. Unknown tools are classified by the Hub policy rather than promoted to reads. Actual policy coverage needs connector-by-connector tests.

The EngineeringOS CTO must remain a recommendation and orchestration layer. It cannot become an approver for its own tool calls or results, waive safety gates, release fabrication, flash hardware, arm propulsion or authorize flight.

## Exact implementation backlog

1. **Pack integration and runtime validation:** preserve the six in-app roles; merge engineering Claude definitions and skills; verify frontmatter and tool names using an installed Claude Code version; configure a single Aerora gateway; ensure only the CTO can spawn specialists.
2. **Canonical model:** add versioned engineering tasks, owners, requesters, human owner, baseline revisions, inputs/units/assumptions, dependencies, acceptance/verification criteria, expected outputs, cost/time limits, approvals and rollback/reconciliation details.
3. **Persistence and events:** add supervisor runs, heartbeats, task leases, deduplicated ordered events, task/artifact/evidence references, connector executions and budget state using additive SQLite migrations.
4. **Supervisor service:** implement safe lifecycle, restart recovery, lease expiry, duplicate/conflict checks, stale evidence detection, dependency blocking, budgets, cancellation and UNKNOWN reconciliation; compose through `Services` without duplicating agent execution.
5. **Authority integration:** connect task and supervisor mutations to the existing `Store`, actor/authentication model, `Hub` guards, approval queue and tamper-evident audit. Reject self-review and any route that skips Hub policy.
6. **API and UI:** expose task, event, artifact, review, verification, workflow and connector health data in existing API conventions; add real data views in the existing AI Agents page and operational alerts.
7. **Connector governance:** inspect exact tools and schemas at runtime; classify all mutating/unknown actions conservatively; record versions, license review, workspace constraints and rollback. Pilot candidates only behind Hub.
8. **Vertical workflows:** implement the mechanical-analysis-controls and PCB-firmware-test workflows with revision checks, required evidence and independent verification. Missing external tools must yield blocked states.
9. **Tests and recovery:** add unit, integration and restart/timeout/deduplication tests; label fake MCP tests simulated; run existing regression and supported build/static checks; record exact commands and outcomes.
10. **Documentation and readiness:** document models, migrations, APIs, UI, security, deployment, connector state, test evidence, limitations and a readiness matrix with statuses tied to observed evidence.

## Local verification limits

The repository-wide test suite and real-tool connectivity checks have not yet been run in this audit step. Claude Code CLI availability, MCP discovery and all local application/license installations remain unverified. Do not interpret configuration or a passing pack validator as runtime proof.
