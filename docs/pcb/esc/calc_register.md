# Calculation register

Generated 2026-09-20, read-only from the schematic at SHA 8837ed12226623daa6a3529add0b9ac9103ef2fe4978d5bac52b693a57d2b991. Values are quoted from the schematic's own text notes and current component fields where available; anything not directly recoverable from those sources is marked UNVERIFIED rather than recomputed from assumptions I can't verify.

## CALC-001 — Overcurrent trip (R17)
- **Current value:** R17 = 1.74 kΩ (verified from the netlist).
- **Schematic's own note (verbatim, at (240.0, 388.0)):** "R17 = 1.74k: HW overcurrent trip about 200 A (was 22k, about 480 A). Assumes amp gain 21.4, bias 1.59 V, Rshunt 0.1667 mohm, OR-diode drop 0.15 V. Verify on bench at TpOCP1."
- Note: this prompt's own text says "about 198 A" as the target; the schematic's note rounds to "about 200 A" for the same R17 value — same figure, different rounding, not a discrepancy.

## CALC-002 — Current-sense amplifier gain and bias
- **Gain:** 21.4 (per the R17 note above; this is the shunt-amplifier gain used in the overcurrent-trip derivation).
- **Bias:** 1.59 V (same note).
- **Shunt:** Rshunt = 0.1667 mΩ; OR-diode forward drop assumed 0.15 V.
- **Op-amp requirement (from the schematic note near U4, at (314.96, 275.59)):** GBW > 4 MHz, rail-to-rail output, no phase inversion when overdriven, input includes the lower rail. Preferred parts: NCS20034 (fitted) or NCS20074, or TLV824.
- **U4 part in use:** NCS20034DR2G (verified in the netlist's LCSC field, C89848 → onsemi NCS20034DR2G per the Prompt 19 lifecycle check). Its own `MFR PT` field is stale — see `docs/bom/stale_fields.csv`.

## CALC-003 — VBUS divider
- **Resistors:** R14 = 360 kΩ, R15 = 8k2, R38 = 220 kΩ (all verified current).
- **R15 ∥ R38** = 8.2k·220k/(8.2k+220k) = 7.905 kΩ.
- **Ratio** = (R14 + 7.905k) / 7.905k = 46.54:1 (schematic note rounds this to "46.5:1").
- **58.8 V (14S max) → 1.263 V** on PA1 (U5 pin 7, net VSENSE).
- **ADC full scale (3.3 V):** 3.3 V × 46.54 = 153.6 V.
- Schematic's own note (at (196.0, 46.0)): "VBUS divider 46.5:1, 58.8 V -> 1.26 V; ADC full scale 153.6 V."

## CALC-004 — Aux chain, 12 V rail
- **U9 = LM5164DDAR**, buck regulator producing the 12 V rail (AUX_VIN → V12V). Confirmed Active at TI (see `docs/bom/lifecycle_check.md`).
- **Aux chain path (schematic note near U9, at (293.37, 17.78)):** "U9 replaces U6 (PQDE6W). U10 replaces U7. Aux chain: VBAT > R1||R2 > SW1 > AUX_VIN > U9 12 V > U10 5 V."
- **R1/R2 inrush note (at (27.94, 152.4)):** "R1/R2 inrush: 25 A peak, 0.17 J at hot-plug. Verify pulse rating at BOM; else anti-surge parts or about 10 ohm."

## CALC-005 — Aux chain, 5 V rail, EN divider and hold-up cap
- **U10 = TPS54302DDCR**, buck regulator producing the 5 V rail (V12V → V5V). Confirmed Active at TI.
- **EN divider:** R78 = 191k, R79 = 10k (both verified current) — sets U10's enable/UVLO threshold from the 12 V rail.
- **Hold-up capacitor:** C42 = "100uF 100V" (verified current). Schematic note near C42 (at (293.37, 72.39)): "C42 100uF/100V: verify a 10x10.5 mm part exists at BOM; fallback 2x47uF/100V."

## CALC-006 — TPS3700 (U16) window-comparator thresholds
- **Divider:** R90 = 1M, R91 = 40.2k (verified current) sets the monitored-voltage tap on V12V.
- **Hysteresis feedback:** R92 = 3.83M (verified current).
- **Output pull-up:** R93 = 10k to V3V3 (verified current), driving V12_OK.
- **Computed thresholds (from the Prompt 11 build):** ≈10.46 V rising / ≈9.45 V falling on V12V. This was derived at build time from TPS3700's comparator reference and the divider above; the exact TPS3700 internal reference voltage used in that derivation was not re-verified against the datasheet in this read-only pass — treat the two threshold numbers as UNVERIFIED-strength unless re-checked against the TPS3700 datasheet's stated reference tolerance.

## CALC-007 — Heartbeat timeout window (U18)
- **U18 = SN74LVC1G123**, Rext = R109 = 180k (1%), Cext = C59 = 330nF X7R (verified current).
- Schematic's own note (at (540.0, 13.0)): "tw = K x Rext x Cext, K ~1.0 @3.3V ... tw min/nom/max: 50 / 59 / 66 ms (48.5-72.6 ms over K 0.97-1.10). Inside 45-90 ms; FC period 20 ms."
- J7 note (at (505.0, 393.0)): "FC sends 3.3 V pulses 1000-2000 us at 50 Hz per ESC. Loss of pulses for about 60 ms disables the drivers in hardware."

## CALC-008 — Gate-drive migration: UCC27714 and interlock
- **U1–U3** are UCC27714D (verified current netlist and footprint `Package_SO:SOIC-14_3.9x8.7mm_P1.27mm`), replacing the earlier L6498DTR. Confirmed Active at TI.
- **Shoot-through interlock** (U19–U21 SN74LVC2G08 + U22 SN74LVC04A, Prompt 16) adds 1–4.7 ns (direct AND path) to 2–9.2 ns (inverted path) at 3.3 V, 25–85 °C, per the TI datasheets read in Prompt 16 — this shifts the MCU-set dead time by roughly that amount rather than shortening it below zero.

## CALC-009 — Gate-drive migration: bootstrap resistor change
- **R42, R68, R69** changed from 2R2 to **4R7** (verified current).
- **Bootstrap charging current estimate** (from Prompt 16): (12 V − Vf)/4.7 Ω ≈ 2.2–2.3 A, versus ≈4.7–5.0 A at the old 2R2. Datasheet-recommended range for the UCC27714 bootstrap resistor is 2–10 Ω, so 4R7 is within range.
- **C1–C3** changed Value to "10uF 25V X7R" (verified current); MFR/LCSC fields on C1–C3 are stale — see `docs/bom/stale_fields.csv`.

## CALC-010 — Gate network time constant and dead-time range (rewritten Prompt 20, supersedes the version below)
Current hardware: each driver output (UCC27714 HO or LO) feeds **3 × IPP026N10NF2S** in parallel, each through its own **4R7** external gate resistor (verified current: R43/R55/R61 etc. per gate net, all 4R7).

**Per-FET values (Infineon IPP026N10NF2S datasheet, Rev 2.1, read in Prompt 16):**
- Ciss = 7300 pF typ (VGS=0V, VDS=50V, f=1MHz).
- Internal gate resistance RG = 1.8 Ω typ (Table 4, Static characteristics).

**Driver output resistance (UCC27714 datasheet, TI SLUSBY6B, Electrical Characteristics, OUTPUT BLOCK):**
- Pull-up (turn-on): RLOH/RHOH = 3.75 Ω typ / 5.8 Ω max (ILO = IHO = −20 mA).
- Pull-down (turn-off): RLOL/RHOL = 1.45 Ω (single value as given in the datasheet, not split into min/typ/max).

**Per-branch resistance** (external 4R7 + internal Rg 1.8 Ω) = 6.5 Ω; three branches in parallel (one per FET) = 6.5/3 = 2.167 Ω.

**Total turn-on time constant** (driver pull-up + parallel branch resistance) × (3 × Ciss = 21.9 nF):
- Typ: (3.75 + 2.167) Ω × 21.9 nF = **129.6 ns**
- Max: (5.8 + 2.167) Ω × 21.9 nF = **174.5 ns**

**Total turn-off time constant** (driver pull-down + parallel branch resistance) × 21.9 nF:
- (1.45 + 2.167) Ω × 21.9 nF = **79.2 ns** (using the datasheet's single RLOL/RHOL value; no separate min/max given, so this is UNVERIFIED-strength as a worst case).

**Dead-time range (3–5 τ, per the user's own rule):**
- Turn-on, typ τ: 389–648 ns. Turn-on, max τ: 523–873 ns.
- Turn-off τ: 238–396 ns.
- **Recommendation:** since turn-on is the slower (larger-τ) edge and dominates, dead time should be sized against the turn-on max case (≥ ~523 ns, ideally toward 873 ns for full 5τ settling) rather than the faster turn-off edge.

All inputs above are cited directly from the two datasheets already read in this project (Prompt 16); nothing here is a new external lookup. No input was left UNVERIFIED except the RLOL/RHOL max bound noted above, which the datasheet simply does not split out.

## CALC-010 (previous version, superseded above) — Gate-drive migration: MOSFET and gate network
- **QA1–QC6 (18 MOSFETs)** = IPP026N10NF2S (verified current, Infineon, confirmed Active-by-distributor in the Prompt 19 lifecycle check).
- **Earlier design note near the drivers (at (393.7, 52.07), predates the IPP026N10NF2S swap):** "Target gate time constant ~300ns: RG = 1R8(fet) + 6R8 (ext) + 18R (gate driver *3); Ciss = 11.4nF; RC = 11.4nF x 26.6R = 303.24ns." This note's numbers were written for the FET/driver combination in place *before* the UCC27714/IPP026N10NF2S swap and were not recomputed for the current parts in this pass — flagged here as a stale calculation the user should redo for the current gate resistors (4R7, per R43 etc.) and the IPP026N10NF2S's actual Ciss (7300 pF typ per its datasheet, read in Prompt 16).

## CALC-011 — DC-link ripple and bulk capacitors
- **CX1–CX8** Value = "470uF 100V UPW2A471MHD (16x30.5)" ×8 (verified current). Confirmed Active by distributor stock (Prompt 19 lifecycle check).
- Schematic's own notes: "DC-link ripple 24 A RMS @60 A pk, 40 A @100 A pk: choose caps on ripple rating; see docs." and "DC-link ripple: 8 x UPW carries about 10 A RMS. Add film bank at layout; verify ripple current and case temperature at 60 A."
- **Prompt 17's own SVPWM-ripple-formula check** (documented in `docs/dc_link_bulk_capacitors.md`): ripple peaks near M=0.6, not at the M=0.9 point the 24/40 A figures were computed at — 26.7 A RMS at 60 A phase-peak and 44.6 A RMS at 100 A phase-peak. The 8×UPW2A471MHD bank's rated ripple capacity is ~10.5 A (35% of the stated 30 A target), so per `docs/dc_link_bulk_capacitors.md` the electrolytic bank alone does not meet the ripple requirement; film-bank placeholders (CF1–CF3, DNP) were added in Prompt 18 pending a real design.

## CALC-012 — CAN interface and ESC-ID pins
- **U8 = TCAN337** (verified current, package `Interface_CAN_LIN:TCAN337`). Confirmed Active at TI. Bus speed: TCAN337 is specified for data rates up to 1 Mbit/s per its datasheet (read in the Prompt 19 lifecycle check); the design's own CAN bit-rate configuration lives in firmware, not the schematic, so the "1 Mbit/s" figure here is the transceiver's capability, not a measured/configured schematic value.
- **ESC-ID pins:** ID0 = PB3 (U5 pin 31), ID1 = PB4 (pin 32), ID2 = PB5 (pin 33) — all three confirmed in `docs/bom/pin_map.csv`, each strapped through JP5/JP6/JP7 and a pull-up resistor (R73/R74/R75) to RN2. All three show "changed vs MP2 v0.6 baseline: yes" in the pin map, since MP2's baseline netlist had these as plain `Net-(RN2-Rx.1)` auto-names with no ID function.
