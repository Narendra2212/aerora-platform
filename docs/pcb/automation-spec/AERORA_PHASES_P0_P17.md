# AERORA_PHASES_P0_P17.md — Executable Phase Prompts

Source: the dependency-ordered repair plan produced in the P0 analysis session, expanded
into executable form. Every phase below is run through the `AERORA_AUTOMATION_AGENT.md`
state machine and the `AERORA_TASK_TEMPLATE.md` form. Numbers marked `[FACT]` are from the
pristine-baseline P0 review; **re-verify them live at phase entry.**

Classification key: **[E]** electrical · **[M]** mechanical · **[F]** manufacturing/DFM · **[C]** cosmetic

---

## Dependency graph

```
P0  Baseline freeze / backup                                    [process]
        │
P1  Schematic annotation: named power & signal rails            [E]
        │
        ├── P2  Power architecture & power-integrity review      [E]
        ├── P3  Stackup definition (6-layer)                     [E/M]
        │        └── P4  Design rules + net classes              [E/F]
        │
P5  GND / ground-plane strategy   (needs P2 + P3)               [E]
        │
P6  STM32 U1 placement lock       (needs P4)                    [E/M]
        │
        ├── P7  Connectors + Edge.Cuts + mounting holes          [M]
        │        └── P8  J7 USB-C vs J11 microSD collision       [M/E]
        ├── P9  Regulator placement + kill the 7 shorts          [E]
        ├── P10 Decoupling cap placement                         [E]
        └── P11 Crystal / clock-area placement                   [E]
                 │
P12 Critical-signal routing (USB, RF-SPI, IMU, SDIO, CAN, sense)[E]   (needs P5,P4,P8,P9,P10,P11)
        │
P13 Remaining routing + zone pour + via stitching               [E]
        │
P14 Library / footprint reconciliation  (start anytime; finish before P16)  [F]
P15 Silkscreen cleanup   (needs P6–P11 placement final)         [C]
        │
P16 DRC to zero (with justified waivers)                        [E/F]
        │
P17 JLCPCB DFM + fabrication verification                       [F]
```

Sibling phases (P2/P3, P7/P9/P10/P11) may run in any order, one at a time, each with its
own approval. P14 has no hard predecessor but must complete before P16.

---

## Global preconditions (every phase)

- Correct board open (`get_project_info`); prerequisites `COMPLETE`/`WAIVED`; valid
  checkpoint with matching SHA; phase-entry DRC snapshot captured this session.
- Editor state: **PCB phases** → pcbnew open, eeschema closed; **schematic phases (P1, and
  schematic edits in P2/P16)** → eeschema closed for the write, may reopen to view.
- After any live PCB edit, **save** before running `get_drc_violations` (it reads the file).
- Run DRC as a background task; retry once on 600 s timeout; else "DRC not obtained" → BLOCK.

---

# P0 — Baseline freeze
**Type:** process · **Prereqs:** none

### Objective
Establish the restorable rollback point and the authoritative "before" metrics for the
whole repair. The starting state is the **post-IC2-spot-fix checkpoint**
(`…\flight controller pcb — CHECKPOINT cut+sync\`), not the raw pristine folder.

### Allowed actions
`snapshot_project`; file-system copy of the project folder; read-only queries;
`save_project` **only** if the human first resolves the one unsaved via (§0 of context).

### Steps
1. PRECHECK: `open_project` / `get_project_info` → confirm the three file paths and that
   exactly one board is open. `get_installation_info` → confirm KiCad `10.0.6`,
   Konnect `0.11.1`.
2. Resolve the loose via: ask the human to either `Edit → Undo` the unrouted
   `add_via` on `LORA_NSS` @ (139.2, 114.13) in pcbnew, **or** explicitly accept it as the
   seed of the P12 LoRa route. Record the decision.
3. Confirm quiescence: 3 reads of `get_board_info` over ~15 s, identical.
4. Capture baseline metrics **live** this session:
   - `get_board_info`, `get_layer_list`, `get_component_list`, `get_nets_list`,
     `get_netclasses`, `get_design_rules`, `get_predefined_sizes`, `list_design_rules`
   - `get_drc_violations` (severity `info`, background) → full category breakdown
   - `score_placement`
   - `audit_manufacturing` (`fab_house: jlcpcb`)
   - schematic: `get_sheet_hierarchy`, `list_schematic_components`, `list_schematic_wires`,
     `list_schematic_labels`, `list_schematic_nets`
5. `snapshot_project` name `aerora_P0_baseline_<isodate>`.
6. File-system copy: `…\flight controller pcb — BASELINE P0 <isodate>\` containing all of
   `.kicad_pro/.kicad_pcb/.kicad_sch/.kicad_prl` + a `_metrics.json` with step-4 output.
7. `sha256sum` the three files; record in the run log.

### Verify after
- Snapshot listed by `snapshot_project` query / restore path exists.
- Folder copy present; SHA-256 of copy == SHA-256 of working files.
- `_metrics.json` archived. Baseline DRC total, placement score, DFM count recorded.

### Stop conditions
- On-disk files don't match expected revision (`version 20260206` pcb / `20260306` sch,
  generator `10.0`) or SHA differs from the checkpoint log → STOP, report, ask for Save-As
  from memory or a restore.
- DRC not obtained after retry → STOP (cannot baseline without it).

### Completion criteria
Restorable snapshot **and** redundant folder copy exist and are SHA-verified; all baseline
metrics captured live this session and archived; loose-via decision recorded.

---

# P1 — Schematic annotation: named rails
**Type:** [E], schematic-only · **Prereqs:** P0

### Why `[INFERENCE]`
Power-integrity audit, net classes, and safe plane splits are impossible while every rail
is an anonymous `Net-(…)`. `audit_decoupling`/`audit_power_rails` are blind (context §3).

### Editor state
**eeschema CLOSED** for every write. Reopen only to visually spot-check.

### Allowed actions
`add_power_symbol`, `add_schematic_net_label`, `add_global_label` (on **existing** wire
nodes only); read-only schematic + PCB queries. **Not** allowed: moving symbols, adding/
deleting wires, `update_pcb_from_schematic` (that is a separate, gated step below).

### Inspection
1. Build the real rail map from the **PCB** (authoritative connectivity):
   - For each regulator output pad and each IC VDD/VCC pad: `get_pad_position` +
     `query_traces`/`get_connected_items` to trace the copper network.
   - Enumerate distinct supply nodes: `VBAT` (raw / post-fuse), `+5V`/`VSYS` (U2 LMR38020,
     U6 TPS54302 outputs — **confirm 5 V vs 3.3 V from the net map**), `+3V3` (U3, U5
     AP7361C-33), `+3V3_A` (analog/sensor branch via FB1), `+1V8` (U12 AP2112-1.8),
     `VBUS` (J7), `VDDA` (U1). `U8-REGOUT` is the IMU's internal LDO — **do not rail it.**
   - Map every IC to its rail (3V3 / 1V8 / 5V) from PCB net membership.
2. For each rail, identify the exact schematic wire segment(s) to attach the label to
   (`get_schematic_component`, `get_schematic_pin_locations`, `list_schematic_wires`).

### Change
Add power symbols / global labels: `VBAT`, `+5V` (or `VSYS`), `+3V3`, `+3V3_A`, `+1V8`,
`VBUS`, `VDDA` — **onto existing wire nodes only**. Names, count and target nodes come from
the approved plan. No connectivity redraw.

### Sync to PCB (separate approval)
1. Dry-run first: ask the human to run **native** *Tools → Update PCB from Schematic* in
   pcbnew with **"Re-associate footprints by reference" only**, preview mode, and read the
   changelist back to you.
2. The changelist must show **only net *renames*** — zero net *membership* changes, zero
   footprint changes, zero deletions. If it shows any membership change → a label landed on
   the wrong segment → ROLLBACK schematic, re-inspect.
3. On a clean changelist, human applies it. Then verify (below).

### Verify after
- `list_schematic_nets` shows the named rails.
- `get_drc_violations` `schematic_parity == 0`.
- Zero `(net "")` copper (`query_traces` net filter empty).
- Board net count unchanged except for the renames (old `Net-(…)` names replaced 1:1).
- `audit_power_rails` / `audit_decoupling` re-run — now meaningful; capture the real gap list
  (feeds P2). Record it; do **not** act on it in P1.

### Stop conditions
Any membership change in the dry-run; parity ≠ 0 after sync; any `(net "")` copper; a rail
node is ambiguous (two candidate wires) → BLOCK with the specific node.

### Completion criteria
Every distinct supply rail carries a named label at its node; parity 0; PCB shows the
renamed nets with identical membership; power audits now return usable data.

---

# P2 — Power architecture & power-integrity review
**Type:** [E], analysis (findings list; changes executed in later phases) · **Prereqs:** P1

### Inspection
- **Battery path:** J1/J10 are `TestPoint_Pad_4.0x4.0mm` (1-pad) labelled "battery power
  input". `[HUMAN DECISION]` — is a 4 mm pad acceptable as primary battery entry, or does
  this need a real 2-pad/connector footprint? Check F1/F2 fuse values, copper width budget
  J1→bucks.
- **Regulators** `[DATASHEET REQUIRED]`: Vin range, max Iout, required Cin/Cout, soft-start,
  and 5 V vs 3.3 V for U2/U6 (cross-check the P1 net map).
- **U1 STM32H743 power pins** (`get_component_nets U1`): VCAP 48/73, VREF+ 20, VDDA 21,
  VBAT 6 — confirm on the PCB whether any cap footprint is wired to each. Baseline shows
  `unconnected-(U1-VCAP-Pad48/73)`, `unconnected-(U1-VREF+-Pad20)`, `unconnected-(U1-VSS-Pad10)` ×5. `[FACT]`
- **IC2 LoRa VCC:** is there ≥10 µF bulk local to the module for TX current pulses? `[DATASHEET REQUIRED]`
- **Reverse/OV protection:** D2/D3/D4 Schottky + TVS placement in the input path.

### Output (findings list — no mutation this phase)
Document, each tagged and each with a target phase:
- U1 VCAP×2 → 2.2 µF X7R to GND, each pin, < 3 mm — **mandatory** `[INFERENCE, STM32H7]` → P10.
- U1 VREF+ → VDDA + 100 nF/1 µF **if ADC used** `[HUMAN DECISION]` → P10/P12.
- U1 VDDA → ferrite (FB1) from +3V3 + 100 nF + 1 µF + 10 nF → P10.
- U1 VBAT → +3V3 or coin cell — verify not floating → P10.
- Per-VDD 100 nF (pins 11/27/50/75/100) + ≥1× 4.7 µF bulk → P10.
- U11 USBLC6 VBUS decoupling (audit-flagged; confirm) → P10.
- Bulk cap per rail at regulator output and rail far end → P10.

### Verify after
Re-run `audit_power_rails`/`audit_decoupling`; every remaining finding is either scheduled
to a phase or explicitly waived with a datasheet reference. No board change yet.

### Completion criteria
A reviewed, human-approved power-findings list exists; every genuine gap has a target phase;
every `[DATASHEET REQUIRED]`/`[HUMAN DECISION]` is resolved or explicitly deferred with owner.

---

# P3 — Stackup definition (6-layer)
**Type:** [E]/[M] · **Prereqs:** P1

### Inspection
- Confirm 6 layers vs 4 `[HUMAN DECISION]` (cost). For this density (LQFP-100 0.5 mm +
  QFN/LGA sensors + USB + RF + SDIO) 6 is justified `[INFERENCE]`.
- JLCPCB 6-layer stack options + dielectric heights (e.g. JLC06161H-3313) `[DATASHEET REQUIRED]`.
- Controlled-impedance signals: USB2.0 D± (90 Ω diff), RF feed IC2-ANT / J6 (50 Ω), CAN (optional).

### Change (`set_layer_constraints` / board setup)
Assign functions, e.g.:
`F.Cu` signal/components · `In1.Cu` **GND** · `In2.Cu` signal (high-speed) ·
`In3.Cu` **power planes** (+3V3 / +5V / +1V8 poured regions) · `In4.Cu` **GND** ·
`B.Cu` signal/components. Enter dielectric thicknesses from the chosen JLC stack.

### Verify after
Stackup saved; every copper layer has a defined function; impedance targets computed and
recorded (input to P4).

### Completion criteria
Human-approved stackup persisted in board setup; impedance target table recorded.

---

# P4 — Design rules & net classes  (must precede all routing)
**Type:** [E]/[F] · **Prereqs:** P3 (and P1 for rail names)

### Why `[FACT]`
Current: 1 net class (`Default` 0.2/0.2), `min_clearance`/`min_trace_width` = 0, no
predefined via sizes, no `.kicad_dru` rules. Baseline already has 35 `clearance` + 32
`copper_edge_clearance` errors partly from this.

### Inspection
- JLCPCB capability for the chosen layer count `[DATASHEET REQUIRED]` (6-layer typical:
  0.09–0.1 mm track/space, 0.3 mm via / 0.15 mm drill, 0.075 mm annular, ≥0.3 mm edge).
  Pick a conservative production target (e.g. 0.15/0.15 track/space, 0.45/0.25 via).
- Rail currents (from P2) → copper widths. Impedance targets (from P3) → USB geometry.
- Existing predefined sizes: track `[0, 0.5, 1.0]`, no vias `[FACT]`.

### Change (`set_design_rules`, `create_netclass`, `assign_net_to_class`, `set_predefined_sizes`)
| Net class | Members | Track | Clear | Via |
|---|---|---|---|---|
| Default | logic/GPIO | 0.15 | 0.15 | 0.45/0.25 |
| Power_3V3 | +3V3, +3V3_A, +1V8 | 0.4 | 0.15 | 0.6/0.3 |
| Power_HC | VBAT, +5V, buck SW loops | 0.8+ | 0.2 | 0.8/0.4 |
| USB_90 | J7 D+/D− | per P3 | 0.15 | matched |
| RF_50 | IC2-ANT, U.FL feed | per P3 | 0.2 | stitched |
| Sense | INA226 Kelvin, R8 shunt | 0.25 | 0.15 | — |
Set board `min_clearance`, `min_track`, `min_hole_to_hole`, `min_annular_ring`,
`min_edge_clearance`. Populate predefined track/via lists.
Values above are placeholders — the approved plan carries the final numbers from P2/P3.

### Verify after
`get_design_rules` / `get_netclasses` reflect the new classes; every board net is in exactly
one intended class (`assign_net_to_class` patterns leave `orphan_patterns: []`);
`list_design_rules` shows the intended custom rules (RF keepout, regulator via-keepout — the
latter is created in P9).
**DRC delta:** `clearance` / `copper_edge_clearance` counts may **rise** here (stricter
rules exposing existing marginal geometry) — that is expected and is worked off in P6–P13.
Record the new numbers as the P4-exit snapshot.

### Completion criteria
Human-approved rule set + net classes persisted; zero orphan patterns; predefined sizes
populated; P4-exit DRC snapshot recorded.

---

# P5 — GND topology & ground-plane strategy
**Type:** [E] — the single biggest electrical defect · **Prereqs:** P2, P3 (and P4 rules)

### Why `[FACT]+[INFERENCE]`
196 unconnected GND endpoints, **no copper pours anywhere**. Sensor/ADC/USB/switcher return
currents share thin traces. Disqualifying for a vibration/EMI-sensitive FC.

### Inspection
- Confirm zero existing zones (board zone query; DRC shows none).
- Classify GND pins: true GND vs analog-GND (U4 INA226 GND, U1 VSSA, sensor AGND).
  Decide **single unified plane** (recommended `[INFERENCE]`) vs local analog pour tied at
  one point `[HUMAN DECISION]`.
- Switcher return loops: locate U2/U6 Cin → SW node → Cout so the plane under them stays
  intact and the hot loop is small.
- RF: IC2 / J6 need continuous GND reference + antenna keep-out per module datasheet
  `[DATASHEET REQUIRED]`.

### Change (`add_zone` / `add_copper_pour` / `refill_zones` / `add_via` stitching)
- Solid GND pour on `In1.Cu` and `In4.Cu` (full board minus RF keep-out).
- GND pour on `F.Cu` and `B.Cu` in unused area.
- Via stitching: each IC GND/EP pad → plane; dense around U2/U6 loops and under IC2;
  perimeter ~λ/20 for RF.
- Tie U1 VSS ×5 and U14 EP to plane.

### Verify after
- GND ratsnest → near zero.
- `get_drc_violations`: no isolated-copper / `track_dangling` on GND; no thermal-relief
  starvation on high-current GND pads.
- Plane continuity: no necking < 0.5 mm under any high-speed or high-current path.
- Zones fully filled, no isolated islands.

### Stop conditions
Plane split cannot be resolved without the mechanical/RF datasheet; stitching would collide
with unplaced parts (P6–P11 not done for that region — pour now, re-stitch after).

### Completion criteria
GND poured on all four internal/outer layers per plan; stitched; GND unconnected count
reduced to plan target; no isolated copper; human-approved plane strategy documented.

---

# P6 — STM32 U1 placement lock
**Type:** [E]/[M] — anchor for everything downstream · **Prereqs:** P4

### Why `[FACT]`
`score_placement` 20/100 hard-fail, driven by U1 courtyard overlaps: FB1 2.768 mm²,
C10 2.314, C13 2.022, SW1 0.593, IC2 0.032 mm². `clearance` cluster U15 ×28 / U7 ×16
implies the sensor group crowds U1.

### Inspection
- U1 fan-out: 100-pin 0.5 mm QFP needs ~1.5–2 mm dog-bone ring on all four sides
  (via-in-pad is unavailable — 0.3 mm pad vs 0.45/0.25 min via).
- Which side gets decoupling (opposite side, under the power pins).
- Required proximity: Y1 to OSC pins (PH0/PH1); U8/U15 to their SPI pins; U11 to PA11/PA12;
  J11 to PC8–12/PD2.
- Enclosure/mounting envelope (needs P7 input) `[HUMAN DECISION]`.

### Change (`move_component` / `rotate_component`)
Set U1 final X/Y/rotation with a clean courtyard; nudge C10, C13, FB1, SW1 out of its
courtyard (they return in P10/P11); move IC2 toward the board edge (P7).

### Verify after
`score_placement`: zero courtyard overlaps involving U1; `check_clearance` around U1 clean;
U1 not inside any mounting-hole/connector keep-out. Placement score improved (record).

### Completion criteria
U1 position/rotation final and human-approved; no U1 courtyard overlap; downstream parts
displaced but not yet re-placed (logged as owed to P10/P11).

---

# P7 — Connectors + Edge.Cuts + mounting holes
**Type:** [M] — needs the enclosure/frame drawing · **Prereqs:** P6

### Why `[FACT]`
`score_placement` hard-fail: J6, J7, J4, J9 not fully inside Edge.Cuts. 32
`copper_edge_clearance` errors cluster on J7 (16) and IC2 (11). **No mounting holes exist.**

### Inspection `[HUMAN DECISION]` heavy
- Target board outline + size: is 50 × 50 mm right, or is the outline wrong? (object bbox
  is 45.95 × 47.1 mm.)
- Mechanical drawing: connector faces / edges, stack height, mounting-hole pattern +
  diameter (typ. 30.5 mm or 20 mm square, M2/M3), keep-outs.
- IC2 E22-900M22S is a castellated edge module — some edge proximity is intentional; get
  the required copper/GND antenna keep-out `[DATASHEET REQUIRED]`.
- J7 USB-C shell alignment to the enclosure wall.

### Change (`add_board_outline` edit / `move_component` / `add_mounting_hole`)
- Redraw/extend Edge.Cuts to contain J6/J7/J4/J9 with ≥0.3 mm copper-to-edge, **or** move
  those connectors inward — per the mechanical drawing.
- Add mounting holes at the specified pattern.
- Add an antenna keep-out zone for IC2 / J6.

### Verify after
`score_placement`: no "outside outline"; `get_drc_violations`: `copper_edge_clearance`
resolved except documented intentional RF edge; mounting holes present, not colliding with
courtyards/planes.

### Stop conditions
No mechanical drawing / hole pattern available → BLOCK (P7 cannot proceed on assumption).

### Completion criteria
Outline final; all connectors inside with edge clearance; mounting holes placed per spec;
antenna keep-out zoned; human-approved against the mechanical drawing.

---

# P8 — J7 USB-C vs J11 microSD collision
**Type:** [M]/[E], sub-phase of P7 · **Prereqs:** P7

### Why `[FACT]`
J7 (B.Cu, x≈149.25) and J11 (B.Cu, x≈147.0) physically overlap → `hole_clearance` 0.000 mm,
`solder_mask_bridge`, and 2 of the 7 shorts (`GND`↔`Net-(D1-A)`, `GND`↔`unconnected-(J11-CLK-Pad5)`,
both @ (148.2, 129.48)).

### Inspection
- True courtyards/outlines of both parts (also see P14 — both are `lib_footprint_mismatch`).
- Must microSD be edge-accessible (card slot)? `[HUMAN DECISION]` — if yes it dictates its
  edge; USB-C then moves.
- Board-area budget after P7.

### Change (`move_component`)
Relocate J11 (or J7) so courtyards clear with margin; if both must share an edge, space them
or move one to the opposite side. Re-check shell/slot openings against the enclosure.

### Verify after
No courtyard overlap J7/J11; `get_drc_violations`: the local `hole_clearance`,
`solder_mask_bridge`, and the GND/`D1-A`/`J11-CLK` shorts cleared; J11 `CLK` (pad 5) now has
a routable path to U1 (route itself is P12).

### Completion criteria
J7/J11 physically separated with margin; 2 shorts + local hole/mask errors gone;
human-approved; J11-CLK path reserved for P12.

---

# P9 — Regulator placement + eliminate the 7 copper shorts
**Type:** [E] · **Prereqs:** P6 (U1 locked), P4

### Why `[FACT]` — the 7 `shorting_items`
5 are foreign-net **vias punched through U3 (AP7361C SOT-223) B.Cu pads**:
`Net-(U1-PD0)`↔U3.1; `Net-(U1-PB12)`↔U3.2 (GND) ×2; `Net-(IC2-VCC)`/`Net-(U1-PC11)`↔U3.3;
plus Track `Net-(U1-PA4)`↔Via `Net-(U1-PA6)` @ (132.6, 124.789). Same vias cause the U3
`hole_clearance` (0.000 mm) and `solder_mask_bridge`. (The other 2 shorts are J7/J11 — P8.)

### Inspection
- For nets `U1-PD0`, `U1-PB12`, `U1-PC11`, `U1-PA4`, `U1-PA6`: `get_connected_items` +
  `query_traces` → find the offending track+via UUIDs and each net's intended destination.
  **Full connectivity-graph traversal before any cut** (Konnect can't resolve these auto-
  net names via `get_net_connectivity` — reconstruct from segments/vias).
- U3/U5/U2/U6 thermal-pad + Cin/Cout rules `[DATASHEET REQUIRED]`; `clearance` cluster
  U2 ×14 says the buck area is also tight.
- Confirm U3's rail from P1 labelling (pad-3 net is `Net-(IC2-VCC)` in baseline — verify
  U3 feeds the LoRa supply) `[ASSUMPTION → verify]`.

### Change
- Reposition U3 (and U5/U2/U6 as needed) with correct Cin/Cout + thermal copper.
- `delete_trace` the segments that pierce U3; the **vias** must be deleted by the human in
  pcbnew (no `delete_via`). Provide exact via coordinates/UUIDs.
- Re-route `U1-PD0/PB12/PC11/PA4/PA6` on inner signal layers **around** U3, multi-waypoint,
  each segment checked (no `route_pad_to_pad`).
- Add `.kicad_dru`: "no via under regulator courtyards / no foreign-net via within a
  regulator thermal pad" (`add_design_rule`).

### Verify after
`get_drc_violations`: all 7 `shorting_items` and the 5 `hole_clearance` gone (or exactly the
2 J7/J11 remain if P8 not yet done — declare which); U3-area `solder_mask_bridge` gone;
`find_shorted_nets` clean; regulator thermal-pad vias present; the 5 re-routed nets fully
connected (`get_connected_items`).

### Stop conditions
A re-route can't clear the regulator without violating clearance → hand that route to the
human's interactive router; a via can't be removed (human declines) → BLOCK.

### Completion criteria
Zero regulator-area shorts; via-keepout DRU active; U3/bucks placed with correct support
components; 5 nets re-routed and verified; human-approved.

---

# P10 — Decoupling capacitor placement
**Type:** [E] · **Prereqs:** P6, P9 (and the P2 findings list)

### Inspection
- Per-IC datasheet decoupling BOM `[DATASHEET REQUIRED]`: U1 (5×100 nF + 4.7 µF + 2×2.2 µF
  VCAP + VDDA/VREF network), U8, U15, U7, U10, U14, IC2 (+ TX bulk), U9, U11, U13/U16
  (VCCA+VCCB each), regulators.
- Which existing C1–C30 already serve which pin (PCB net membership post-P1) — reuse, don't
  duplicate.
- Space under U1 on B.Cu after P6/P9.

### Change
`move_component` existing caps to < 2–3 mm from their pin with a short plane via. Only where
P2 **proved** a gap: `add_schematic_component` + `place_component` for the missing parts
(VCAP×2, VREF+ network, VDDA ferrite network, USBLC6 VBUS, rail bulk). Schematic add first
(eeschema closed), then sync (native, clean changelist), then place + route the tight loop.

### Verify after
`audit_decoupling` (meaningful post-P1) → every power pin covered or explicitly waived;
`check_clearance` clean; no cap in U1 courtyard; each cap has a direct plane via;
`schematic_parity == 0`; new parts appear on both schematic and PCB with correct nets.

### Completion criteria
Every power pin decoupled per datasheet or waived with reason; added parts synced cleanly;
loops tight; human-approved.

---

# P11 — Crystal / clock-area placement
**Type:** [E] · **Prereqs:** P6

### Inspection
- Identify Y1 vs Y2: Y1 near U1 PH0/PH1 (HSE OSC_IN/OUT); is Y2 a 32.768 kHz LSE
  (PC14/PC15) or a reference for another IC? Baseline has `unconnected-(U1-PC14-Pad8)` but
  `Net-(U1-PC15)` netted — **verify LSE intent** `[HUMAN DECISION]` (may be intentional
  if no LSE is used).
- Load-cap values vs crystal CL + stray (CL = C1·C2/(C1+C2) + Cstray) `[DATASHEET REQUIRED]`.
- Keep-out: no U2/U6 SW nodes or high-dV/dt traces near the oscillator.

### Change
`move_component` each crystal to its OSC pins, load caps symmetric and close, tight ground
return, local GND guard ring/pour with stitching; move SW1 fully clear of U1 + clock area.

### Verify after
`score_placement`: no courtyard overlap in the clock area; clock loop area minimised; GND
guard continuous; local DRC clean.

### Completion criteria
Crystals + load caps placed per datasheet; guard ring stitched; SW1 relocated; LSE
question resolved (connect or schematic NC flag); human-approved.

---

# P12 — Critical-signal routing
**Type:** [E] · **Prereqs:** P5, P4, P8, P9, P10, P11

### Groups + rules
| Group | Nets | Rule |
|---|---|---|
| USB 2.0 | `J7-D+/-` → U11 → `U1-PA11/PA12` | 90 Ω diff, matched, one layer over solid GND, min vias, through USBLC6 |
| LoRa RF feed | `IC2-ANT` ↔ J6 U.FL | 50 Ω, stitched GND, no stubs |
| LoRa SPI + ctrl | `IC2-SCK/MOSI/MISO/NSS/BUSY/DIO1/TXEN/RXEN` ↔ U1 — **note `NSS`→`LORA_NSS` (U1 PC6), `TXEN`→`LORA_TXEN` (U1 PC7) already re-assigned; these two need routing** | short, away from U2/U6 switchers |
| IMU buses | U15 & U8 SPI/I2C ↔ U1 (via U13/U16) | short, guarded; SPI CLK away from analog |
| microSD SDIO | J11 `CLK/CMD/DAT0-3` ↔ U1 PC8-12/PD2 | length-similar 4-bit bus; **route J11-CLK (P8 opened the path)** |
| CAN | `U9-CANH/CANL` ↔ connector; `U9-STB` ↔ U1 | diff pair, 120 Ω term check |
| Current sense | R8 shunt ↔ U4 `Vin+/Vin-` | **Kelvin**, tight diff pair to shunt pads, no plane current in the sense path |
| Regulator FB | `U2-FB`, `U6-FB`, `U2-RT_SYNC` | short, away from SW node, local-GND referenced |

### Inspection (per group, before routing)
Endpoints + current state (`get_connected_items`, `query_traces`, `get_pad_position`);
impedance target (P3); reference-plane continuity along the intended path (P5). For each
route: pick the layer (In1/In3 are empty and preferred for the corridor near U1),
enumerate obstacle nets, define explicit waypoints, check each waypoint segment against
local copper.

### Change
`route_trace` multi-waypoint per group (**never** `route_pad_to_pad`); `route_differential_pair`
for USB/CAN. Vias placed clear of the QFP pin field and existing through-vias. Add
series/termination parts only via a schematic change first (P2/P1 must have called for them).
For the LoRa SPI corner into U1 PC6/PC7 (0.5 mm pitch, no via-in-pad): the last ~2 mm into
each pad is F.Cu threaded through the pin escape — if a scripted route risks clearance,
hand that segment to the human's interactive (push-and-shove) router.

### Verify after
`route_differential_pair` in-tolerance for USB/CAN; no reference-plane gap under any group
(`query_traces` + zone check); `get_drc_violations` clean for these nets (no new
`shorting_items`/`clearance`/`tracks_crossing`); `get_connected_items` shows full nets, no
critical-group ratsnest. **DRC envelope:** `unconnected_items` decreases by the number of
critical nets completed; **0 new errors of any other category** (unpredicted new error → ROLLBACK).

### Completion criteria
Every critical group routed to its rule and verified; `LORA_NSS`/`LORA_TXEN` and `J11-CLK`
connected; human-approved; checkpoint.

---

# P13 — Remaining routing + zone refill + stitching
**Type:** [E] · **Prereqs:** P12

### Inspection
Remaining ratsnest from `get_drc_violations` `unconnected_items` after P5–P12; the
`track_dangling` (baseline 19) + `via_dangling` (baseline 4: `Net-(D1-A)` ×2, `Net-(U13-A3)`,
`Net-(J8-Pin_5)`) list — half-finished routes to complete or delete.

### Change
Route the rest to assigned net classes; delete confirmed-stale dangling segments
(`delete_trace`; vias via human); `refill_zones`; final via-stitching pass.

### Verify after
`get_drc_violations` `unconnected_items` == 0 except explicitly-waived NC pads;
zero `track_dangling` / `via_dangling`; zones fully filled, no isolated islands;
`score_placement` ≥ target (aim 80).

### Completion criteria
Board fully routed; zones refilled; no dangling copper; human-approved; checkpoint.

---

# P14 — Library / footprint reconciliation
**Type:** [F] · **Prereqs:** none (finish before P16)

### Why `[FACT]`
4 `lib_footprint_mismatch` (J6, U10, J7, J11) + 1 missing (U4 `VSSOP-10_3x3mm_P0.5mm` not
in `Package_SO`) + 4 `unresolved_variable` `${REFERENCE}` on Fab layers + 1
`lib_footprint_issues`. A wrong USB-C / microSD footprint = unbuildable board.

### Inspection
For each ref: `get_footprint_info` / `list_library_footprints` to diff the board's embedded
footprint vs the current library version; check against the manufacturer drawing (pad size,
pitch, courtyard, paste, mechanical slots, shield pins) `[DATASHEET REQUIRED]`. Decide which
copy is authoritative — the board copy may have been deliberately corrected.

### Change
Where the library is right → `update_footprints_from_library` for that ref. Where the board
copy is right → keep + document, or push the corrected footprint into a project library
(`create_footprint` / `register_footprint_library`). Fix `${REFERENCE}` Fab text via
footprint fields (not raw edit). Resolve U4 by pointing at a valid VSSOP-10 or embedding a
verified one.

### Verify after
`get_drc_violations`: zero `lib_footprint_mismatch` / `lib_footprint_issues` /
`unresolved_variable`; `check_bom_health`; each connector footprint checked pad-by-pad vs
the datasheet drawing (record the check).

### Completion criteria
All footprint mismatches resolved and each decision documented; U4 footprint valid; Fab
text resolved; human-approved.

---

# P15 — Silkscreen cleanup
**Type:** [C] (minor [F]: silk on pads) · **Prereqs:** P6–P11 (placement final)

### Why `[FACT]`
103 `silk_over_copper` + 64 `silk_overlap` + 6 `silk_edge_clearance` + 1 `text_height`
(RT1 ref 0.394 mm < 0.8 mm min).

### Change
Auto-then-manual reposition of reference designators off pads and out of courtyards; bump
RT1 (and any other sub-spec text) to ≥ 0.8 mm / ≥ 0.15 mm stroke; clip silk off exposed
copper and ≥ 0.15 mm from the edge; keep polarity / pin-1 marks.

### Verify after
`get_drc_violations`: silk categories at zero or documented-acceptable; `audit_manufacturing`
silk findings cleared; visual check via `export_svg` front + back.

### Completion criteria
Silk DRC clean or every remaining item justified; pin-1/polarity marks intact; human-approved.

---

# P16 — DRC to zero, with justified waivers
**Type:** [E]/[F] · **Prereqs:** P5–P15

### Change
`get_drc_violations` at `severity: info`; categorise every remaining item **fix** vs
**waive-with-reason**. Fix all real items. For intentional unconnected pins add
**schematic no-connect flags** (`add_no_connect` / `batch_add_no_connect`) — do **not** waive
by disabling a rule.

Intentional-NC vs genuine-defect tables: see `AERORA_PROJECT_CONTEXT.md` §5. Cross-check the
STM32 GPIO NC list against the Aerora feature list `[HUMAN DECISION]` before flagging each.

### Verify after
`get_drc_violations` → **`error == 0`**; every remaining `warning` has a written
justification; `validate_for_manufacturing` passes the DRC gate; `schematic_parity == 0`.

### Completion criteria
Zero DRC errors; waiver log complete; NC pins flagged in the schematic; human sign-off on
the waiver list.

---

# P17 — JLCPCB DFM & fabrication verification
**Type:** [F] · **Prereqs:** P16

### Inspection
`audit_manufacturing` (baseline 7: dual-side assembly + R9/C1 0.93, R16/D4 0.79, U8/C5 0.69,
U13/R6 0.28, J5/R21 0.87, R37/C27 0.75 mm); `check_bom_health`; every part needs an LCSC
number + assembly rotation/position; back-side SMT cost (44 back parts).

### Change
Open the tight spacings to ≥ 0.5 mm courtyard gap (some may be acceptable per JLC 0402
rules — check, don't blindly move); confirm the stackup is a real JLC 6-layer option; set
the impedance-controlled note; finalise the assembly-side split (consider consolidating to
cut back-side SMT charges if it doesn't harm layout) `[HUMAN DECISION]`.

### Verify after
`audit_manufacturing` clean or every item documented; `validate_for_manufacturing` → READY;
`estimate_cost` reviewed; `export_gerber` / `export_position_file` /
`export_manufacturing_package`; **re-run DRC on the exported set** (`get_drc_violations` in
`pcb_export` context) → 0 errors.

### Completion criteria
`validate_for_manufacturing` READY; manufacturing package exported and DRC-clean;
cost reviewed; **human fabrication-release approval** (the final gate).

---

## Effort ranking (what dominates) `[INFERENCE from P0]`

| Rank | Problem | Phase |
|---|---|---|
| 1 | Schematic has no named rails → power integrity un-analysable | P1 |
| 2 | No copper pours; 196 GND endpoints unconnected | P5 |
| 3 | 7 real shorts + hole/mask errors (vias under U3, J7/J11 clash) | P8, P9 |
| 4 | Placement hard-fail: U1 courtyard overlaps, 4 connectors outside outline, no mounting holes | P6, P7 |
| 5 | U1 VCAP/VREF+/VSS and microSD CLK genuinely unconnected | P2, P8, P16 |
| 6 | Design rules unset, one net class | P4 |
| 7 | 4 footprint mismatches incl. USB-C, microSD, INA226 missing | P14 |
| 8 | 167 silk violations | P15 |
