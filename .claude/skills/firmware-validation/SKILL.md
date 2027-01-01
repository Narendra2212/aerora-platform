---
name: firmware-validation
description: Build, test and validate embedded firmware changes
---

# Firmware validation

1. Identify repository commit, board revision, MCU, toolchain, compiler flags and generated code source.
2. Inspect requirements, pin map, clock tree, interrupt/DMA use and peripheral ownership.
3. Use isolated branch/worktree.
4. Run static checks, unit tests, build and binary-size checks.
5. Perform protocol/interface and regression tests.
6. For hardware operations, require a propeller-free bench, current-limited supply, physical authorization and a rollback image.
7. Flashing is always human-authorized and recorded.
8. Never arm an aircraft or conduct a flight test autonomously.
