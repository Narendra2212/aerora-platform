# EngineeringOS task and event model

## Task contract

An EngineeringOS task records its ID, objective, accountable agent, requesting agent, human owner, baseline revisions, dependencies, status, revision, lease owner/expiry, heartbeat and timestamps. Its `contract` JSON requires inputs, assumptions, acceptance criteria, verification method, output requirements, tool allowlist, risk, budget, timeout, approval requirements and rollback plan.

Task states are `queued`, `leased`, `running`, `cancel_requested`, `review_required`, `blocked`, `completed`, `failed`, `unknown` and `cancelled`. A task cannot be claimed by an agent other than its accountable agent, and dependency tasks must be completed. A successful independent review requires evidence references that resolve to Aerora evidence records whose files still match their recorded SHA-256 hashes.

## Events

Events use a caller-provided stable `event_id`; the primary key makes repeated delivery idempotent. Supported types are `started`, `progress`, `tool_requested`, `tool_completed`, `completed`, `failed`, `idle`, `timeout`, `review_requested`, `review_completed` and `cancelled`. Payloads and event timestamps are stored as JSON/text. Event identity and task association are audited.

The current event store does not yet normalize connector run IDs, external artifact IDs or event sequence numbers. Late events do not overwrite terminal, unknown or cancellation-requested task states; they are retained for reconciliation. Source revisions are captured in task/workflow baselines but are not automatically compared to every upstream engineering record.

## Review

Evidence must be explicitly attached to a task. The attachment stores the evidence record ID, current SHA-256, role and actor in `engineering_task_evidence`. Review decisions require each reference to be attached to that task and the source file to still match its stored checksum.

Reviews are assigned to a reviewer different from the accountable agent. Only the assigned reviewer can decide. A `verified` decision requires evidence references that pass current checksum checks and moves the task to `completed`. A `rejected` or `insufficient_evidence` result cannot mark the task complete. No supervisor or CTO self-approval path is provided.

Workflow runs snapshot a template ID/revision, exact baseline, supplied inputs and generated task IDs. Dependencies are expanded to task IDs in topological template order. The two current templates create plans only; they do not run solvers, CAD, firmware or test tools.
