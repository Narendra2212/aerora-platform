# EngineeringOS workflows

`config/engineering-workflows.json` has 14 workflows. Starting one creates its tasks and their order, with your source revisions and inputs. Each run keeps the template revision that it used. No program starts until an agent is started.

| Workflow | Steps | Connectors besides Aerora | Gate | Waits for these requirements |
|---|---|---|---|---|
| `fusion-ansys-mass-controls` | 5 | fusion, structures, matlab, simulink | structural-review | Take-off mass, centre of gravity limits |
| `kicad-bom-firmware-sil-hil` | 5 | kicad, suppliers, simulink, debugger | electrical-review | Bench limits |
| `mechanical-change-impact` | 4 | fusion | cad-approval | |
| `fea-optimization` | 5 | fusion, structures, matlab | structural-review | Take-off mass |
| `cfd-study` | 4 | airflow | structural-review | |
| `electrical-power-verification` | 5 | kicad | electrical-review | Take-off mass |
| `stm32-build-test` | 4 | simulink | firmware-release | |
| `flight-dynamics-validation` | 4 | matlab, simulink | hil-testing | All three |
| `ros2-gazebo-simulation` | 3 | ros2, gazebo | | |
| `isaac-digital-twin` | 4 | simulation | | |
| `mil-sil-hil-campaign` | 5 | simulink | hil-testing | Bench limits |
| `fmea-reliability` | 4 | | certification-evidence | |
| `manufacturing-readiness` | 4 | fusion, kicad | manufacturing-readiness | |
| `certification-evidence` | 4 | | certification-evidence | Take-off mass |

**None of these has been run with real engineering programs.** Tests cover the order, blocking, review and release.

## Release gates

`config/engineering-gates.json` has nine gates: `cad-approval`, `structural-review`, `electrical-review`, `pcb-fabrication`, `firmware-release`, `hardware-flash`, `hil-testing`, `manufacturing-readiness` and `certification-evidence`.

A gate checks that every task is verified and current, the files are unchanged, the needed artifact types and specialists are there, an independent verification task is included where the gate needs one, its requirements are settled, and no tool call is open. Then a person types the gate's name.

A release is a record. It does not order, flash or energise anything, and no gate covers arming or flight.

## Change a workflow

Edit the JSON and raise its `revision`. Run `python scripts/validate_agent_pack.py`. Runs that exist keep their tasks.
