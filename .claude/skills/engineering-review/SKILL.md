---
name: engineering-review
description: Conduct an evidence-based independent engineering review
---

# Independent engineering review

1. Identify the exact claim and the authoring agent.
2. Retrieve source artifacts and raw logs rather than relying on the summary.
3. Confirm revision identity, hash, units, configuration, tool/solver version and test setup.
4. Check assumptions, boundary conditions, solver convergence, sensitivity, measurement calibration and acceptance criteria.
5. Reproduce critical calculations where feasible.
6. Return PASS, FAIL or INSUFFICIENT_EVIDENCE with findings, severity and evidence links.
7. Never approve or sign the work; return the result to CTO/human owner.
