---
name: engineering-change-impact
description: Assess downstream engineering impact of a CAD, PCB, firmware, model, material or parameter change
---

# Engineering change impact

1. Freeze and identify the source baseline and proposed revision.
2. Compare artifacts and extract changed parameters/interfaces.
3. Traverse traceability links: requirements, CAD, PCB, wiring, BOM, mass/CG, firmware, Simulink, simulation, tests, manufacturing and certification evidence.
4. Mark affected, potentially affected and unaffected artifacts with rationale.
5. Build dependent verification tasks in topological order.
6. Block any release while required downstream evidence is stale or missing.
