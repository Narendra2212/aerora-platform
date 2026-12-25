# Roadmap

## What works now

"Tested" means tested without the real tool, against stand-ins. Nothing here has run on your KiCad, Fusion, MATLAB or AWS yet.

| Area | In this version | Still needed |
|---|---|---|
| PCB design | Automatic checks with issue tracking, repair loop with undo, fabrication gate, live editing through Konnect | A test on your KiCad |
| 3D modelling | Fusion tools, parameter table with mass, centre of gravity and STEP export | The parameters in your Fusion design, and correct materials |
| Firmware | Simulink agent, fault regression, code generation only after a pass | Fault inputs, logged signals and limits for your model |
| Isaac Sim and vision | Data, training and evaluation in one approved run, with a budget and automatic stop | A smoke test, then the fixed test set |
| Planning | Weekly report, overdue tasks, blocked milestones | Owners, due dates, and links between milestones and tasks |
| Certification | Word and PDF drafts of the 14 groups, evidence pack, compliance matrix | The missing texts. The rules and the structure must be confirmed with the testing agency. |
| Production | Bill of materials import, weight and balance, serial numbers, build records | Costs, masses and positions of the parts |
| Flight | Import of CSV, .tlog and .ulg logs with problem detection | Limits for your aircraft. ArduPilot .bin logs must be converted first. |
| Team | Alerts, roles and a server on your network | People and their passwords |
| Ground station | Branch, pull request and CI state | Licence review for QGroundControl |

## Next

1. Test each connection on your computer and correct the tool rules.
2. Settle the aircraft baseline (24 kg or 25 kg).
3. Add the fault inputs to the flight model, starting with the barometer.
4. Hardware-in-the-loop tests, with a person approving each flash.
5. Software bill of materials and licence report.
