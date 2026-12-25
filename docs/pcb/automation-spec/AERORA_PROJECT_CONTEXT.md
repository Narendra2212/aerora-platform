# AERORA_PROJECT_CONTEXT.md

Consolidated, source-tagged context for the Aerora Dynamics flight-controller PCB.
Every line is tagged with an evidence class. Do not act on anything below without
re-verifying it live at the start of the relevant phase (see `AERORA_ENGINEERING_GATES.md`, Gate G0).

**Evidence classes**

| Tag | Meaning |
|---|---|
| `[FACT]` | Read directly from a Konnect/KiCad tool call in a prior session. Reproducible. |
| `[INFERENCE]` | Derived by reasoning from one or more `[FACT]`s. Logically sound but not directly observed. |
| `[ASSUMPTION]` | Plausible, unverified. Must be confirmed before it drives a mutation. |
| `[DATASHEET REQUIRED]` | Needs a manufacturer datasheet / module manual to resolve. |
| `[HUMAN DECISION]` | Needs the project owner (mechanical intent, feature set, cost trade-off). |

---

## 0. Snapshot of where the project stands (2026-09-11)

| Item | Status | Class |
|---|---|---|
| P0 read-only baseline review | Complete. Full report archived. | `[FACT]` |
| Dependency-ordered repair plan (P0–P17) | Complete. Reproduced in `AERORA_PHASES_P0_P17.md`. | `[FACT]` |
| Baseline freeze | Folder copy exists: `…\flight controller pcb — BASELINE 2026-09-10\` (pristine 406-DRC state). | `[FACT]` |
| IC2 NSS/TXEN re-assignment (a pre-plan spot fix) | **Applied and saved.** `LORA_NSS` and `LORA_TXEN` nets created; IC2.19→U1.63(PC6), IC2.7→U1.64(PC7). Cut + native "Update PCB from Schematic" done. | `[FACT]` |
| Checkpoint of that state | `…\flight controller pcb — CHECKPOINT cut+sync\` | `[FACT]` |
| Routing of `LORA_NSS` / `LORA_TXEN` | **Not done.** 2 net-level unconnected items open. | `[FACT]` |
| Loose end | One unrouted via sits in pcbnew memory on `LORA_NSS` at board (139.2, 114.13), added via `add_via`, **not saved to disk**. Disk `.kicad_pcb` is still the checkpoint hash. Resolve before P0: either `Edit → Undo` in pcbnew, or keep it and treat it as the start of the P12 LoRa route. | `[FACT]` / `[HUMAN DECISION]` |
| Isolated via to clean up | Via `e6346a85-3e79-4fa3-9810-c39adabd875a` at (150.9, 108.85) on net `Net-(U1-PD14)`, no traces attached. Delete manually in pcbnew or accept +1 `via_dangling`. | `[FACT]` |

> The automation agent starts at **P0 (baseline freeze)**. The IC2 work above is **already merged into the checkpoint** and becomes part of the new baseline. Do not repeat it.

---

## 1. Toolchain / environment

| Field | Value | Class |
|---|---|---|
| KiCad CLI version | `10.0.6` | `[FACT]` |
| KiCad CLI path | `C:\Program Files\KiCad\10.0\bin\kicad-cli.exe` (`probe_status: ok`) | `[FACT]` |
| Project compat `kicad_version` | `10.0`; PCB + schematic generator version `10.0` | `[FACT]` |
| `.kicad_pcb` file format | `version 20260206` | `[FACT]` |
| `.kicad_sch` file format | `version 20260306` | `[FACT]` |
| Konnect server version | `0.11.1`, build commit `eadbe451bb50eb51c6e42abcf6e0152f62bc1e13` (`profile: release`) | `[FACT]` |
| Konnect executable | `C:\aerora\kicad-ai\konnect-bin\konnect.exe` | `[FACT]` |
| IPC endpoint | `ipc://C:\Users\aa\AppData\Local\Temp\kicad\api.sock` | `[FACT]` |
| Konnect install source | reported `unknown` (no verified KiCad PCM manifest beside the exe) | `[FACT]` |

### Project file paths `[FACT]`

```
Project : C:\Users\aa\Downloads\flight controller pcb-20260831T073657Z-1-001\flight controller pcb\flight controller pcb.kicad_pro
PCB     : …\flight controller pcb\flight controller pcb.kicad_pcb
Schem   : …\flight controller pcb\flight controller pcb.kicad_sch
```

### Rollback artefacts `[FACT]`

```
Pristine baseline (406 DRC) : …\flight controller pcb — BASELINE 2026-09-10\   (+ _snapshot_pdf\)
Checkpoint (post IC2 rewire): …\flight controller pcb — CHECKPOINT cut+sync\
```

Baseline hashes recorded in the prior session (verify with `sha256sum` before trusting):

| File | Pristine baseline SHA-256 (prefix) |
|---|---|
| `.kicad_pcb` | `fb5dfa83b7f73e09fa17328aa344cd8f4bdb2a081738919064b03db1e5094571` |
| `.kicad_sch` | `63a7c28e1c86bb54f1d6560d6b892f12390758073cee974770deecc3c087a648` |
| `.kicad_pro` | `9eac3338b72dec31397a70be2a725eec65bd87dc8c641fc6be78c942353b142c` |

---

## 2. Konnect capability constraints discovered in prior sessions `[FACT]`

These are hard-won. The agent must design every phase around them.

1. **Schematic tools are file-based** (S-expression engine). They require the KiCad *Schematic Editor* to be **closed** or the write is refused on a file lock.
2. **PCB tools are live-IPC-only.** They require the *PCB Editor* (pcbnew) to be **open** with the exact target board. `kicad-cli`-backed tools (DRC, exports) read the **file on disk**, not KiCad memory — so a live edit must be **saved** before DRC will see it.
3. **Auto-generated net names do not resolve.** `get_net_components`, `get_pin_connections`, `get_net_connectivity` return empty/null for any KiCad auto-named net (`Net-(REF-Pin)`). Only genuinely labelled nets (currently only `GND`) resolve. → Net membership for unlabelled nets must be reconstructed from `query_traces` + `get_pad_position` + geometry, or inferred from the schematic wire graph.
4. **`update_pcb_from_schematic` (Konnect) will not apply changes to a net that has routed copper.** It returns `status: conflict, changes: []` and applies nothing. There is no override flag.
5. **KiCad's native "Update PCB from Schematic"** (run by a human in pcbnew) *does* handle net renames over routed copper — **but only if the entire connected copper network maps to exactly one new net.** If one pad moved to a different net while the rest of the physical network stayed, KiCad orphans **all** tracks of that network to `(net "")`.
   → Corollary: before any net-membership change on routed copper, **cut the moved pad's copper branch first** so each remaining physical network maps 1:1 to a net.
6. **There is no `delete_via` tool.** `delete_trace` refuses via UUIDs ("not an observed trace segment"). Vias must be deleted by a human in pcbnew, or designed around.
7. **`route_pad_to_pad` does naive straight-line / single-bend routing.** Proven to create shorts and track crossings in congested areas. **Do not use it in any populated corridor.** Use explicit multi-waypoint `route_trace` segments, each checked against local copper first.
8. **`query_traces` PreToolUse hook** was flaky in one session (non-blocking environment issue). If it fails, fall back to `get_connected_items`, `get_pad_position`, `trace_from_point` (note: `trace_from_point` operates on the schematic engine and returns null for PCB copper — it is **not** a copper probe), or `export_svg` layer plots.
9. **Full `get_drc_violations` can time out** (`kicad-cli timed out after 600s`), especially while the GUI holds a `.lck` on the board. Mitigation: run DRC as a background task, ensure no competing lock, retry once, and if it still fails, record "DRC not obtained" rather than guessing.
10. **In prompt/default permission mode**, each of `delete_trace`, `route_pad_to_pad`, `route_trace`, `update_pcb_from_schematic`, `add_via`, `move_component`, etc. triggers an on-screen Yes/No prompt at execution time. This is not pre-authorization — the human is in the loop for every mutation.
11. **Restoring an exact byte-copy from a backup folder via `cp`** (with all KiCad windows closed, then SHA-256 verify) is the sanctioned rollback mechanism. It is the one permitted exception to "never touch KiCad files directly."

---

## 3. Schematic structure `[FACT]` (from P0)

| Metric | Value |
|---|---|
| Sheets | 1 (flat, root only) |
| Symbol instances | 184 |
| Wire segments | 754 |
| `label` / `global_label` / `hierarchical_label` | 0 / 0 / 0 |
| Distinct named nets | **1 — `GND` only** |
| `power:GND` symbols | 72 |
| `power:PWR_FLAG` symbols | 5 (`#FLG01`–`#FLG05`, carry no rail name) |
| Any other rail power symbol | 0 |
| Schematic title-block date | `2026-03-02`; paper `A2` |
| Consistency | 184 symbols = 107 footprints + 72 GND + 5 PWR_FLAG |

### THE reframing finding `[FACT] + [INFERENCE]`

`[FACT]` The schematic connects pins by **bare wire only**. Every non-GND net on the PCB
is a KiCad **auto-generated** name (`Net-(U1-PA4)`, `Net-(IC2-VCC)`, …).

`[FACT]` DRC `schematic_parity: 0` — the PCB netlist *does* match the schematic. The
connectivity model is internally consistent; it is just unannotated.

`[INFERENCE]` `audit_decoupling` ("1/30 power pins decoupled") and `audit_power_rails`
("only rail is GND") are **blind** on this board — with no named `+3V3`/`+5V`/`+1V8`
nets they cannot trace a VDD pin to its cap. The "29 missing caps" figure is largely a
false negative; 30 physical caps (C1–C30) exist.

`[INFERENCE]` No copper zones exist anywhere (DRC reports no zone entries; 196 unconnected
GND pad-endpoints). GND is currently a star of thin, mostly-unrouted traces.

`[INFERENCE]` **Consequence:** power-integrity analysis and net-class assignment cannot be
done rationally until the schematic carries named rails. Schematic annotation is therefore
**P1**, gating everything electrical.

---

## 4. PCB structure `[FACT]` (from P0)

| Metric | Value |
|---|---|
| Edge.Cuts outline bbox | `(104.5, 89.5) .. (154.5, 139.5)` mm → **50.0 × 50.0 mm** |
| All-object bbox | `45.9475 × 47.1 mm` (x 106.65–152.6, y 90.95–138.05) |
| Copper layers | **6**: `F.Cu, In1.Cu, In2.Cu, In3.Cu, In4.Cu, B.Cu` — all `type: signal`, no functional assignment |
| Total defined layers | 28 |
| Footprints | **107** (63 front / 44 back) |
| Paper | A4 |
| Title block (IPC) | all fields blank |

### Layer usage observed in prior sessions `[FACT]`
- `In1.Cu` and `In3.Cu` were found **completely empty** (0 trace segments, whole board).
- `In2.Cu` and `In4.Cu` carry routed traces.
- `F.Cu` / `B.Cu` carry traces and all component pads.

### Key components `[FACT]`

| Ref | Part | Footprint | Notes |
|---|---|---|---|
| U1 | STM32H743VITx | `Package_QFP:LQFP-100_14x14mm_P0.5mm` | 0.5 mm pitch, 0.3 mm-wide pads — **cannot take via-in-pad** at the current 0.5/0.3 min via |
| IC2 | E22-900M22S (SX1262 LoRa module) | `E22-900M22S:E22-900M22S` (project lib) | castellated edge module; TX pulses up to ~+22 dBm |
| U2 | LMR38020SDDAR buck | `footprints:DDA0008E-IPC_A` (project lib) | |
| U3, U5 | AP7361C-33E LDO (3.3 V) | `SOT-223-3_TabPin2` | **U3 has 7 shorts** — foreign-net vias through its B.Cu pads |
| U4 | INA226 current monitor | `Package_SO:VSSOP-10_3x3mm_P0.5mm` | **footprint not found in `Package_SO`** |
| U6 | TPS54302 buck | `SOT-23-6` | |
| U7 | BMP390L barometer | `Package_LGA:ST_HLGA-10_2x2mm_P0.5mm_LayoutBorder3x2y` | |
| U8 | ICM-20948 IMU | `Sensor_Motion:InvenSense_QFN-24_3x3mm_P0.4mm` | |
| U9 | TCAN1042VDRQ1 CAN | `Package_SO:SOIC-8_3.9x4.9mm_P1.27mm` | |
| U10 | ATECC608A secure element | `Package_DFN_QFN:DFN-8-1EP_3x2mm_P0.5mm_EP1.3x1.5mm` | |
| U11 | USBLC6-2SC6 ESD | `SOT-23-6` | |
| U12 | AP2112K-1.8 LDO (1.8 V) | `SOT-23-5` | |
| U13, U16 | TXB0104D level shifter | `Package_SO:SOIC-14_3.9x8.7mm_P1.27mm_P1.27mm` | |
| U14 | W25Q128JVE SPI flash | `Package_SON:WSON-8-1EP_8x6mm_P1.27mm_EP3.4x4.3mm` | EP pad 9 unconnected |
| U15 | ICM-42688-P IMU | `Package_LGA:LGA-14_3x2.5mm_P0.5mm_LayoutBorder3x4y` | |
| J7 | USB-C receptacle (USB2.0, 14P) | `Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12` | **physically overlaps J11** |
| J11 | microSD (Molex) | `Connector_Card:microSD_HC_Molex_47219-2001` | |
| J6 | U.FL coax | `U.FL_Hirose_U.FL-R-SMT-1_Vertical` | RF antenna feed |
| J1, J10 | value `"Theterd & Battery power input"` | `TestPoint:TestPoint_Pad_4.0x4.0mm` (1-pad) | primary battery entry on a 1-pad test-point footprint — **flagged**; a 2-pad swap was attempted and found geometrically infeasible without a custom footprint |
| R8 | `R_Shunt` | `Resistor_SMD:R_Shunt_Vishay_WSK2512_6332Metric_T1.19mm` | INA226 Kelvin sense |
| Y1, Y2 | Crystal | `Crystal:Crystal_SMD_3215-2Pin_3.2x1.5mm` | HSE / (LSE?) |
| C1–C30 | 0603 caps (C3 = C_Small) | | |
| R1–R37 | 0402 HandSolder | | |
| D1 LED · D2/D4 Schottky · D3 TVS · F1/F2 fuses (1206) · L1/L2 · FB1 ferrite · RT1 NCP15XH103 thermistor | | | |

Full ref-des list is in the P0 report (§3). Front/back split is authoritative there.

---

## 5. Net table `[FACT]` (from P0, pristine baseline)

```
184 get_nets_list entries = 1 ("")  + 1 (GND) + 102 (Net-(…)) + 80 (unconnected-(…))
183 distinct nets on board
```

- **User-named nets:** `GND` only.
- 102 auto-named `Net-(…)` nets — full list in P0 report §4.
- 80 `unconnected-(…)` placeholder nets — full list in P0 report §4.

> After the IC2 spot-fix, the checkpoint additionally contains `LORA_NSS`, `LORA_TXEN`,
> and the two shared nets were renamed by KiCad (`Net-(IC2-NSS)` → `Net-(U10-VCC)`,
> `Net-(IC2-TXEN)` → `Net-(U1-PD14)`). Re-enumerate nets at P0 start.

### Genuine unconnected-pin defects vs intentional NC `[INFERENCE] + [DATASHEET REQUIRED]`

**Genuine — must be connected:**

| Item | Requirement | Class |
|---|---|---|
| `U1 VCAP` pads 48 & 73 | 2.2 µF X7R to GND each, < 3 mm — H7 core LDO will not stabilise otherwise | `[INFERENCE]` (STM32H7 datasheet rule) |
| `U1 VREF+` pad 20 | tie to VDDA + 100 nF/1 µF, **if ADC is used** | `[INFERENCE]` / `[HUMAN DECISION]` (is ADC used?) |
| `U1 VSS` pad 10 (×5 placeholder instances) | GND plane (P5) | `[FACT]` unconnected + `[INFERENCE]` |
| `U1 VDD` pads 11/27/50/75/100 | +3V3 rail (named in P1) | `[INFERENCE]` |
| `J11` microSD `CLK` pad 5 | route to U1 — SD bus is otherwise dead | `[FACT]` (`unconnected-(J11-CLK-Pad5)`) |
| `J11` other SDIO (CMD/DAT0-3) | verify the whole bus is complete | `[ASSUMPTION]` needs check |
| `U14` EP pad 9 | GND (WSON thermal pad) | `[INFERENCE]` (datasheet) |
| `IC2` NRST pad 15 | pull-up to IC2 VCC and/or MCU GPIO — must not float | `[DATASHEET REQUIRED]` |
| Regulator VIN pins | confirm each sits on the correct named rail after P1 | `[ASSUMPTION]` |
| `GND` (196 endpoints) | P5 plane + stitching | `[FACT]` |

**Intentional NC — add no-connect flags in the schematic, do not "route":**

| Pins | Basis | Class |
|---|---|---|
| `U10` NC pads 1,2,3,7 | 8-pin device, 4 used | `[INFERENCE]` (datasheet) |
| `U8` NC pads 1–6,14–17; RESV 19; AUX_CL/AUX_DA 7/21 | unused QFN + internal aux-I2C | `[INFERENCE]` / `[DATASHEET REQUIRED]` for AUX |
| `U13`/`U16` NC pads 6,9 | unused TXB0104 pins | `[DATASHEET REQUIRED]` (exact variant) |
| `U12` NC pad 4 | datasheet NC | `[INFERENCE]` |
| `U2` PG pad 6 | open-drain power-good, optional | `[INFERENCE]` |
| `U4` ~ALERT pad 3 | optional | `[INFERENCE]` |
| `U7` INT/DNC pad 7 | optional data-ready | `[INFERENCE]` |
| `U15` INT2/FSYNC/CLKIN pad 9 | optional secondary IRQ | `[INFERENCE]` |
| `IC2` DIO2 pad 8 | module has dedicated TXEN/RXEN | `[DATASHEET REQUIRED]` (module manual) |
| `U1` PA8/9/10/15, PB0-5/11, PC6-9/12, PD2/7-12, PE0/1/3/7-15 | 100-pin MCU on a compact FC; large unused count is normal | `[INFERENCE]` — **cross-check against the Aerora feature list** `[HUMAN DECISION]` |
| `U1` PC14/PC15 (LSE) | intentional only if no 32.768 kHz crystal fitted | `[HUMAN DECISION]` (resolve in P11) |
| `J2 Pin_5` | connector spare | `[ASSUMPTION]` |

---

## 6. DRC baseline `[FACT]` (pristine baseline, `get_drc_violations severity: info`)

```
total 406  =  design_rule_violations 294  +  unconnected_items 112
severity:   error 204   warning 202   info 0
schematic_parity 0
```

| Rule | Err | Warn | Total | Dominant cause `[INFERENCE]` |
|---|---:|---:|---:|---|
| `unconnected_items` | 112 | 0 | 112 | 98 are GND (no plane); 14 non-GND |
| `silk_over_copper` | 0 | 103 | 103 | IC2 ×45 dominates |
| `silk_overlap` | 0 | 64 | 64 | tight passives |
| `clearance` | 35 | 0 | 35 | U15 ×28, U7 ×16, U2 ×14 — sensor/buck crowding |
| `copper_edge_clearance` | 32 | 0 | 32 | J7 ×16, IC2 ×11 — connectors outside outline / edge module |
| `track_dangling` | 0 | 19 | 19 | half-finished routes |
| `shorting_items` | 7 | 0 | 7 | **vias through U3 pads (B.Cu); J7/J11 clash; 1 track↔via** |
| `solder_mask_bridge` | 7 | 0 | 7 | same U3 vias + J7/J11 |
| `silk_edge_clearance` | 0 | 6 | 6 | |
| `hole_clearance` | 5 | 0 | 5 | 0.000 mm — U3 vias + J7/J11 |
| `unresolved_variable` | 4 | 0 | 4 | `${REFERENCE}` text on Fab layers |
| `via_dangling` | 0 | 4 | 4 | D1-A ×2, U13-A3, J8-Pin_5 |
| `lib_footprint_mismatch` | 0 | 4 | 4 | J6, U10, J7, J11 |
| `courtyards_overlap` | 2 | 0 | 2 | J2/R9; C10/U1 |
| `lib_footprint_issues` | 0 | 1 | 1 | U4 footprint missing |
| `text_height` | 0 | 1 | 1 | RT1 ref 0.394 mm < 0.8 mm |

### The 7 `shorting_items` (verbatim) `[FACT]`

1. `Net-(U1-PA4)` ‖ `Net-(U1-PA6)` @ (132.6, 124.789) — Track on F.Cu ‖ Via F.Cu–B.Cu
2. `Net-(J4-Pin_1)` ‖ `Net-(U1-PD0)` @ (127.8, 113.25) — U3 pad 1 (B.Cu) ‖ Via
3. `Net-(U1-PB12)` ‖ `GND` @ (133.35, 113.034) — Via ‖ U3 pad 2 (GND, B.Cu)
4. `Net-(U1-PB12)` ‖ `GND` @ (133.619, 111.834) — Via ‖ U3 pad 2 (GND, B.Cu)
5. `Net-(IC2-VCC)` ‖ `Net-(U1-PC11)` @ (127.8, 108.65) — U3 pad 3 ‖ Via
6. `GND` ‖ `Net-(D1-A)` @ (148.2, 129.48) — J7 PTH shield pad S1 ‖ J11 pad 4 (B.Cu)
7. `GND` ‖ `unconnected-(J11-CLK-Pad5)` @ (148.2, 129.48) — J7 PTH shield pad S1 ‖ J11 pad 5 (B.Cu)

### `courtyards_overlap` (2) `[FACT]`
1. J2 ‖ R9 @ (150.0, 96.35)
2. C10 ‖ U1 @ (137.4, 111.225)

### `via_dangling` (4) `[FACT]`
Via `Net-(D1-A)` @ (137.0, 94.0); Via `Net-(D1-A)` @ (124.6, 98.75); Via `Net-(U13-A3)` @ (127.25, 121.512); Via `Net-(J8-Pin_5)` @ (111.75, 108.9).

### `lib_footprint_mismatch` (4) + missing (1) `[FACT]`
| Ref | Board footprint | Library says |
|---|---|---|
| J6 | `U.FL_Hirose_U.FL-R-SMT-1_Vertical` | `Connector_Coaxial` |
| U10 | `DFN-8-1EP_3x2mm_P0.5mm_EP1.3x1.5mm` | `Package_DFN_QFN` |
| J7 | `USB_C_Receptacle_HRO_TYPE-C-31-M-12` | `Connector_USB` |
| J11 | `microSD_HC_Molex_47219-2001` | `Connector_Card` |
| U4 | — | `VSSOP-10_3x3mm_P0.5mm` **not found in `Package_SO`** |

Plus 4× `unresolved_variable` `${REFERENCE}` on F.Fab/B.Fab; 1× `lib_footprint_issues`.

---

## 7. Placement check `[FACT]` (`score_placement`)

```
score 20 / 100   verdict hard_fail   footprints_scored 107   outline_missing false
```

**Deductions:** `courtyard_overlap` −40 ("8 same-side pairs"); `outside_outline` −40 ("4 parts").

**8 courtyard-overlap hard failures (verbatim):**
- J2 ‖ R9 — 1.61 mm²
- J3 ‖ R29 — 0.007 mm²
- C10 ‖ U1 — 2.314 mm²
- SW1 ‖ U1 — 0.593 mm²
- C13 ‖ U1 — 2.022 mm²
- U13 ‖ C14 — 0.005 mm²
- FB1 ‖ U1 — 2.768 mm²
- U1 ‖ IC2 — 0.032 mm²

**4 outside-outline hard failures:** J6, J7, J4, J9 (courtyard bbox extends past Edge.Cuts).

**Connector edge distances (mm):** J6 2.03, J2 4.8, J3 3.7, J5 3.5, J8 3.45, J7 4.69, J4 3.15, J11 7.5, J1 2.5, J10 2.5, J9 2.85.

**No mounting holes exist** `[FACT]` (none in `get_component_list`; none flagged). `[INFERENCE]` unacceptable for a flight controller.

---

## 8. DFM audit `[FACT]` (`audit_manufacturing`, `fab_house: jlcpcb`)

`summary: "7 DFM issues found for jlcpcb."` `components: front 63 / back 44` → dual-side assembly.

| # | sev | parts | gap |
|---|---|---|---|
| 1 | info | — | dual-side assembly (JLC back-side SMT surcharge) |
| 2 | warn | R9, C1 | 0.93 mm |
| 3 | warn | R16, D4 | 0.79 mm |
| 4 | warn | U8, C5 | 0.69 mm |
| 5 | warn | U13, R6 | **0.28 mm** |
| 6 | warn | J5, R21 | 0.87 mm |
| 7 | warn | R37, C27 | 0.75 mm |

---

## 9. Data NOT obtained in P0 (open items) `[FACT]`

- KiCad "unsaved edits pending" GUI dirty flag — no read-only tool exposes it.
- **Layer stackup physical details** — dielectric thicknesses, copper weights, base material, controlled-impedance settings. No read-only stackup query tool in the loaded toolsets. `[DATASHEET REQUIRED]` (JLCPCB 6-layer stack options).
- Reference-designator numbering gaps — only totals + present-designator list obtained.
- Authoritative title block — IPC blank vs `.kicad_sch` date `2026-03-02`.

---

## 10. Engineering recommendations (NOT yet verified as defects) `[INFERENCE]`

These come from the repair-plan analysis. They are **hypotheses to test in the relevant phase**, not confirmed work items. Each must pass its phase's inspection gate before it becomes a change.

- 6-layer stackup functional split: `F.Cu` sig · `In1.Cu` GND · `In2.Cu` hi-speed sig · `In3.Cu` power planes · `In4.Cu` GND · `B.Cu` sig. `[INFERENCE]` / `[HUMAN DECISION]` (cost: 6 vs 4 layers).
- Net classes: `Default` (logic) 0.15/0.15, `Power_3V3` 0.4, `Power_HC` (VBAT/+5V/SW loops) 0.8+, `USB_90`, `RF_50`, `Sense`. Numbers are placeholders pending stackup + rail-current analysis.
- Single unified GND plane (not split) for this mixed-signal board. `[INFERENCE]`
- Production DRC target (JLC 6-layer): ~0.15 mm track/space, 0.45/0.25 via, 0.075 mm annular, ≥0.3 mm edge. `[DATASHEET REQUIRED]` (confirm against JLC capability page for the chosen stack).
- U1 needs a ~1.5–2 mm fan-out ring on all four sides; decoupling on the opposite side under the power pins.
- The 7 U3 shorts are foreign-net signal vias routed straight under a regulator body — fix = reposition U3, delete the offending vias, re-route those STM32 nets around U3, add a `.kicad_dru` via-keepout under regulator courtyards.
- J7/J11 overlap generates the `hole_clearance` (0.000 mm), `solder_mask_bridge`, and 2 of the shorts — one mechanical fix clears three DRC categories.
- J1/J10 as primary battery entry on a 4 mm test pad is marginal `[HUMAN DECISION]`.

---

## 11. Hard constraints that must survive every phase

- **Prime directive:** no mutation without (a) a current baseline/checkpoint, (b) an inspection that confirms the change is needed and safe, (c) explicit human approval for the phase, (d) a defined verification and rollback.
- Distinguish intentional NC from genuine missing connections — never "route" an NC pad; flag it in the schematic.
- Electrical/mechanical correctness outranks cosmetics. Silk (P15) is done last.
- Every reported number must come from a tool call in the working session — never reuse a figure from an old session without re-verifying. Say "not obtained" rather than estimate.
