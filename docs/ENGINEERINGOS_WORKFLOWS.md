# EngineeringOS workflows

Two versioned EngineeringOS workflow templates now create persistent, revision-linked task DAGs. Launch requires each template's declared inputs and a baseline object. Tasks are assigned to manifest agents and carry tool allowlists, risk, outputs, verification, budget, timeout, approval and rollback fields. Dependency tasks start blocked until prerequisites are completed.

Backlog workflows:

1. Fusion design revision → Ansys analysis → mass/CG/inertia update → MATLAB/Simulink impact → independent verification.
2. KiCad revision → BOM/DFM evidence → firmware dependency impact → SIL/HIL evidence → independent verification.

An administrator can start ready, read-only tasks from the AI Agents page. The runner uses the existing Aerora Agents backend, enforces each task's connector and tool allowlist, caps model spend at the task budget and the configured Agents limit, and saves the specialist report as evidence. Tasks with write risk or required approvals remain blocked for the normal Hub approval path. A completed task requests independent review; downstream tasks stay blocked until that review is accepted.

The execution adapter does not install or certify external applications. A missing or disconnected connector is reported in the specialist prompt and the result must identify the missing evidence. CAD, solver, controls, firmware, PCB and HIL steps that require write access or physical systems are still gated; those adapters, licensed application sessions, and end-to-end evidence collection require site integration and verification. Configured connectors are never reported as live verification by themselves.
