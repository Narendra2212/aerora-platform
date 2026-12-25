# Propulsion inputs — working choice

Generated 2026-09-20. Docs-only; the schematic was not read or touched for this file. All figures in this document are estimates or vendor-listing transcriptions, not measurements — nothing here should be treated as verified until checked against the actual T-Motor datasheet and bench data.

## Prompt 22 correction notice — SUPERSEDED (wrong by √3), see Prompt 23 notice below

Section 4's modulation index (and, downstream, part of the phase-current reasoning in Section 5) used a normalization that does not match the `Ipk = 1.155 × Ibat / (m × cos φ)` formula. Both original sections are kept below, retitled **"superseded"**, and replaced by corrected **4′** and **5′** sections. See 4′'s lead-in for the exact derivation of what was wrong and why. Sections 1, 2 (except the modulation-index bullet), and 3 are unaffected — the ERPM/frequency/sample-count numbers never depended on modulation index and are unchanged.

## Prompt 23 correction notice

Prompt 22's fix (sections 4′/5′) was itself wrong, by a factor of √3: it treated V_bemf,peak = RPM/KV as the **line-to-neutral (phase)** back-EMF, when — given that KV is defined as RPM per volt of DC bus — RPM/KV is actually the **line-to-line (DC-equivalent)** back-EMF. The true phase (line-to-neutral) peak back-EMF is **RPM / (√3 × KV)**. This is confirmed algebraically against VESC's own flux-linkage relation λ = 60 / (√3 × 2π × KV × pole_pairs): substituting λ into the standard PMSM relation V_phase,peak = pole_pairs × ω_mech × λ reduces exactly to RPM/(√3×KV) for all three RPM points checked (2700, 3800, 5500) — see the worked derivation in Section 4″. Sections 4′ and 5′ are kept below, retitled **"SUPERSEDED (wrong by √3)"**, and replaced by corrected **4″** and **5″** sections.

## 1. Motor and propeller — vendor listing (verify against the T-Motor datasheet)

| Parameter | Value | Source |
|---|---|---|
| Motor | T-Motor MN701-S | vendor listing, verify against the T-Motor datasheet |
| KV | 135 RPM/V | vendor listing, verify against the T-Motor datasheet |
| Winding / pole configuration | 24N28P (14 pole pairs) | vendor listing, verify against the T-Motor datasheet |
| Rated voltage | 6–12S | vendor listing, verify against the T-Motor datasheet |
| Peak current | 42 A (180 s) | vendor listing, verify against the T-Motor datasheet |
| Max power | 1900 W | vendor listing, verify against the T-Motor datasheet |
| Internal resistance | 94 mΩ (phase vs line-to-line not stated by vendor — UNVERIFIED which) | vendor listing, verify against the T-Motor datasheet |
| Mass | 350 g | vendor listing, verify against the T-Motor datasheet |
| Recommended propeller | 24–26 in | vendor listing, verify against the T-Motor datasheet |
| Working propeller | MF2614, 26.4 in (note: "MF2614" naming conventionally reads 26 in diameter × 14 in pitch — the "26.4 in" figure as given is transcribed as-is; this apparent inconsistency is not resolved here) | vendor listing, verify against the T-Motor datasheet |
| Recommended thrust range | 2.8–5 kg at 2700–3800 RPM | vendor listing, verify against the T-Motor datasheet |
| Max thrust | ~9.7 kg | vendor listing, verify against the T-Motor datasheet |
| Bus voltage | **14S pack or regulated bus, nominal 48 V, range 42–58.8 V** (per Prompt 23) | working figure |

The 6-motor, 24 kg MTOW hexacopter implies 4.0 kg thrust per motor at hover (24 kg / 6), which is the "hover" operating point used throughout this document.

## 2. Method and assumptions (read before the tables)

- **ERPM** = mechanical RPM × pole pairs (14). This is the standard VESC/FOC-firmware convention.
- **Electrical frequency** f_e = ERPM / 60.
- **PWM samples per electrical cycle** = f_PWM / f_e.
- **Modulation index** M = 2 × V_bemf,peak / V_bus, where V_bemf,peak = RPM / KV. This is a **back-EMF-only** approximation: it ignores resistive (I·R) and reactive (I·X) volt-drop, so it is a *lower bound* on the modulation actually required under load — the real number will be somewhat higher, especially at high current. M = 1 is the maximum linear sinusoidal-PWM output; SVPWM extends the usable linear range to roughly M ≈ 1.15 before overmodulation. Both are UNVERIFIED-precision approximations, not a full FOC voltage-loop calculation.
- **Phase-current peak estimate** (hover, 2:1, 2.5:1 thrust cases): no vendor RPM/Power/Thrust curve exists beyond the two range-endpoints and headline max-power/max-thrust figures, so a propeller-affinity-law estimate was built and every assumption is stated explicitly:
  1. Hover RPM at 4.0 kg thrust is linearly interpolated between the vendor's two stated points (2700 RPM → 2.8 kg, 3800 RPM → 5.0 kg): **3300 RPM**. (A thrust ∝ RPM² square-law fit through the same two points gives 3227–3399 RPM depending on which endpoint is used as anchor — linear interpolation was kept for transparency since the vendor's own two-point curve isn't perfectly square-law consistent either.)
  2. From the 3300 RPM hover anchor, the "2:1" (8 kg) and "2.5:1" (10 kg) thrust cases use the propeller affinity law thrust ∝ RPM² to get RPM, then power ∝ RPM³ to get mechanical power. The RPM³ proportionality constant is fixed by **assuming** the vendor's "max power 1900 W" occurs at the "max ERPM" input of 5500 RPM — this pairing is **not a vendor-stated fact**, it is an assumption made to close the equations, and is UNVERIFIED.
  3. Mechanical-to-electrical power uses an assumed combined motor+ESC efficiency of **85%** — a typical figure for this class of system, not a measured or vendor value. UNVERIFIED.
  4. Electrical power is converted to phase current assuming ideal field-oriented control with current fully aligned to back-EMF (cos φ ≈ 1): P_elec = 1.5 × V_bemf,peak × I_phase,peak. Real current will be higher than this ideal figure because cos φ < 1 in practice and because resistive/reactive drop increases the required terminal voltage (and therefore current for the same torque) as speed and load rise.
  5. This methodology's own 2.5:1 case (10 kg, near the vendor's ~9.7 kg max-thrust rating) predicts an electrical power of 1908 W — almost exactly the vendor's 1900 W max-power rating, which is a reasonable internal consistency check on the assumptions above, but this is expected almost by construction (assumption 2 pinned the curve to reproduce that number near this RPM) rather than independent confirmation.
  - **Bottom line: every phase-current figure below is a derived estimate stacked on four unverified assumptions, not a vendor or bench number.** Treat it as an order-of-magnitude planning figure only.

## 3. ERPM, electrical frequency, and PWM sample count (independent of bus voltage)

| RPM | ERPM | Electrical freq | Samples/cycle @20 kHz | Samples/cycle @30 kHz | Samples/cycle @40 kHz |
|---|---|---|---|---|---|
| 2700 (hover range low) | 37,800 | 630.0 Hz | 31.75 | 47.62 | 63.49 |
| 3800 (hover range high) | 53,200 | 886.7 Hz | 22.56 | 33.83 | 45.11 |
| 5500 (max, given) | **77,000** | 1283.3 Hz | **15.58** | 23.38 | 31.17 |

**BLOCKER-CANDIDATE — 5500 RPM: ERPM = 77,000, exceeds the 65,000 ERPM ceiling.** Reason: above the stated ERPM limit, sensorless/FOC commutation and observer performance are not assured.

**BLOCKER-CANDIDATE — 5500 RPM at 20 kHz PWM: 15.58 samples per electrical cycle, below the 20-sample floor.** Reason: too few PWM samples per electrical cycle at this switching frequency for reliable current-loop/observer resolution at this speed.

(2700 RPM and 3800 RPM stay clear of both criteria at all three PWM frequencies.)

## 4 (SUPERSEDED by Prompt 22 — see 4′ below). Modulation index by bus voltage

M = 2 × (RPM/KV) / V_bus. Values above ≈1.15 mean the back-EMF alone (before any resistive/reactive margin) already exceeds the SVPWM linear output ceiling at that bus voltage — i.e., that RPM is not reachable at that voltage under this approximation.

| Bus voltage | M @ 2700 RPM | M @ 3800 RPM | M @ 5500 RPM |
|---|---|---|---|
| 46.2 V (14S min under load) | 0.866 | 1.219 | 1.764 |
| 48 V (12S nominal) | 0.833 | 1.173 | 1.698 |
| 51.8 V (14S nominal) | 0.772 | 1.087 | 1.573 |
| 58.8 V (14S max) | 0.680 | 0.957 | 1.386 |

*(Superseded — see 4′. This table used M normalized to Vbus/2, which is a legitimate power-electronics definition on its own, but it is not the normalization the project's `Ipk = 1.155 × Ibat/(m·cosφ)` formula expects.)*

## 4′ (SUPERSEDED, wrong by √3 — see 4″ below). Modulation index by bus voltage — corrected (Prompt 22)

**Where the error was.** Three different formulas are in play, and they are related by simple constant factors — the numbers weren't randomly wrong, they were consistently using the wrong normalization for the intended downstream formula. Worked for one case, RPM = 5500, Vbus = 58.8 V, KV = 135 RPM/V:

1. **V_bemf,peak = RPM / KV = 5500 / 135 = 40.7407 V** (peak line-to-neutral back-EMF magnitude, ignoring resistive/reactive drop — same in all three formulas below).
2. **My original Section 4:** M = 2 × V_bemf,peak / Vbus = 2 × 40.7407 / 58.8 = **1.3857**. This is the standard textbook modulation index normalized to **Vbus/2** (M = V_phase,peak / (Vbus/2)); its ceiling is 1.0 for plain sinusoidal PWM and 2/√3 ≈ **1.1547** for SVPWM. This definition is internally correct on its own terms, but it is not what the `1.155×` current formula expects.
3. **The prompt's check formula:** m = RPM / (KV × Vbus) = 5500 / (135 × 58.8) = **0.6929** — exactly **M / 2**. This is algebraically equivalent to m = V_phase,peak / Vbus (normalized to the *full* bus voltage, not half of it). It is a reasonable quick sanity-check number (it is, in fact, the informal "RPM ≈ KV × Vbus at full throttle" hobbyist rule of thumb, inverted), but on its own it does not carry a standard 1.0/1.1547 ceiling — to mean the same physical SVPWM limit, it would need a ceiling of 0.5 / 0.5774 (half of the usual figures), not 1.0/1.1547.
4. **The normalization the `1.155×` formula actually needs**, derived from power balance (P_dc = P_ac, i.e. Vbus × I_bat = 1.5 × V_phase,peak × I_phase,peak × cos φ) and substituting V_phase,peak = m′ × (Vbus/√3): the algebra gives I_bat = (√3/2) × m′ × I_phase,peak × cos φ, i.e. **I_phase,peak = 1.1547 × I_bat / (m′ × cos φ)** — exactly the formula given in this prompt, when **m′ = V_phase,peak / (Vbus/√3) = √3 × RPM / (KV × Vbus)**, with ceiling exactly **1.0** at the SVPWM boundary.
   - m′ = √3 × 40.7407 / 58.8 = 1.73205 × 40.7407 / 58.8 = **1.2001**.
   - Relationships, all confirmed numerically: m′ = √3 × (prompt's check m) = (√3/2) × (my original M).

**Answer to item 2:** my original Section 4 used **M normalized to Vbus/2** (ceiling 1.0 sine / 1.1547 SVPWM) — a valid convention, but not the one paired with the `1.155×` current formula. The corrected convention used from here on is **m′ normalized to Vbus/√3, ceiling 1.0**, which is the one the current formula requires; it is a third value, distinct from both my original M and the prompt's own quick-check m (though all three move together and cross the same physical SVPWM boundary, just labelled with different numeric ceilings).

| Bus voltage | m′ @ 2700 RPM | m′ @ 3800 RPM | m′ @ 5500 RPM |
|---|---|---|---|
| 46.2 V (14S min under load) | 0.7498 | 1.0553 | 1.5274 |
| 48 V (12S nominal) | 0.7217 | 1.0157 | 1.4701 |
| 51.8 V (14S nominal) | 0.6687 | 0.9412 | 1.3623 |
| 58.8 V (14S max) | 0.5891 | 0.8292 | 1.2001 |

Ceiling is **1.0** (SVPWM boundary) in this corrected convention.

**Observation (superseded by Section 4″ — this conclusion does not survive the √3 correction):** ~~at every one of the four listed bus voltages, m′ at 5500 RPM exceeds 1.0 — this RPM appears voltage-limited...~~ See Section 4″: with the corrected phase back-EMF, no case in the table exceeds the ceiling.

## 4″. Modulation index by bus voltage — corrected (Prompt 23, replaces 4′)

**What was wrong in 4′.** RPM/KV (=40.7407 V at 5500 RPM) was treated as the *line-to-neutral* peak back-EMF. It is not — because KV is defined as RPM per volt of **DC bus**, RPM/KV is the **line-to-line (DC-equivalent)** back-EMF. The true phase (line-to-neutral) peak back-EMF is smaller by √3: **V_phase,peak = RPM / (√3 × KV)**.

**Confirmation against VESC's flux-linkage relation.** λ = 60 / (√3 × 2π × KV × pole_pairs) = 60/(1.73205 × 6.28319 × 135 × 14) = **2.9171 × 10⁻³ Wb**. The standard PMSM relation V_phase,peak = pole_pairs × ω_mech × λ, with ω_mech = 2π×RPM/60, reduces algebraically to RPM/(√3×KV) — verified numerically for all three RPM points (2700 → 11.5470 V both ways, 3800 → 16.2513 V both ways, 5500 → 23.5217 V both ways; exact match to floating-point precision).

**Worked case, RPM = 5500, Vbus = 58.8 V:**
1. V_phase,peak = RPM/(√3×KV) = 5500/(1.73205×135) = **23.5217 V** (was 40.7407 V in 4′ — the √3 error).
2. m′ = V_phase,peak/(Vbus/√3) = 23.5217/(58.8/1.73205) = **0.6929**.
3. Equivalently, m′ = RPM/(KV×Vbus) = 5500/(135×58.8) = **0.6929** — matches the expected checkpoint exactly, and shows the two forms of the formula are algebraically identical.
4. Ceiling is **1.0** at the SVPWM boundary (unchanged from 4′'s stated ceiling — only V_phase,peak was wrong, not the ceiling convention).

| Bus voltage | m′ @ 2700 RPM | m′ @ 3800 RPM | m′ @ 5500 RPM |
|---|---|---|---|
| 46.2 V | 0.4329 | 0.6093 | 0.8818 |
| 48 V | 0.4167 | 0.5864 | 0.8488 |
| 51.8 V | 0.3861 | 0.5434 | 0.7865 |
| 58.8 V | 0.3401 | 0.4787 | 0.6929 |

**Every value in the table is below the 1.0 ceiling.** The highest is 0.8818 (5500 RPM at 46.2 V), still with ~12% headroom. **The Prompt-22 voltage-limit observation is withdrawn**: at this KV, none of 2700/3800/5500 RPM is voltage-limited at any of the four candidate bus voltages, under this back-EMF-only approximation (still no resistive/reactive margin included, so real headroom will be somewhat less than shown).

## 5 (SUPERSEDED by Prompt 22 — see 5′ below). Phase-current peak estimates (hover, 2:1, 2.5:1 thrust)

| Case | Thrust/motor | Estimated RPM | Est. mechanical power | Est. electrical power | V_bemf,peak | **Est. phase-current peak** |
|---|---|---|---|---|---|---|
| Hover (1:1) | 4.0 kg | 3300 | 410 W | 483 W | 24.4 V | **13.2 A** |
| 2:1 | 8.0 kg | 4667 | 1161 W | 1366 W | 34.6 V | **26.3 A** |
| 2.5:1 | 10.0 kg | 5218 | 1622 W | 1909 W | 38.6 V | **32.9 A** |

*(Superseded — see 5′. This table assumed ideal cos φ ≈ 1; the corrected version below applies cos φ = 0.95 as specified and derives current via the battery-current route instead.)*

## 5′ (SUPERSEDED, wrong by √3 — see 5″ below). Phase-current peak estimates — corrected (Prompt 22)

**Formula:** I_phase,peak = 1.155 × I_bat / (m′ × cos φ), cos φ = 0.95, using the same estimated RPM and estimated electrical power (I_bat = P_elec / Vbus) as Section 2/5 — those mechanical-power estimates did not depend on modulation index and are unchanged. m′ is the corrected modulation index from Section 4′, evaluated at each case's own RPM.

A useful internal check: I_bat = P_elec/Vbus and m′ ∝ 1/Vbus (both scale the same way with bus voltage), so **Vbus cancels out of the Ipk formula** — the phase-current peak for a given mechanical operating point (RPM, power) works out the same regardless of which bus voltage is chosen, which is physically sensible (current is set by the torque/speed the motor must produce, not by which pack voltage happens to be feeding it; bus voltage instead determines whether that RPM is *reachable*, per Section 4′). The table below is filled in per the requested bus-voltage columns to make this verifiable directly rather than just asserted.

| Case | Thrust/motor | RPM | Vbus = 46.2 V | Vbus = 48 V | Vbus = 51.8 V | Vbus = 58.8 V |
|---|---|---|---|---|---|---|
| Hover (1:1) | 4.0 kg | 3300 | **13.87 A** | **13.87 A** | **13.87 A** | **13.87 A** |
| 2:1 | 8.0 kg | 4667 | **27.73 A** | **27.73 A** | **27.73 A** | **27.73 A** |
| 2.5:1 | 10.0 kg | 5218 | **34.66 A** | **34.66 A** | **34.66 A** | **34.66 A** |

(Shown to 2 decimal places to make the voltage-independence visible; treat as ±10–15% given the stacked assumptions in Section 2 — efficiency, the power-curve anchor, and the propeller-affinity extrapolation are all still in effect here.)

**Fit against the ESC planning window (60–75 A continuous, 100 A peak, per motor):** all three cases sit well inside the window, with wide margin even at the 2.5:1 (10 kg, above the vendor's own ~9.7 kg max-thrust rating) case — 34.7 A peak is under half the continuous-current floor, let alone the 100 A peak ceiling.

Note for consistency: applying cos φ = 0.95 here (as specified) instead of the superseded Section 5's ideal cos φ ≈ 1 accounts for essentially the entire numeric difference between the two tables (new/old ≈ 1/0.95 ≈ 1.053 in every case) — the underlying physics (mechanical power ÷ back-EMF ÷ 1.5) was already consistent between the superseded and corrected versions; only the explicit power-factor derating and the Section-4 normalization needed fixing.

*(Superseded by 5″: the √3 error in V_phase,peak carried through here too, making every current in this table too low by a factor of √3.)*

## 5″. Phase-current peak estimates — corrected (Prompt 23, replaces 5′)

**Formula:** I_phase,peak = P_elec / (1.5 × V_phase,peak × cos φ), cos φ = 0.95, V_phase,peak = RPM / (√3 × KV). Mechanical/electrical power estimates (Section 2) are unchanged.

| Case | RPM | P_elec | V_phase,peak | **Ipk (power method)** |
|---|---|---|---|---|
| Hover (1:1, 4.0 kg) | 3300 | 483 W | 14.113 V | **24.02 A** |
| 2:1 (8.0 kg) | 4667 | 1366 W | 19.959 V | **48.01 A** |
| 2.5:1 (10.0 kg) | 5218 | 1909 W | 22.316 V | **60.02 A** |

Matches the expected ~24/48/60 A checkpoint.

**Cross-check via torque**, as requested — torque = P_mech/ω_mech, then I_pk = torque / (1.5 × pole_pairs × λ), λ = 2.9171×10⁻³ Wb (Section 4″):

| Case | P_mech | ω_mech (rad/s) | Torque | **Ipk (torque method)** |
|---|---|---|---|---|
| Hover | 410 W | 345.575 | 1.1876 N·m | **19.39 A** |
| 2:1 | 1161 W | 488.727 | 2.3751 N·m | **38.77 A** |
| 2.5:1 | 1622 W | 546.428 | 2.9687 N·m | **48.46 A** |

**Reconciling the two methods.** The torque method is lower than the power method by exactly the same factor in all three cases: 24.02/19.39 = 1.2388; 48.01/38.77 = 1.2384; 60.02/48.46 = 1.2384. This equals 1/(η × cos φ) = 1/(0.85 × 0.95) = **1.2384** to four figures. That is expected, not a discrepancy: the torque method uses P_mech directly with no cos φ term (an idealized, loss-free Iq-only current), while the power method uses P_elec = P_mech/η (Section 2's assumed 85% motor+ESC efficiency) together with the cos φ = 0.95 derating — so the power method's figure already carries both the assumed electrical losses and the phase-alignment derating that the torque method leaves out. **The power-method column (24/48/60 A) is the one to use as the planning figure**, since it is the one that answers "how much current actually flows in the phase wires," including the assumed loss and power-factor margin; the torque method is retained here purely as the requested independent cross-check on the underlying mechanical-to-electrical conversion, not as a competing estimate.

## Item 3 — battery-side current at 48 V vs. the vendor's 42 A (180 s) peak rating

I_bat = P_elec / 48 V:

| Case | P_elec | **I_bat @ 48 V** | vs. vendor 42 A (180 s) peak |
|---|---|---|---|
| Hover | 483 W | **10.06 A** | well within |
| 2:1 | 1366 W | **28.45 A** | within, ~68% of rating |
| 2.5:1 | 1909 W | **39.76 A** | within, ~95% of rating — little margin left |

The 2.5:1 (10 kg thrust, above the vendor's own ~9.7 kg max-thrust figure) case draws battery current within about 5% of the vendor's 180-second peak rating. Given every number here rests on the stacked assumptions in Section 2 (85% efficiency, the propeller-affinity extrapolation, and the 1900 W-at-5500-RPM power-curve anchor), this is close enough that it should be treated as "at or near the vendor's peak rating," not comfortably clear of it.

## 6. Summary of blockers found (rewritten, Prompt 23)

Per the prompt's two defined criteria only (ERPM > 65,000; PWM samples/cycle < 20) — unaffected by either modulation-index correction, since neither criterion depends on modulation index:

- **5500 RPM (the "max ERPM" input): BLOCKER-CANDIDATE on both counts, and stays a bench-test item** — ERPM 77,000 exceeds the 65,000 ceiling, and at 20 kHz PWM it also falls to 15.58 samples/cycle (below 20). At 30 kHz and 40 kHz the sample count alone would clear 20, but the ERPM ceiling breach applies regardless of PWM frequency. This flag is about commutation/observer performance at high electrical frequency, not about voltage headroom, and is independent of the correction below.
- **2700 RPM and 3800 RPM: no BLOCKER-CANDIDATE** under either defined criterion, at any of the three PWM frequencies checked.
- **The Prompt-22 voltage-limit observation is WITHDRAWN.** It was built on the √3 back-EMF error (Sections 4′/5′). With the corrected phase back-EMF (Section 4″), none of 2700/3800/5500 RPM is voltage-limited at 46.2 V, 48 V, 51.8 V, or 58.8 V — the highest modulation index in the corrected table is 0.882 (5500 RPM at 46.2 V), still under the 1.0 ceiling. There is no voltage-headroom finding to report for this motor/KV/bus combination.
- **New item from this pass:** the 2.5:1 (10 kg) battery-current cross-check at 48 V (Section "Item 3") comes out to ~39.76 A, within about 5% of the vendor's 42 A/180 s peak rating — worth watching, though not one of the two formally defined BLOCKER-CANDIDATE criteria and not labelled as one here.
- No fix is proposed for any of the above, per instruction.
