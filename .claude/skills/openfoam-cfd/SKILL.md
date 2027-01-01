---
name: openfoam-cfd
description: Run reproducible CFD workflows through OpenFOAM MCP
---

# OpenFOAM workflow

1. Verify OpenFOAM version, case workspace, geometry hash and solver availability.
2. Define domain, boundary conditions, fluid properties, turbulence/physical models and operating point from approved requirements.
3. Generate mesh and inspect checkMesh metrics.
4. Record discretization, time-step/solver controls and initial conditions.
5. Execute as a tracked background job.
6. Monitor residuals, Courant number, mass conservation and convergence.
7. Post-process force/pressure/flow outputs; check sensitivity to mesh and model assumptions.
8. Store case, logs, fields and plots with hashes.
9. Flag unvalidated or non-converged runs as INSUFFICIENT_EVIDENCE.
