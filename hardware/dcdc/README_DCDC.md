# Aerora DC-DC fix package

Order of use:

1. Answer POLLUTION_DEGREE, COATING and BARRIER_MM in section 0 of `DCDC_master_prompt.md`.
   Nothing downstream is decidable without them: pollution degree sets the barrier width,
   and the barrier width sets the floor plan.
2. Run `DCDC_master_prompt.md`. It covers the symbol/pinout fixes, the netclass restructure,
   the rule install, and the fab and mechanical settings.
3. Start with `Aerora_DCDC_Module.stage1.kicad_dru` (barrier only). Rename it to
   `Aerora_DCDC_Module.kicad_dru` to use it. Swap to the production file for stage 2.
4. Read `DESIGN_DECISIONS.md` (the prompt writes it). Eleven items there need an engineer,
   and several need simulation or a bench measurement, before any re-layout is worth starting.

Files:

| File | What it is |
|---|---|
| `DCDC_master_prompt.md` | The deterministic fix pass, plus the list of what it refuses to decide |
| `dcdc_netclass_map.json` | All 40 nets to 5 netclasses, with the spacing basis and its sources |
| `Aerora_DCDC_Module.kicad_dru` | Production rules: 550 V primary, the barrier, edges, width floors |
| `Aerora_DCDC_Module.stage1.kicad_dru` | Barrier only, so the safety item is not buried |

Two things to know before you trust any of it:

- I could not run KiCad in this session, so neither rule file has been through KiCad's own
  syntax check. Board Setup -> Design Rules -> Custom Rules checks it. Confirm your build
  accepts the `creepage` constraint.
- The NCP4305 and INA202 pin tables in section 4 of the prompt are from my earlier review and
  I could not re-verify them this session. The prompt tells the tool to check every pinout
  against the datasheet before rewiring, and to stop on any difference. Do not skip that.
