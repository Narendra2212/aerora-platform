# AERORA_ENGINEERING_GATES.md — Safety & Engineering Gates

Gates are the checkpoints the automation agent (`AERORA_AUTOMATION_AGENT.md`) must pass to
move between states. A gate that does not pass routes to **ROLLBACK** or **BLOCKED** — never
to "proceed anyway".

Baseline reference (pristine, from P0) `[FACT]`:
`DRC total 406` = `error 204` + `warning 202`; `design_rule_violations 294`;
`unconnected_items 112`; `schematic_parity 0`; placement `score 20 / hard_fail`; DFM 7.

---

## Gate index

| Gate | Name | Fires in state | On fail |
|---|---|---|---|
| **G0** | Precondition / prerequisite gate | S1 PRECHECK | BLOCKED |
| **G1** | Human phase-approval gate | S4 AWAIT_APPROVAL | stay blocked until "yes" |
| **G2** | Postcondition verification gate | S6 VERIFY | ROLLBACK → BLOCKED |
| **G3** | DRC delta gate | S6 VERIFY | ROLLBACK → BLOCKED |
| **G4** | DFM delta gate | S6 VERIFY | ROLLBACK → BLOCKED |
| **G5** | Parity / net-less / scope gate | S6 VERIFY (and after every mutating step in S5) | ROLLBACK → BLOCKED |
| **G6** | Checkpoint-integrity gate | S9 CHECKPOINT | do not mark phase COMPLETE; retry checkpoint |
| **G7** | Fabrication-release gate | end of P17 | stay blocked until human release |

---

## G0 — Precondition / prerequisite gate  (S1)

All must be **TRUE** (each from a live tool call this session):

1. `get_project_info` / `open_project`: exactly one board open, path ==
   `C:\Users\aa\Downloads\flight controller pcb-20260831T073657Z-1-001\flight controller pcb\flight controller pcb.kicad_pcb`.
2. `get_installation_info`: KiCad CLI `10.0.6`, Konnect `0.11.1`.
3. On-disk file format markers match: `.kicad_pcb` `version 20260206`, `.kicad_sch`
   `version 20260306`, generator `10.0`. (`Bash head`/`stat`.)
4. Every prerequisite phase for the phase about to start is `COMPLETE` or `WAIVED (reason,
   human)` in the run log.
5. A checkpoint exists whose recorded SHA-256 (all three files) matches a fresh `sha256sum`
   **or** the working files are that checkpoint unchanged.
6. Editor state matches the phase requirement:
   - PCB-editing phase → pcbnew **open** with this board; eeschema **closed** if the phase
     also writes the schematic.
   - Schematic-writing phase (P1; schematic parts in P2/P10/P16) → eeschema **closed** for
     the write window.
7. Phase-entry DRC snapshot captured this session (`get_drc_violations severity: info`,
   full category breakdown) — this is the reference for G3, **not** the P0 baseline.
8. No stale `~*.lck` in the project folder (or a documented reason).
9. Permission mode = prompt/default.

**Fail → BLOCKED.** Report which item failed and the tool output proving it.

---

## G1 — Human phase-approval gate  (S4)

Passes only when **all** are true:

1. The full plan is posted: change set (per-object tool + args + before → after + class),
   verification plan, rollback plan, predicted DRC/DFM/score delta.
2. Zero open `ASSUMPTION` lines in the plan. Every one has been converted to `FACT` (by
   inspection) or escalated as `DATASHEET REQUIRED` / `HUMAN DECISION` and answered.
3. Every `HUMAN DECISION` in the phase has a recorded answer.
4. Every `DATASHEET REQUIRED` value used in the plan has a recorded source or a human-
   supplied value.
5. The human has replied **"yes"** (or equivalent explicit approval) to **this** phase in
   **this** session. Approval of any earlier phase does not count.

Scope-expansion sub-gate: if, during S5, execution needs a tool/scope not in the phase's
declared allowed-actions list → return to G1 with the specific new action, its necessity,
and its risk.

---

## G2 — Postcondition verification gate  (S6)

Every "Verify after" item in the phase block (`AERORA_PHASES_P0_P17.md`) returns its
expected result, each from a live tool call this session. Record a table:

| Check | Tool call | Expected | Actual | Pass? |

**Any single FAIL → the whole gate fails → ROLLBACK.**
"Not obtained" counts as FAIL (you cannot verify what you cannot read).

---

## G3 — DRC delta gate  (S6)

1. Save the board (if a live PCB edit was made). Confirm save (mtime/size change, or
   `get_project_info` last-modified advance).
2. `get_drc_violations` (`severity: info`, **background task**). On 600 s timeout: ensure
   only pcbnew holds the board, clear stray locks, retry **once**. Still failing →
   "DRC not obtained" → gate FAILS → BLOCKED (not rollback — the edit may be fine, but it
   cannot be certified).
3. Compute the per-category delta vs the **phase-entry** snapshot (G0 item 7).
4. Compare to the phase's allowed envelope:

| Phase | Allowed DRC delta (per category, vs phase entry) |
|---|---|
| P0 | none — measurement only |
| P1 | `unconnected_items` ±0; **net renames only**; `schematic_parity` 0; 0 `(net "")`; all other categories ±0 |
| P2 | none — analysis only, no board change |
| P3 | none — board-setup only (stackup); DRC unchanged |
| P4 | `clearance` and `copper_edge_clearance` **may rise** (stricter rules expose existing marginal geometry); **no new** `shorting_items` / `hole_clearance` / `solder_mask_bridge`; record new numbers as P4-exit reference |
| P5 | `unconnected_items` **large decrease** (GND ratsnest collapses); `track_dangling`/isolated-copper on GND → 0; **no new** `shorting_items` / `clearance` / `copper_edge_clearance` |
| P6 | `courtyards_overlap` involving U1 → 0; `clearance` cluster near U1 decreasing; **no new** shorts |
| P7 | `copper_edge_clearance` **large decrease** (J7/J4/J6/J9); **no new** shorts / hole / mask |
| P8 | `hole_clearance` −(J7/J11 items); `solder_mask_bridge` −(J7/J11); `shorting_items` −2 (`GND`↔`D1-A`, `GND`↔`J11-CLK`); **no new** anything |
| P9 | `shorting_items` −5 (U3 vias) [−7 total if P8 already done]; `hole_clearance` −(U3 items); `solder_mask_bridge` −(U3 items); the 5 re-routed nets: 0 new `clearance`/`tracks_crossing` |
| P10 | `unconnected_items` decrease (VCAP/VREF+/VDDA/VBUS now connected); `schematic_parity` 0; added parts present both sides; **no new** shorts / clearance |
| P11 | `courtyards_overlap` in clock area → 0; **no new** shorts |
| P12 | `unconnected_items` decrease by # critical nets completed; **0 new** `shorting_items` / `clearance` / `copper_edge_clearance` / `hole_clearance` / `solder_mask_bridge` / `tracks_crossing`. Mid-phase `track_dangling` rise allowed; must end ≤ entry |
| P13 | `unconnected_items` → 0 (except flagged NC); `track_dangling`/`via_dangling` → 0; **0 new** shorts / clearance |
| P14 | `lib_footprint_mismatch` → 0; `lib_footprint_issues` → 0; `unresolved_variable` → 0; **0 new** of anything else |
| P15 | `silk_over_copper` / `silk_overlap` / `silk_edge_clearance` / `text_height` → 0 or justified; **0 new** copper/electrical errors |
| P16 | `error` → **0**; every `warning` justified; NC pins carry schematic no-connect flags |
| P17 | export-set DRC `error` → 0; `validate_for_manufacturing` READY |

5. **Hard rule regardless of phase:** any *new* error in `shorting_items`, `clearance`,
   `copper_edge_clearance`, `hole_clearance`, `solder_mask_bridge`, or `tracks_crossing`
   that the phase plan did **not** explicitly predict → **automatic ROLLBACK**.
6. Direction rule: a phase's DRC total may not exceed its phase-entry total at checkpoint
   time, except P4 (documented rise) — and even there, no new shorts/hole/mask.

---

## G4 — DFM delta gate  (S6)

`audit_manufacturing` (`fab_house: jlcpcb`).
- **No new DFM error** (severity error).
- New DFM **warnings** only if the phase plan predicted them (e.g. P7 moving a connector
  might transiently tighten one spacing — must be predicted and justified).
- Phases P15/P17 must **reduce** DFM findings toward zero.
- `check_bom_health` regressions (new missing LCSC / rotation) → FAIL.

---

## G5 — Parity / net-less / scope gate  (after every mutating step in S5, and in S6)

All must hold:
1. `schematic_parity == 0` (from `get_drc_violations`). A phase that deliberately breaks
   parity mid-work (rare) must restore it before checkpoint and must have declared this in
   the plan.
2. **Zero `(net "")` copper.** Check with `query_traces` (empty net filter) or the DRC
   `courtyards`/`net` inspection. Any orphaned track/via → immediate ROLLBACK.
3. **Scoped net membership unchanged.** The only pads whose net changed are the ones named
   in the phase plan. Verify by re-reading each touched net's pad list and comparing to the
   phase-entry list.
4. No component reference/value changed unless the phase plan named it.
5. Component count unchanged unless the phase plan added/removed parts (P10, P16 NC flags
   are schematic symbols, not board parts).

---

## G6 — Checkpoint-integrity gate  (S9)

A phase is **not** `COMPLETE` until:
1. `snapshot_project` succeeded (name `aerora_P<nn>_<slug>_<isodate>`).
2. Folder copy made: `…\flight controller pcb — CHECKPOINT P<nn> <slug>\` with all four
   files (`.kicad_pro/.kicad_pcb/.kicad_sch/.kicad_prl`).
3. `sha256sum` of the working files == `sha256sum` of the copy; both recorded in the run log.
4. Run-log line appended:
   `P<nn> COMPLETE | DRC <total> (err <n>/warn <n>) Δ<delta> | score <n> | DFM <n> | ckpt <id> | <isodate>`.
5. Phase-status table updated (`PENDING`→`COMPLETE`); downstream phases whose prerequisites
   are now all met marked `READY`.

Fail → keep the phase `IN_PROGRESS`, retry the checkpoint; do not start the next phase.

---

## G7 — Fabrication-release gate  (end of P17)

Passes only with **all**:
1. `get_drc_violations` on the working board: `error == 0`.
2. `get_drc_violations` on the **exported** Gerber/drill set (`pcb_export` context):
   `error == 0`.
3. `validate_for_manufacturing` → READY.
4. `audit_manufacturing` clean, or every remaining finding has a written, human-accepted
   justification.
5. `score_placement` verdict is not `hard_fail` (target `score >= 80`).
6. Every genuine-defect item from `AERORA_PROJECT_CONTEXT.md` §5 is resolved (connected) or
   explicitly waived by the human with reason.
7. Every intentional-NC pin carries a schematic no-connect flag (not a rule-disable).
8. `check_bom_health`: every part has an LCSC number + assembly rotation/position, or is on
   a documented DNP list.
9. `estimate_cost` reviewed by the human.
10. **Explicit human "release to fab" statement in this session.**

No automatic pass. The agent presents the evidence for 1–9 and waits for 10.

---

## Rollback requirements (apply to G2/G3/G4/G5 failures)

1. The agent must **never** attempt to "fix forward" a failed verification. Rollback first,
   diagnose second.
2. Rollback target = the **most recent checkpoint that passed G6** (normally the previous
   phase's checkpoint; within a phase with sub-checkpoints, the last sub-checkpoint).
3. Canonical procedure (`AERORA_AUTOMATION_AGENT.md` §9): announce → human closes all KiCad
   → clear `~*.lck` → file-copy checkpoint over working files → `sha256sum` ×3 verify →
   human reopens required editor → read-back sanity check (net count + one known trace
   count) before any further action.
4. After a rollback, the phase returns to **S2 INSPECT** (re-inspect from the restored
   state) — not straight back to EXECUTE.
5. Log every rollback: trigger, tool output, what was restored, SHA after restore.

---

## Approval requirements (summary — full list in `AERORA_AUTOMATION_AGENT.md` §10)

| Requires explicit human approval | Gate |
|---|---|
| Entering EXECUTE for any phase | G1 |
| Any action outside the phase's allowed-actions list | G1 (scope sub-gate) |
| Any `HUMAN DECISION` (board size, mounting pattern, LSE use, ADC use, layer count, assembly split, J1/J10 battery entry) | G1 precondition |
| Deleting a via/track/part the agent did not create this phase | destructive-cleanup approval |
| Restoring files because on-disk revision is wrong | baseline-integrity approval |
| Releasing the manufacturing package as final | G7 |

---

## DRC/DFM acceptance criteria — one-line summary per milestone

| Milestone | Criterion |
|---|---|
| After P1 | parity 0; renames only; 0 `(net "")` |
| After P4 | rules + 6 net classes set; 0 orphan patterns; no new shorts |
| After P5 | GND ratsnest ≈ 0; no isolated GND copper |
| After P8+P9 | **all 7 `shorting_items` gone**; U3/J7-J11 hole+mask errors gone |
| After P11 | `score_placement` verdict ≠ `hard_fail` |
| After P13 | `unconnected_items` = 0 except flagged NC; 0 dangling copper; zones filled |
| After P14 | 0 `lib_footprint_mismatch`/`issues`/`unresolved_variable` |
| After P15 | silk DRC 0 or justified |
| After P16 | **DRC `error` = 0**; warnings all justified; NC pins flagged |
| After P17 | `validate_for_manufacturing` READY; export-set DRC `error` = 0; human release |
