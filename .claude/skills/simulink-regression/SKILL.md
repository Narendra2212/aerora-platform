---
name: simulink-regression
description: Update and validate Simulink models with versioned regression evidence
---

# Simulink workflow

1. Identify model checksum, MATLAB/Simulink version, toolboxes, data dictionaries and referenced models.
2. Snapshot the source and work only on a copy.
3. Inspect solver, sample times, signal logging, model callbacks, variants and code generation options.
4. Write exact modification plan and expected effects.
5. Mutate only after approval; read back every change.
6. Run model update/compile, MIL scenarios and defined fault-injection tests.
7. Check logged signals against approved limits. Missing limits are BLOCKED, not passed.
8. Compare against baseline regression and store outputs/logs.
9. Code generation requires all defined gates and a separate approval.
