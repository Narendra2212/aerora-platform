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
| Flight | Import of CSV, .tlog, .bin and .ulg logs with problem detection | Limits for your aircraft. |
| Team | Alerts, roles and a server on your network | People and their passwords |
| Ground station | Branch, pull request and CI state, build and test from the app | Licence review for QGroundControl. A first build on your computer. |
| AI agents | Six agents with approvals and a spending limit | A Claude sign-in and your limits |
| System design | Thrust, power, battery, flight time, rails, wires and pins | Your design values and a motor test |
| Analysis | Quick sums for strength, vibration, heat and wind. Connections for Ansys and OpenFOAM. | A licence for Ansys, OpenFOAM in WSL, and real material data |
| Test bench | Motor, battery and ESC data, approved flashing, hardware-in-the-loop tests, simulated flights with sensor and motor faults | Limits, a probe, a simulation mode in your firmware, and a first run on a real board |
| Purchasing | Live prices, orders, goods in, stock | DigiKey and Mouser keys, exchange rates. LCSC has no connection. |
| Production and fleet | Work instructions, signed steps, inspections, defects, maintenance, batteries | Your instructions, instruments and intervals |
| Software security | Component lists, licences, vulnerability check, signed releases | A licence review by a person |

## Next

1. Test each connection on your computer and correct the tool rules.
2. Settle the aircraft baseline (24 kg or 25 kg).
3. Add the fault inputs to the flight model, starting with the barometer.
4. Set the limits in `config/bench.json` and `config/hil.json`, then flash one board without propellers.
5. Run the Isaac Sim sensor check again on the GPU worker. The last one failed because of the scene, which is now corrected.
