# Schematic freeze report — Prompt 25

Generated 2026-09-20 from the live schematic after Prompt 25's edits (B1 only; B2 made no change — see below).

## File identity

| Field | Value |
|---|---|
| Path | `C:\Users\aa\Downloads\MP2-ESC-main\MP2-ESC-main\Kicad_Project\CCC_ESC.kicad_sch` |
| Size | 1,046,657 bytes |
| SHA-256 | `865759ba4b887f81be8c771791d2086402e4a2c07af8c3f15567e8b85ea4c526` |
| Modified | 2026-09-20 20:59:09 (local) |
| KiCad project format version | 10.0 (schematic/PCB generator version 10.0.6, per project info and the ERC report's own `kicad_version` field) |

## Component count by reference prefix

Counted from the exported netlist (`docs\baseline\schematic_freeze.net`), which is authoritative for real, netlist-visible parts. **`#PWR*` and `#FLG*` (power symbols and PWR_FLAGs) never appear in a kicad-cli netlist, connected or not**, so they are excluded from this table and counted separately below — this is a general property of kicad-cli's netlist exporter, not specific to this file, and was independently confirmed in Prompt 20.

| Prefix | Count | Prefix | Count | Prefix | Count |
|---|---|---|---|---|---|
| C | 66 | R | 111 | Tp | 7 |
| CF | 3 | RN | 5 | TpFAULT | 1 |
| CS | 3 | RS | 3 | TpGND | 4 |
| CX | 30 | SHA | 3 | TpGS | 6 |
| D | 28 | SHB | 3 | TpOCP | 1 |
| J | 7 | SHC | 3 | TpOE | 1 |
| JP | 7 | SW | 1 | TpV | 1 |
| L | 2 | U | 20 | | |
| NT | 6 | QA | 6 | | |
| NTC | 1 | QB | 6 | | |
| PH | 9 | QC | 6 | | |

**Total, netlist-visible components: 350** (also equal to the sum of BOM row quantities in the regenerated `docs\bom\bom.csv`).

**Non-netlist symbols (counted separately, from the raw schematic):**
- `#PWR*` (power symbols, e.g. GND/VBAT/V3V3 flags on wires): **44**
- `#FLG*` (PWR_FLAG symbols): **4** — `#FLG01`, `#FLG02`, `#FLG03` (pre-existing), `#FLG04` (added this prompt, see below).

Raw symbol placements in the file total 415; the gap between 415 − 44 − 4 = 367 non-power placements and the 350 unique netlist references is accounted for by multi-unit parts (e.g. U4A–D, the quad interlock gates U19–U22) that place multiple symbol instances per shared reference.

## Net count

**193 nets**, from `docs\baseline\schematic_freeze.net`. Confirmed identical (same 193 nets, same membership, zero adds/removes) to Prompt 24's end-state netlist (`p24_post.net`) — expected, since PWR_FLAG symbols do not appear as netlist nodes and no other schematic edit was made or retained this prompt.

## ERC counts by type, before and after

**Before** (Prompt 24 end state, `p24_erc.json`, kicad-cli raw JSON): **1 error, 184 warnings** (185 total) — matches the baseline the user stated for this prompt.

| Type | Severity | Count |
|---|---|---|
| power_pin_not_driven | error | 1 |
| endpoint_off_grid | warning | 119 |
| lib_symbol_mismatch | warning | 59 |
| pin_to_pin | warning | 2 |
| unconnected_wire_endpoint | warning | 2 |
| same_local_global_label | warning | 1 |
| isolated_pin_label | warning | 1 |

**After** (this prompt's final state, live file, re-run via `run_erc`): **0 errors, 186 warnings** (186 total).

| Type | Severity | Count |
|---|---|---|
| endpoint_off_grid | warning | 119 |
| lib_symbol_mismatch | warning | 59 |
| pin_to_pin | warning | 4 |
| unconnected_wire_endpoint | warning | 2 |
| same_local_global_label | warning | 1 |
| isolated_pin_label | warning | 1 |

**Net change:** the `power_pin_not_driven` error is gone (`#FLG04` added to the GND net — see Prompt 25 changelog entry). `pin_to_pin` went from 2 → 4: the 2 new ones are U5 pins 19 and 39 (both GND, typed `bidirectional` in this custom symbol) now paired against `#FLG04`'s `power_output` pin — the same harmless, expected side effect already seen on V3V3 in Prompt 20. `unconnected_wire_endpoint` is unchanged at 2 — **not deleted**, see the B2 finding below. All other counts unchanged.

## DNP / placeholder parts

| Ref(s) | Current value/field | DNP? | Why it's a placeholder | What must still be chosen |
|---|---|---|---|---|
| D10 | `CAN_TVS_24Vstandoff_DNP` | Yes (value text) | CAN-bus ESD/TVS protection on the TCAN337 (U8) lines; footprint reserved (SOT-23-3) but no real part fitted. | A real bidirectional TVS rated for the CAN differential lines with ≥24 V standoff (per its own value name) and CAN-appropriate low capacitance; verify against TCAN337's CAN bus ESD requirements. |
| D11 | `TVS_5V0_UNI` | **No** (populated, not DNP-flagged) | Placed on the PPM backup input (J7/PPM_RAW, added Prompt 15). The value is a functional/type placeholder name ("5V0, unidirectional"), not a real manufacturer part number — it is intended to be fitted but the actual part is not yet selected. | A real unidirectional 5.0 V TVS in the SOD-323 footprint already assigned; confirm clamp voltage and capacitance are compatible with the PPM signal edge rates. |
| D12–D29 (18 parts) | `DNP_BAT54` | Yes | Gate-drive turn-off assist diodes across the external gate resistors, added in Prompt 16's shoot-through interlock work (see `docs/calc_register.md` CALC-008). Left DNP pending a bench decision on whether they're needed given the interlock logic already added. | If fitted: a real low-forward-voltage small-signal diode in SOD-323 (BAT54 or equivalent Schottky) at each of the 18 positions; if not needed, formally remove rather than leave DNP indefinitely. |
| D30 | `TVS_VBAT_TBD` | No text DNP flag, but explicitly TBD | VBAT-side TVS. Schematic's own note at (500.38, 440.0): "D30 VBAT TVS: unidirectional... Part TBD at BOM: needs Vwm >= 58.8 V standoff (with margin for 14S max), Vc low enough to protect FETs/bus caps, and pulse energy sized for battery-disconnect transients." | A real unidirectional TVS meeting the Vwm/Vc/pulse-energy criteria quoted verbatim above, in the SMC footprint already assigned. |
| CF1–CF3 | `10uF 100V film DNP` | Yes | Film-capacitor bank placeholders for DC-link ripple, added Prompt 18 after `docs/dc_link_bulk_capacitors.md` (Prompt 17) found the 8×UPW2A471MHD electrolytic bank alone does not meet the ripple-current requirement (~10.5 A capacity vs. up to 44.6 A RMS required at 100 A phase-peak). | A real film capacitor bank sized against the actual ripple-current requirement in `docs/dc_link_bulk_capacitors.md` / CALC-011, in the THT footprint already reserved (18×11mm, 15mm pitch, FKS3/FKP3-class). |

## Stale or misleading text notes

Only one schematic text note was found to be genuinely stale (i.e., its own numbers contradict the current, fitted parts) — the other two notes matching a keyword search for old-part references are historical/contextual and still accurate, not misleading:

- **Stale — at (393.7, 52.07):**
  > "Notes on power stage design:\
  > \
  > Pulldowns optional, most gate drivers pull down the FETs when UVLO\
  > MOS should have good Ciss/Crss ratio\
  > Ciss/Crss>Vbat minimises the chance of parasitic turn-on.\
  > Target gate time constant ~300ns: \
  > RG = 1R8(fet) + 6R8 (ext) + 18R (gate driver *3)\
  > Ciss = 11.4nF\
  > RC = 11.4nF x 26.6R = 303.24ns"

  This predates the UCC27714/IPP026N10NF2S migration (Prompt 14). The external gate resistor is now 4R7, not 6R8 (verified: R43/R55/R61/etc.); the driver's real output resistance is 3.75–5.8 Ω pull-up / 1.45 Ω pull-down (UCC27714 datasheet), not 18 Ω; the real IPP026N10NF2S Ciss is 7300 pF, not 11.4 nF. This note was already flagged as superseded/stale in `docs/calc_register.md`'s CALC-010 (the older, retained-for-history version), which gives the current, re-derived time constants (129.6–174.5 ns typ/max turn-on, 79.2 ns turn-off). **This note has not been edited in the schematic itself** — no schematic edit was made in this prompt beyond B1/B2, per the one-logical-change rule; flagging it here for a future prompt to update or delete.

- **Not stale (checked, kept as informational):**
  - (240.0, 388.0): the R17 overcurrent-trip note ("R17 = 1.74k... was 22k...") — accurately describes the current R17 value; "was 22k" is historical context, not a live claim.
  - (293.37, 17.78): the U9/U10 aux-chain note ("U9 replaces U6 (PQDE6W). U10 replaces U7...") — U9/U10 are indeed the current, fitted parts; this correctly documents *why* the reference designators skip U6/U7, not a stale claim about present hardware.

## Firmware-visible pins (U5 = Blackpill STM32F405, 40-pin symbol)

Excludes pure power/ground pins (1, 18, 19, 20, 38, 39, 40) and the two USB pins PA11/PA12 (pins 28, 29), which show as unconnected (`Net-(U5-PA11)`, `Net-(U5-PA12)`) — nothing is wired to them in this design.

| Function | U5 pin | Net |
|---|---|---|
| PC13 | 2 | HALL_A |
| PC14 | 3 | HALL_B |
| PC15 | 4 | HALL_C |
| NRST | 5 | NRST_OK |
| PA0 | 6 | A_THROTTLE |
| PA1 | 7 | VSENSE |
| PA2 | 8 | A_SHA_AMP |
| PA3 | 9 | A_SHB_AMP |
| PA4 | 10 | A_SHC_AMP |
| PA5 | 11 | A_PHA_VSENSE |
| PA6 | 12 | A_PHB_VSENSE |
| PA7 | 13 | MOTOR_TEMP |
| PB0 | 14 | A_PHC_VSENSE |
| PB1 | 15 | FET_TEMP |
| PB2 | 16 | ADC12-6_SPI1MISO_TIM13CH1_F405 (BOOT1 strap) |
| PB10 | 17 | FAULT_STATUS |
| PB12 | 21 | A_OVERLIMIT |
| PB13 | 22 | LIN_A_MCU |
| PB14 | 23 | LIN_B_MCU |
| PB15 | 24 | LIN_C_MCU |
| PA8 | 25 | HIN_A_MCU |
| PA9 | 26 | HIN_B_MCU |
| PA10 | 27 | HIN_C_MCU |
| PA15 | 30 | ESC_ENABLE |
| PB3 | 31 | ID0 |
| PB4 | 32 | ID1 |
| PB5 | 33 | ID2 |
| PB6 | 34 | PPM_IN |
| PB7 | 35 | FAULT_CLEAR |
| PB8 | 36 | CAN_RXD |
| PB9 | 37 | CAN_TXD |

(Source: `docs/bom/pin_map.csv`, cross-checked against the current netlist; unchanged by this prompt's edits.)

## Exports produced by this prompt

- `docs\baseline\schematic_freeze.net` — full netlist export of the live schematic after B1 (193 nets, 350 components).
- `docs\bom\bom.csv` — regenerated from current component fields (116 BOM rows, 350 total references; grouped by value+footprint+MPN+LCSC+Manufacturer).
