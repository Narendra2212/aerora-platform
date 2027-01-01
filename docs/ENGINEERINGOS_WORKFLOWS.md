# EngineeringOS workflows

Two versioned EngineeringOS workflow templates now create persistent, revision-linked task DAGs. Launch requires each template's declared inputs and a baseline object. Tasks are assigned to manifest agents and carry tool allowlists, risk, outputs, verification, budget, timeout, approval and rollback fields. Dependency tasks start blocked until prerequisites are completed.

Backlog workflows:

1. Fusion design revision → Ansys analysis → mass/CG/inertia update → MATLAB/Simulink impact → independent verification.
2. KiCad revision → BOM/DFM evidence → firmware dependency impact → SIL/HIL evidence → independent verification.

The templates are planning infrastructure only. They do not invoke external applications, connectors, hardware or flight operations. Each workflow still needs its execution adapter, real-tool integration coverage and a dashboard for input collection and blocked reasons. A missing external application must produce a blocked state. No mocked or configured-only connector is to be reported as live verification.
