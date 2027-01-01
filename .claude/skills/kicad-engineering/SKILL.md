---
name: kicad-engineering
description: Inspect and modify KiCad schematics and PCB designs through the approved MCP connector
---

# KiCad controlled workflow

1. Verify KiCad version, project path, board/schematic active state, connector identity and file hashes.
2. Inspect ERC/DRC, netlist, stackup, constraints, library references, BOM and mechanical interface.
3. Plan one phase at a time with exact operations, predicted DRC delta and rollback checkpoint.
4. Obtain phase approval before mutation.
5. Work on a copy; use Konnect/KiCad MCP tools through the Aerora Hub.
6. Re-read affected objects after each mutation.
7. Run ERC/DRC and connectivity checks; compare deltas to phase entry.
8. Snapshot and hash all outputs.
9. Fabrication release always requires an explicit human decision.
