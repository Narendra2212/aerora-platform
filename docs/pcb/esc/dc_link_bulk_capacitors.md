# DC-link bulk capacitors (CX1-CX8) - Prompt 17 findings

Requirement (design numbers): ripple RMS ~24 A at 60 A phase-peak and ~40 A at 100 A (M=0.9, cos phi 0.95). Formula check: ripple peaks near M=0.6 (26.7 A at 60 A pk, 44.6 A at 100 A pk). Need >=100 V rating and >=30 A RMS total at 30 kHz / 85 C with margin.

Existing parts: CX1-CX8 470uF, symbol Device:C_Polarized, footprint CCC_ESC_Custom_parts:CAP_Polaryzed (two 3x5 mm SMD pads, 7.5 mm centre pitch, for radial-can leads; body hangs off the board). No voltage field. CX2-CX7 sit on a ~16.6 mm pitch on the PCB, so only a 16 mm can fits side by side. CX11-CX32 470nF 1210, PSA FM32X474K251EGG (LCSC C192761), 250 V X7R +/-10% (datasheet has no DC-bias, ESR or ripple data).

Options (all verified from Nichicon UPW catalog CAT.8100N; mass UNVERIFIED for both):
- (i) UPW2A471MHD: 470uF 100V, 16x30.5 mm, Z<=0.076 ohm @100kHz 20C, 1310 mArms @105C/100kHz, lead pitch 7.5 mm. Frequency coefficient at >=10 kHz = 1.00. 8 pcs = 10.5 A (35% of 30 A).
- (ii) UPW2A102MHD: 1000uF 100V, 18x40 mm, Z<=0.047 ohm, 1520 mArms. Does NOT fit the 16.6 mm CX pitch (18 mm can). 8 pcs = 12.2 A (41%).
- No verified 100 V hybrid/polymer radial found: Panasonic hybrids stop at 80 V and 10 mm dia; Nichicon hybrid chart stops at 80 V (SMD).
- Conclusion: eight radial electrolytics cannot meet 30 A RMS; ~23 pieces of (i) at the 105 C rating (85 C multiplier UNVERIFIED). At 30 kHz the 22 MLCCs (about 10 uF nominal, bias derating UNVERIFIED) carry only a few percent of the ripple; they are an HF bank only.

VBUS divider: R14 360k over (R15 8k2 || R38 220k = 7.905k) = 46.54:1; 58.8 V -> 1.263 V on PA1; ADC full scale 153.6 V. Tolerance (1% parts) 1.239-1.289 V.

Regen/overvoltage: energy to lift the bus from 58.8 V to 100 V with 3.76 mF is only ~12 J. See chat report for the firmware rule and hardware recommendation.
