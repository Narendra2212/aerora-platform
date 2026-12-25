# TASK: Aerora 480 V → 48 V DC-DC module — the deterministic fix pass

You are working on `Aerora_DCDC_Module`, a 283 × 130 mm, 4-layer, 2 oz LLC half-bridge converter in
KiCad 10: 480 V nominal (550 V max) in, 48 V at 50 A out, feeding a tethered hexacopter.

**Read this section before anything else.** This board is not in the same state as the FC or the
ESC. Those needed a fix pass. This one has eleven open *design* questions — the synchronous
rectifier is on the wrong side of the transformer, there is no startup bias supply, the precharge
switches have unconnected gates, the feedback loop regulates to 5 V instead of 48 V, and the gate
driver is permanently disabled. No tool should invent answers to those, and this prompt does not ask
you to. See §8.

What this prompt does cover is the deterministic subset: the wrong symbol pinouts, the netclass
structure, the rule files, and the fab and mechanical settings. That subset is worth doing first
anyway, because the pin-map fixes change the netlist that every later design decision builds on, and
because the rules make the eventual re-layout checkable instead of a matter of opinion.

## 0. Inputs

    PROJECT_DIR          = <folder with Aerora_DCDC_Module.kicad_pro / .kicad_sch / .kicad_pcb>
    FIX_PACKAGE_DIR      = <folder holding dcdc_netclass_map.json and the two .kicad_dru files>
    BUS_VOLTAGE_MAX      = 550 V
    OUTPUT               = 48 V, 50 A
    POLLUTION_DEGREE     = ____   # 2 or 3. See §5. You cannot proceed past §5 without this.
    COATING              = ____   # none | IPC-CC-830 qualified conformal coat
    BARRIER_MM           = ____   # reinforced creepage. 12.6 default at PD2; about 20 at PD3
    DRU_STAGE            = stage1 # stage1 = barrier only, production = everything
    MAX_ITERATIONS       = 8

## 1. Non-negotiable rules

1. Never widen a clearance exception, never add a DRC exclusion, never lower a netclass clearance,
   and never set a rule severity to `ignore`. On this board those actions are a safety matter, not a
   tidiness one: the reason the primary routed at 0.2 mm and passed is that 550 V nets were sitting
   in a 0.2 mm netclass.
2. Never invent a circuit. If a fix needs a component value, a topology choice, a turns ratio or a
   compensation network that is not written in this prompt, stop and report it under §8.
3. Change connectivity only where this prompt names the pins. Everything else must match the
   baseline netlist.
4. Edit through the KiCad 10 IPC API or a format-preserving parser. No regex edits on the
   `.kicad_sch` or `.kicad_pcb`. After every save, confirm the file loads with `kicad-cli`.
5. Do not run "Update PCB from Schematic" until §4 is complete and I have reviewed `REPORT.md`.
   The pin-map fixes in §4 deliberately break existing PCB connections, and pushing them through
   half-done will scramble the board.
6. Do not attempt the HV re-layout. §7 says what to verify; it does not ask you to place copper.

## 2. Preflight

1. Stop if a lock file exists.
2. `git init` if needed; commit as "dcdc: baseline".
3. Record `kicad-cli version`. Use only flags and rule syntax valid for it.
4. Save baseline invariants to `dcdcfix/baseline/`: pad→net map, net list, netclass definitions and
   assignments, Board Setup constraints, stackup, DRC exclusions.
5. Export the baseline netlist and run ERC and DRC:

       kicad-cli sch export netlist --format kicadsexpr -o dcdcfix/before.net <sch>
       kicad-cli sch erc  --severity-all --format json -o dcdcfix/erc_00.json <sch>
       kicad-cli pcb drc  --schematic-parity --severity-all --units mm --format json -o dcdcfix/drc_00.json <pcb>

6. Record in `REPORT.md` the baseline I measured on the 2026-10-16 files, and flag any difference:

   | Measurement | Value |
   |---|---|
   | Minimum HV-to-low-voltage gap | 0.202 mm, In1.Cu, `Net-(Q5-D)` at F1.2 to a `/VCC_CTRL` track |
   | Minimum primary-to-secondary gap | 2.755 mm, B.Cu, R1.1 `/OPTO_FB_TBD` to a `VOUT-` track |
   | Q1 pad 2 to pad 3 | 0.635 mm, `/DC_BUS+` to `/SW` |
   | Q5/Q6 pad 2 to pad 3 | 0.635 mm, `Net-(Q5-D)` to `/DC_BUS+` |
   | J_HV1 pin 1 to pin 2 | 2.480 mm, needs 2.75 mm |
   | T1 primary pin 8 to secondary pin 9 | 7.4 mm, with floating pad 12 between |
   | U6 opto, primary pins to secondary pins | 6.02 mm |
   | HV copper to board edge | 2.22 mm, `/DC_BUS+` on In1.Cu |
   | Thinnest 50 A net | `/VOUT_OUT+` 0.25 mm × 142 mm |
   | Thinnest ~40 A rms net | `Net-(Q3-S)` 0.25 mm × 184 mm |
   | Clearance / courtyard / unconnected findings | 0 / 0 / 0 |
   | Hole findings | 5 |

## 3. Stage A order of operations

Do §4 (schematic symbols) completely, then §5 (netclasses and rules), then §6 (fab and mechanical).
Re-run ERC after each item in §4. Do not interleave.

## 4. Symbol and pinout corrections — schematic only

Each of these is a placeholder or wrong symbol on a real footprint, and each one puts a rail on a
pin that cannot take it. **For every part below: fetch the manufacturer datasheet and verify the pin
table yourself before changing a single wire.** The pin assignments I give are from my review and I
could not re-verify them in this session — if any differs from the datasheet, stop and report it.
Applying a wrong pin map is the precise failure you are here to fix.

**A1. DCDC-01 / DCDC-02 — Q1, Q2 (C3M0060065K, TO-247-4). Do this one first.**
- My values: pin 1 = Drain, 2 = Power Source, 3 = Driver Source, 4 = Gate.
- The current symbol gives 1 = G, 2 = D, 3 = S, 4 = KS, so the gate driver output lands on the
  550 V drain and destroys U1 and both FETs at first switching.
- Build or fix the symbol, then **re-draw the wires**. After the symbol swap the pins land
  2.54–3.81 mm short of the existing wires, leaving 8 floating pins; DCDC-02 is that gap, and ERC
  will show it as 8 unconnected pins until the wires are redrawn.
- Target connectivity — Q1 (high side): D → `/DC_BUS+`, Power Source and Driver Source → `/SW`,
  G → `/GATE_HS`. Q2 (low side): D → `/SW`, Power Source and Driver Source → `DC_BUS-`,
  G → `/GATE_LS`.
- Record in `REPORT.md` that this fix also closes the 0.635 mm 550 V pad gap, because pads 2 and 3
  become one net. The remaining Q1 gaps are 3.175 mm or more, which clears the 2.75 mm rule. This
  is why A1 comes before the rules.

**A2. DCDC-03 — U3, U4 (NCP4305, SOIC-8).**
- The placeholder maps pad 1 = VRECT, 2 = gate drive, 3 = VCC, 4 = GND. VRECT is 48–100 V and the
  NCP4305 VCC maximum is about 37 V, so the controller dies on contact.
- My values: 1 VCC, 2 MIN_TOFF, 3 MIN_TON, 4 LLD, 5 TRIG/DIS, 6 CS, 7 GND, 8 DRV. **Unverified —
  check the datasheet.**
- The MIN_TON, MIN_TOFF and LLD programming resistors do not exist in the schematic. Their values
  depend on the switching frequency and the SR timing, which is a design decision: add the
  placeholders with the correct pin connections, leave the values as `TBD`, and list them in §8.
- Do not wire VCC until A5 is settled — `/VCC_SR` itself is in question (DCDC-25).

**A3. DCDC-04 — U9 (INA202, SOIC-8).**
- The placeholder maps 1 IN+, 2 IN−, 3 OUT, 4 VCC, 5 GND. That puts 48 V on VS (18 V maximum) and
  on OUT, and 12 V on the GND pin.
- My values: 1 VS, 2 OUT, 3 CMPIN, 4 GND, 5 RESET, 6 CMPOUT, 7 VIN−, 8 VIN+. **Unverified — check
  the datasheet.** The part's 80 V common-mode range is fine for a 48 V shunt.
- Wire VIN+ and VIN− to the Rsense1 **sense** pads from A4, VS to `/VCC_SR`, GND to `VOUT-`,
  OUT to `Net-(U9-OUT)` → Rinj1.

**A4. DCDC-08 — Rsense1.**
- It is a 2-pin resistor symbol on a 4-pad Kelvin footprint, and `/VOUT_OUT+` is currently on sense
  pad 2, a 1.4 × 0.76 mm pad. The full 50 A output passes through a sense pad, and the INA202
  measures copper rather than the shunt.
- Use a 4-pin shunt symbol: pads 1 and 4 force, pads 2 and 3 sense. Force pads carry `/VOUT+` and
  `/VOUT_OUT+`; sense pads go to U9 VIN+ and VIN−.
- The footprint is a stand-in (DCDC-23). Build the real HCSK1216 land pattern from the manufacturer
  drawing, or report that the shunt part number is not settled.

**A5. DCDC-05 — U7, U8 (L7815, L7812, TO-220).**
- The placeholder has pin 2 = OUT and pin 3 = GND. TO-220 L78xx is 1 IN, 2 GND, 3 OUT, so both bias
  rails are wired backwards.
- Use the stock KiCad `Regulator_Linear` L78xx symbols and re-draw.

**A6. DCDC-09 — L1.**
- The resonant inductance is realised as T1 leakage, so L1 is marked DNP — but L1 is the only
  element between `/SW` and Cr, so with it unfitted no power transfers at all.
- Delete L1 and connect `/SW` directly to C1 pin 1. Do **not** substitute a 0 Ω link unless I say
  so: a chip jumper in the resonant path would carry about 10.8 A rms.

**A7. DCDC-27 — stale notes.**
- Delete the obsolete T1 notes. Leave every `TBD` value as it is and list them; they are design
  items, not clean-up.

## 5. Netclasses and rules

**You cannot start this section until `POLLUTION_DEGREE` is answered.** It sets the barrier width,
which sets the floor plan. PD2 assumes a sealed enclosure; this is a paint-spraying aircraft, and if
the primary can see paint mist or condensation then PD3 applies and every creepage figure grows by
roughly 1.6×. If the input is blank, stop with `BLOCKED_ON_INPUT: POLLUTION_DEGREE`.

1. Delete the four existing netclasses (`Primary_Power`, `Primary_Signal`, `Secondary_Power`,
   `Secondary_Signal`) and create the five in `dcdc_netclass_map.json`: `HV_PRI`, `HV_FLOAT_HS`,
   `PRI_RTN`, `SEC_PWR`, `SEC_SIG`. Assign all 40 nets exactly as that file lists them, by explicit
   pattern — not by prefix matching.
   - The file documents why: the current `Primary_Signal` class holds `/HV_IN+`, `Net-(Q5-D)`,
     `Net-(C1-Pad1)`, `Net-(C1-Pad2)`, `Net-(T1-AA)`, `Net-(C15-Pad1)`, `/GATE_HS` and
     `/VCC_DRV_HS` — all at or swinging to bus potential — with a 0.2 mm clearance. That single
     mis-assignment is the root cause of DCDC-15.
   - Verify afterwards that every net resolves to the intended class and print the table. A net that
     falls through to `Default` is a failure, not a warning.
2. Install the rule file for `DRU_STAGE`, renamed to exactly `Aerora_DCDC_Module.kicad_dru`.
   Start with `stage1` unless I say otherwise: it enforces only the primary-to-secondary barrier, so
   the one finding that can kill someone is not buried under several hundred primary-spacing
   violations.
3. Open Board Setup → Design Rules → Custom Rules and confirm the file passes KiCad's syntax check.
   I could not run KiCad, so this is the first real test of those files. Confirm in particular that
   your build accepts the `creepage` constraint; if it does not, remove that one rule and say so.
4. Draw the barrier: one rule area named exactly `ISO_BARRIER`, a band across the board between the
   primary and secondary halves, on all four copper layers, at least `BARRIER_MM` wide. Only T1 and
   U6 may bridge it, and only inside their own certified insulation.
5. Set Board Setup constraints: minimum clearance 0.2 mm, minimum track width 0.2 mm, minimum hole
   clearance 0.25 mm, minimum hole-to-hole 0.25 mm. Do not relax any of them to make a rule pass.

## 6. Fab and mechanical

**C1. DCDC-22 — edge plating. Do this one even if you do nothing else.**
- The stackup has `edge_connector = yes` and `edge_plating = yes`. The fab would plate the board
  edge, bringing 550 V to a surface a person can touch. Set both to `no`.

**C2. DCDC-21 — mounting holes.**
- A 283 × 130 mm board carrying two 35 mm snap-in capacitors, an ETD54, a 35.6 mm toroid and two
  SOT-227 modules currently has no mounting holes at all.
- Add 8 × M4 (4.5 mm clearance hole, NPTH, copper keepout r ≥ 4.5 mm). I searched the board and
  found 1,180 copper-free sites at that radius, so placement is not constrained. Sites I verified
  clear, to be adjusted against the enclosure:

      (15.0, 49.0)  (279.0, 47.0)  (15.0, 159.0)  (277.0, 159.0)
      (145.0, 163.0)  (37.0, 97.0)  (165.0, 123.0)  (249.0, 121.0)

- Put a hole within about 25 mm of each of C_link1 (27.0, 58.0), C_link2 (29.2, 141.9) and
  T1 (154.5, 113.3). Those are the heavy parts and they will fatigue the board under vibration.
- Mark the holes "not in schematic" and "exclude from BOM", and lock them.
- Keep every hole and its keepout out of `ISO_BARRIER`.

**C3. Copper finish.**
- The stackup says `HAL lead-free`. Report this and ask me: HASL is acceptable here (there are no
  fine-pitch BGAs) but it gives poor coplanarity on the SOT-227 and SOIC parts. Do not change it
  without my answer.

**C4. DCDC-23 — unverified footprints.**
- Report, do not fix: T1 (`T1_ETD54_22P_FIRSTPASS`, pinout guessed), C_link 10 mm pitch, C3/C4
  0.8 mm drill, Rsense1 land pattern, and the placeholders J_HV1, J_OUT1, F1, L2, Q5, Q6. U5 is
  SOT-23 in the schematic and SOT-23-3 on the PCB.
- Each one needs building from the manufacturer drawing. A wrong hole or pitch means the part does
  not fit, and for T1 it also moves the isolation barrier.

## 7. Verification

Run after each stage and compare against the previous run.

1. Refill zones, save, confirm the board loads, then ERC and DRC as in §2.
2. Invariants: pad→net map matches baseline except where §4 names the pins; net count changes only
   as §4 predicts; no netclass clearance reduced; no DRC exclusion added; no severity set to ignore.
3. Report the barrier explicitly: the minimum primary-to-secondary distance on every layer, and
   whether `ISO_BARRIER` contains any copper. This number is the headline of `REPORT.md`.
4. Report the four measurements that must improve: minimum HV-to-low-voltage gap, Q1 pad 2–3 gap,
   HV-to-edge distance, and whether edge plating is off.
5. Expect the DRC error count to **go up**, not down, once the rules are installed. That is the
   rules starting to see the board. Do not try to bring it to zero by editing rules.
6. Export SVGs of all four copper layers plus the barrier area for my review.

## 8. What this prompt deliberately does not do

Collect these in `dcdcfix/DESIGN_DECISIONS.md`, one section each, with the evidence from the files
and the options — and no chosen answer. Every one needs an engineer and most need simulation or a
bench measurement. Do not implement any of them.

| ID | What is open | Why a tool must not decide it |
|---|---|---|
| DCDC-06 | The SR MOSFETs are on the high side: T1 centre tap is `VOUT-`, SR sources are on the winding ends. A ground-referenced NCP4305 can neither sense V_DS nor drive the gate. | Moving to low-side SR changes the output filter, the transformer termination and the whole secondary floor plan. |
| DCDC-11 | No startup bias. `/VCC_CTRL` comes only from the aux winding through D1 and the L7815, which exists only once switching has started — so nothing ever starts. | Needs a choice between an HV linear/depletion-FET start, a separate bias flyback, and the aux take-over design. |
| DCDC-12 | The gate driver is permanently disabled: U1 DIS is pulled to `/VCC_CTRL` by R_DIS_PU1 and nothing drives it. | The fix is the fault and enable architecture — OVP, OTP, UVLO, isolated enable — which does not exist yet. |
| DCDC-13 | Precharge cannot work. Q5/Q6 gates are unconnected, there is no precharge resistor, both are N-FETs with source at ~480 V and no floating drive, and the body diodes block input to bus. About 45 J to absorb. | Topology choice: resistor plus HV relay, or FETs moved to the `DC_BUS-` side with an isolated driver. |
| DCDC-14 | The feedback loop regulates to 5 V (R5 = R6 = 10 k on a TL431) and the PC817 is reverse-wired: emitter through R8 to `/VCC_CTRL`, collector through R1 to RT. | The divider is arithmetic (R5/R6 ≈ 18.2), but the compensation network is a loop-stability design and must be measured. |
| DCDC-19 | Not enough LLC gain headroom. n = 26/5 = 5.2 gives unity-gain Vout ≈ 46 V at 480 V, so 48.5 V needs M ≈ 1.05 before any tether droop, and peak gain is only about 1.0–1.1. Risk of losing ZVS and hard-switching the SiC. | Re-optimising n, Ln and Q is a simulation task, and it has to be settled before T1 is wound. |
| DCDC-20 | No output OVP, no OTP, no input UVLO, on 63 V output capacitors. | Needs the protection architecture from DCDC-12. |
| DCDC-07 / DCDC-10 | The 50 A secondary and the resonant tank are routed as 0.25 mm signal traces. | The rules will now catch it, but the answer is pours or bus bars and a compact loop — a layout task, with the barrier decided first. |
| DCDC-17 | F1 is a glass 5×20 with no DC rating at 550 V; J_HV1/J_OUT1 are 5.08 mm MKDS blocks (not 550 V, not 50 A); C_link is 600 V on a 550 V bus; the SiC is 650 V on 550 V before ringing. | Part selection with margin, and a DC-breaking fuse is a safety choice. |
| DCDC-18 | APT20M22JVRU3 is a buck-chopper module, not a plain MOSFET: 22 mΩ at ~40 A rms is roughly 35 W cold and 60 W hot per device, and its pin numbering against SOT-227 is unverified. | Device reselection, with a thermal design behind it. |
| DCDC-24 / DCDC-25 / DCDC-26 | No Y-capacitors, no transformer shield, no input filter for a 100 m tether; thin SR bias margin; unvalidated OC sensing and compensation. | Leakage-current budget, EMC measurement and bench loop-gain work. |

Also record, under its own heading, the T1 isolation problem, because it is the one item in this
table that is partly geometric and I have the numbers for it:

- T1 pins 9 (`VOUT-`) and 10 (`/AUX_WDG_B`) are **secondary** nets sitting on the **primary** pin
  row at y = 90.8, alongside pins 1, 2, 7 and 8. The secondary row at y = 135.8 holds pins 3–6 and
  has seven free positions (16–22).
- Primary pin 8 to secondary pin 9 is 7.4 mm pad to pad, with floating pad 12 between them. A
  floating conductor in the gap does not add creepage — it can charge and bridge — so the effective
  figure is the worst single segment, 2.4 mm, against the 12.6 mm the barrier needs.
- The fix is to move the aux-B winding to the secondary row of the bobbin and delete the unused
  floating pads. That is a transformer re-termination, not a layout move, which is why it is here
  and not in §4. It also has to wait for the real bobbin drawing (DCDC-23).
- U6 gives 6.02 mm across a DIP-4 7.62 mm body. For reinforced isolation the usual answer is a slot
  milled in the PCB under the part, between the primary and secondary pins.

## 9. Deliverables

- `dcdcfix/REPORT.md`: every edit (part, pin, from → to, reason), the §2 baseline table re-measured,
  the §7 numbers, the netclass resolution table, and the KiCad syntax-check result for the rule file.
- `dcdcfix/DESIGN_DECISIONS.md`: §8, with evidence and options, no answers.
- `dcdcfix/CHANGELOG.md`, `dcdcfix/ESCALATIONS.md`, all `erc_*.json` and `drc_*.json`,
  `before.net`, `after_*.net`, one git commit per item.

End with exactly one status line:
- `STAGE_A_CLEAN` — §4, §5 and §6 done, rules installed and syntax-checked, design items reported
- `BLOCKED_ON_INPUT: <items>`
- `BLOCKED_ON_DESIGN: <finding ids>` — if a §4 item turns out to need a design decision
- `STUCK: <finding ids>`
