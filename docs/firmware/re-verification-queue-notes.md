# Re-verification queue — notes

Model under review: `motor_test_1_.slx`
Path: `C:\Users\aa\Downloads\project upload matlab stm32-20260910T141559Z-1-001\project upload matlab stm32\hexacopter (1)\motor_test_1_.slx`

## Standing discrepancy (applies to every task this session)

The re-verification prompts expect the loaded model to be **952,595 bytes**. It has
never matched at any point this session:

- Tasks 1–4 (SIMSCAPE-DLL-001, PID-001, Altitude/PID dead-end trace, GPS checksum):
  on-disk size was **915,887 bytes**, `ModelVersion` 2.4, mtime 10-Sep-2026 23:21:07.
- After POSEST-LON-001 (below) was applied and saved: **919,304 bytes**, `ModelVersion` 2.5,
  mtime 11-Sep-2026 01:19:49.

Every task has been run against the loaded model on explicit user authorization
("proceed against the loaded model, same authorization applies"). The identity of
the 952,595-byte copy the queue was written against is unresolved and should be
reconciled before further edits.

---

## BARO-001 — Barometer altitude function: CALIBRATED fail-loud gate

**Status: CONCERNING DEVIATION — requires review. Read-only task; no edit made or attempted.**
Verified 11-Sep-2026 against the loaded model (919,304 bytes, `ModelVersion` 2.5, `Dirty=off`).

### What the historical record said
The barometer altitude MATLAB Function was rewritten to implement Bosch's real
compensation-polynomial structure, deliberately gated behind `CALIBRATED = false`,
outputting `NaN` until real per-unit trim coefficients are supplied — incomplete
by design, fail-loud.

### What is actually in the loaded model
Block located fresh: **`motor_test_1_/Baro_Logic/MATLAB Function`** (`blk_505`,
BlockType MATLABFunction). It is the only barometer/pressure/altitude MATLAB
Function in the model (all 10 MATLAB Function blocks scanned).

Complete current source, verbatim (live `Stateflow.EMChart.Script`, identical to
the `model_read` extract):

```matlab
function alt_m = fcn(xlsb, lsb, msb)
    % Inputs: 3 separate bytes from the Demux
    % Output: Altitude in Meters

    % 1. COMBINE THE BYTES
    % Formula: (MSB * 65536) + (LSB * 256) + XLSB
    pressure_raw = (single(msb) * 65536) + (single(lsb) * 256) + single(xlsb);

    % 2. CONVERT TO PASCALS
    % BMP390 raw output needs division by 256
    P_pa = pressure_raw / 256.0;

    % 3. CALCULATE ALTITUDE
    % Standard Atmosphere Formula
    alt_m = 44330 * (1 - (P_pa / 101325)^0.1903);
end
```

### Findings on the four required points

- **(a) CALIBRATED gate present?** NO. No boolean gate of any name; no `if`/`switch`/
  early return. Token scan negative for `CALIBRATED`, `calibrat`, `compensat`,
  `polynomial`, `T_fine`, `par_`/`PAR_`, `trim`, `coeff`.
- **(b) Gate default value?** N/A — no gate exists.
- **(c) Outputs NaN when gate false (per actual return logic)?** NO. Single code path
  unconditionally assigns `alt_m = 44330 * (1 - (P_pa / 101325)^0.1903)`. No `NaN`,
  no sentinel, no validity flag anywhere.
- **(d) Any trim coefficients holding real values?** N/A — there are no trim/
  compensation coefficients in the function at all (not placeholder zeros — absent).
  Only literals: `65536`, `256` (byte assembly), `256.0` (raw→Pa scale), `44330`,
  `101325`, `0.1903` (ISA barometric formula constants).

### Why this matters
The current function fails **silently**, not loud. Uncalibrated / absent-sensor /
zero input yields a plausible-looking but wrong altitude instead of an explicit
"not valid" signal — e.g. `pressure_raw = 0` → `P_pa = 0` → `alt_m = 44330 m`.
That is exactly the failure mode the `CALIBRATED`/`NaN` gate was meant to prevent.

### Open question
Cannot determine from the model alone whether this is (1) a regression that
overwrote the gated version, (2) a gated rewrite that was never committed to this
file, or (3) an artifact of this loaded model not being the copy the queue was
written against (see standing discrepancy above). Reconcile the authoritative
model file before acting.

---

## Other queue items handled this session (context)

- **SIMSCAPE-DLL-001** — investigation only, not closed. `mwphysmod_elec_assistant_plugin.dll`
  (Specialized Power Systems → Simscape Electrical conversion-assistant plugin, discovered
  by folder sweep under `bin/win64/simulink_plugins/` at Simulink init) fails to load,
  though the file exists and is readable; its sibling `mwphysmod_elec_library_eleclibraryplugin.dll`
  loads fine. `motor_test_1_` itself has no Simscape/physmod dependency. Full compiles of
  the model are unreliable until this is resolved — read-only tasks report declared/uncompiled
  parameter values only.
- **PID-001** — read-only. Roll/Pitch/Yaw PIDs live (Discrete-time); Altitude + PID
  Controller1/2/3 present but PID Controller1/2/3 outputs dangling, Altitude branch
  dead-ends at an unconnected Saturation. No edit.
- **GPS checksum (UBX parser)** — STOPPED, no edit. The parser is a MATLAB Function block
  (`motor_test_1_/GPS/MATLAB Function1`), not a Stateflow chart as the prompt assumed;
  `model_edit` cannot rewrite MATLAB Function body code. All 5 checksum-accumulation
  sites use the non-wrapping `ck_a = ck_a + serial_byte; ck_b = ck_b + ck_a;` pattern
  with uint8-declared accumulators (documented broken state), but the fix mechanism
  does not fit — awaiting authorization for the alternative (edit via `EMChart.Script`).
- **POSEST-LON-001** — EDIT APPLIED AND SAVED. Longitude scaling in
  `motor_test_1_/Pos_estimator/Subsystem` was a fixed `Gain1 = 106866`. Replaced with a
  dynamic chain: latched reference latitude (`Switch1`/`Memory1` output, degrees) →
  Gain `pi/180` → `cos` → Gain `111319.5` → Product with the longitude delta →
  `GPS_Dist_Y`. Latitude path (`Gain = 111319.5`) untouched. Backup:
  `motor_test_1_.BACKUP_POSEST-LON-001_20260911_011259.slx` (915,887 bytes). Only
  `Pos_estimator/Subsystem` changed structurally (file-level diff verified); other
  file diffs were editor view-state, SID watermark, model-version increment, metadata.
