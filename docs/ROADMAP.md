# Roadmap

## What works now

| Area you asked for | In this version | Still needed |
|---|---|---|
| PCB design | KiCad checks, fabrication gate, live editing through Konnect | A test on your KiCad. Placement and routing still need Claude and your review. |
| 3D modelling | Fusion tools through the local add-in | A test on your Fusion. Compare it with Autodesk's own server. |
| Firmware | Simulink agent and MathWorks' MATLAB server | A test on your MATLAB. Code generation and flashing are not automated. |
| Isaac Sim on AWS | Worker control, scenes and data jobs | A first small run, with your approval, because it costs money. |
| Vision models | Training, evaluation and export jobs | A dataset and a first small training run |
| Planning and tracking | Tasks, milestones, issues, decisions, changes | Owners and due dates, which only you can set |
| Documentation | Documents, evidence, approvals, history | Word and PDF output |
| DGCA certification | 14 document groups, compliance matrix, evidence pack | The documents themselves. The current rules must be confirmed with the testing agency. |
| Ground station | Branch, pull request and CI state of the existing repository | Licence review for QGroundControl |

## Added after research

Tools for hardware companies commonly offer these, so they are included: requirement-to-test traceability, change requests, bill of materials with cost and mass totals, failure mode analysis with RPN, instrument calibration dates, release gates, a flight and incident log, a decision register and an audit log.

## Next

1. Test each connection on your computer and correct the tool rules.
2. Settle the open decisions, starting with the aircraft baseline (24 kg or 25 kg).
3. Word and PDF documents for DGCA, from the records.
4. Bill of materials import from KiCad and Fusion, and a weight and balance page.
5. Serial numbers and build records for each aircraft.
6. Software bill of materials and licence report.
7. Automatic code generation, and hardware-in-the-loop tests, with a person approving each flash.
8. A shared server for more than one user.
