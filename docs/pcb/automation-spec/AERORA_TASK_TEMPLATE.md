# AERORA_TASK_TEMPLATE.md — Reusable PCB Engineering Task Prompt

Copy this whole block for every task (a phase, or a sub-task within a phase). Fill every
field. An empty field is a blocker — resolve it before the task starts. Keep the completed
copy in the run log.

The template encodes the `AERORA_AUTOMATION_AGENT.md` state machine as a fill-in-the-blank
form. Field names map to states: **PRECHECK → S1**, **INSPECTION → S2**, **PLAN → S3**,
**APPROVAL → S4**, **EXECUTION → S5**, **VERIFICATION → S6/G2–G5**, **CHECKPOINT → S9**.

---

```
################################################################################
# AERORA TASK
################################################################################

TASK ID .............. <e.g. P09 or P09.3>
PARENT PHASE ......... <P0..P17>
TITLE ............... <one line>
DATE / SESSION ...... <iso date> / <session id>
CLASSIFICATION ...... [ ] electrical  [ ] mechanical  [ ] manufacturing  [ ] cosmetic  [ ] process
REVERSIBILITY ....... [ ] trivially reversible (Undo / no save)
                      [ ] reversible via checkpoint restore
                      [ ] hard to reverse — extra scrutiny + explicit call-out

--------------------------------------------------------------------------------
1. OBJECTIVE
--------------------------------------------------------------------------------
WHY REQUIRED (evidence-tagged):
  - <FACT/INFERENCE: the observed defect or requirement, with the tool call that shows it>
DEFINITION OF DONE (one sentence, testable):
  - <…>
NON-GOALS (explicitly out of scope for this task):
  - <…>

--------------------------------------------------------------------------------
2. PRECHECK  (Gate G0 — all must be TRUE before proceeding)
--------------------------------------------------------------------------------
[ ] Correct board open: get_project_info / open_project → path ==
    C:\Users\aa\Downloads\...\flight controller pcb.kicad_pcb
[ ] Prerequisite phases COMPLETE/WAIVED: <list each + status>
[ ] Valid checkpoint exists, SHA matches run log: <checkpoint id + SHA prefix>
[ ] Editor state correct for this task:
       pcbnew  : <open | closed>   (PCB tools need OPEN; kicad-cli DRC needs the file SAVED)
       eeschema: <open | closed>   (schematic writes need eeschema CLOSED)
[ ] Phase-entry DRC snapshot captured this session: total=<n>, err=<n>, warn=<n>,
    by-category=<…>, schematic_parity=<n>
[ ] No stale ~*.lck in project folder (or documented reason)
[ ] Permission mode = prompt/default (human sees every mutation prompt)

--------------------------------------------------------------------------------
3. INSPECTION  (S2 — READ ONLY. No add_/move_/route_/delete_/set_/update_/refill_/save_)
--------------------------------------------------------------------------------
TOOL CALLS TO RUN (list exact tools + args):
  - <tool> <args>            → purpose: <…>
  - ...
FACT TABLE TO PRODUCE:
  | Object | Property | Value | Tool call |
  |--------|----------|-------|-----------|
CROSS-CHECKS (internal consistency):
  - <e.g. footprint count from A == from B>
INSPECTION EXIT CRITERIA:
  [ ] Every object the plan will touch has been read this session
  [ ] Membership / geometry / net of each touched object is FACT (not ASSUMPTION)
  [ ] For copper cuts: full connectivity graph traversed, min cut-set identified
  [ ] Any NC pin checked against the intentional-NC table AND the Aerora feature list
IF INSPECTION IS INCONCLUSIVE → STATE why → BLOCKED (do not proceed on assumption).

--------------------------------------------------------------------------------
4. PLAN  (S3 — the exact diff)
--------------------------------------------------------------------------------
ALLOWED ACTIONS FOR THIS TASK (whitelist — nothing else may be called in EXECUTION):
  - <tool name> — <scope limit, e.g. "only nets LORA_NSS, LORA_TXEN">
FORBIDDEN ACTIONS (call out the tempting-but-wrong ones):
  - route_pad_to_pad ; blind update_pcb_from_schematic retry ; rule-disable ; <task-specific>
CHANGE SET (one row per object; every row tagged):
  | # | Object (UUID/ref/pad) | Tool + args | Before | After | Class |
  |---|-----------------------|-------------|--------|-------|-------|
STEP ORDER + RATIONALE (smallest reversible increments; cuts before syncs; etc.):
  1. <…>
PREDICTED DRC DELTA (per category, vs phase-entry snapshot):
  <e.g. unconnected_items -2 ; all other categories +0 ; parity 0>
PREDICTED DFM / SCORE DELTA:
  <…>
ASSUMPTIONS STILL OPEN (must be empty to pass Gate G1):
  - <… → escalate as DATASHEET REQUIRED / HUMAN DECISION>

--------------------------------------------------------------------------------
5. VERIFICATION PLAN  (write BEFORE executing)
--------------------------------------------------------------------------------
POSTCONDITIONS (each = a live tool call + expected result):
  | Check | Tool call | Expected | 
  |-------|-----------|----------|
GATE G3 (DRC): run get_drc_violations (background, retry once). Envelope:
  <exact allowed delta; any unpredicted new error in shorting_items/clearance/
   copper_edge_clearance/hole_clearance/solder_mask_bridge/tracks_crossing → ROLLBACK>
GATE G4 (DFM): audit_manufacturing jlcpcb — no new error; warnings only if predicted.
GATE G5 (parity/net-less): schematic_parity==0 ; zero (net "") copper ; scoped membership unchanged.

--------------------------------------------------------------------------------
6. ROLLBACK PLAN
--------------------------------------------------------------------------------
TRIGGER CONDITIONS:
  - any change-set row's actual result != After
  - any unpredicted membership change / (net "") copper
  - Gate G2/G3/G4/G5 fail
  - <task-specific tripwire, e.g. "Net-(U10-VCC) segment count changes by more than the
     N segments this task deletes">
PROCEDURE:
  1. Announce rollback + reason.
  2. Human closes ALL KiCad windows (wait for confirmation).
  3. Remove stale ~*.lck.
  4. Copy  …\<checkpoint>\*  over working files.
  5. sha256sum x3 == run-log values.
  6. Human reopens required editor.
  7. Read-back sanity check (net count + one known trace count).

--------------------------------------------------------------------------------
7. APPROVAL  (S4 — do not execute until this is signed)
--------------------------------------------------------------------------------
[ ] Plan + verification + rollback presented to the human in full
[ ] All open ASSUMPTIONs converted or escalated
[ ] Human replied "yes" to THIS task (not a prior one)
HUMAN NOTES / CONSTRAINTS ADDED AT APPROVAL:
  - <…>

--------------------------------------------------------------------------------
8. EXECUTION LOG  (S5 — fill as you go)
--------------------------------------------------------------------------------
  | Step | Tool call made | On-screen prompt shown | Result | Post-step re-read | OK? |
  |------|----------------|------------------------|--------|-------------------|-----|

--------------------------------------------------------------------------------
9. VERIFICATION RESULT  (S6)
--------------------------------------------------------------------------------
POSTCONDITIONS:  | Check | Live result | Pass? |
DRC DELTA TABLE: | Category | Entry | Now | Δ | Within envelope? |
DFM:  <…>     SCORE:  <…>     PARITY:  <…>     (net ""):  <…>
OVERALL: [ ] PASS → checkpoint   [ ] FAIL → rollback → blocked

--------------------------------------------------------------------------------
10. CHECKPOINT  (S9 — only on PASS)
--------------------------------------------------------------------------------
[ ] snapshot_project run (name: aerora_<Pnn>_<slug>_<isodate>)
[ ] folder copy made: …\flight controller pcb — CHECKPOINT <Pnn> <slug>\
[ ] sha256sum recorded:  pcb=<…>  sch=<…>  pro=<…>
[ ] run-log line appended:  <Pnn> COMPLETE | DRC <n> (Δ<n>) | score <n> | ckpt <id>
[ ] phase status table updated

--------------------------------------------------------------------------------
11. HANDOFF
--------------------------------------------------------------------------------
WHAT CHANGED (human-readable summary): <…>
NEXT PHASE: <Pnn> — prerequisites now met? <…>
OPEN ITEMS CARRIED FORWARD: <…>
NEXT: <the single explicit thing you are waiting on / will do on resume>
```

---

## Quick-use checklist (when the full form is overkill for a tiny sub-task)

Even a "one-line" change still requires, in order:
1. G0 precheck (right board, checkpoint valid, editor state right).
2. Read the object you will change — this session.
3. State the diff + how you will verify it + how you will undo it. Tag every line.
4. Get a "yes".
5. Change it. Re-read it. Confirm actual == intended.
6. Run the DRC delta gate.
7. Checkpoint or roll back.

If you are tempted to skip any of 1–7 "because it's trivial", that is exactly when the
session in the project history went wrong. Do not skip.
