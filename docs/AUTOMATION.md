# Automations

Everything here is on the **Automation** page. Claude can start the same work through the `aerora` connection. Changes and costs always wait for your approval.

## Check autopilot

Aerora looks at the files every minute. When a board, schematic or design rule file has changed and is no longer being saved, it runs KiCad's checks and compares the result with the last one.

- A new kind of error opens an issue. A known one updates its issue.
- An error that is gone marks its issue as **fixed**. You close it.
- An error that comes back reopens the issue. If you had closed it, a new one opens.

A changed flight model starts the firmware regression, once at least one scenario is set up.

## Board repairs

Ask Claude, for example: "Repair the clearance errors on the ESC board."

1. Aerora copies the design to a work folder. Claude edits only the copy.
2. KiCad checks the copy. It is refused if any kind of error increases, a part appears or disappears, or the design rules changed.
3. You approve. Close the design in KiCad first.
4. Aerora replaces the files and checks again. If the result is not better, the original comes back.

The originals stay in `reports/repair`. A clean check does not prove that the circuit is right: look at the change in KiCad.

## Firmware regression

`config/firmware_regression.json` holds seven scenarios: normal flight, barometer at zero, frozen barometer, GPS loss, link loss, motor failure and tether power loss. They cannot pass until you connect them to your model.

1. In a copy of the model, add a switch for each fault that a variable controls. Create the variable in the model workspace with the value 0. The file suggests the names.
2. Turn on signal logging for the signals to check, and give each one a unique name.
3. Fill in `variables` and `checks`:

```json
{
  "name": "Barometer reads zero",
  "about": "The barometer returns zero during hover. The aircraft must reject it and hold height",
  "fault": true,
  "stop_time": 60,
  "variables": [{"name": "AERORA_FAULT_BARO_ZERO", "value": 1}],
  "checks": [{"signal": "altitude_error", "label": "Height error (m)", "after": 20, "until": 60, "min": -1, "max": 1}]
}
```

The limits in this example are not a recommendation. A run changes nothing in the model. A scenario fails if the model does not use the variable, a signal is missing, or a value is not a number.

**Generate code** works only when all scenarios passed for exactly the current model and scenario file. Aerora never flashes an aircraft.

## Vision pipeline

1. Run a **smoke test** first. It proves that the steps work.
2. Run **create test set** once. This data is never used for training.
3. Run **train**. The new model is kept only if it passes the quality gates and beats the current mIoU on the fixed test set.

The run stops at the budget or the longest time, whichever comes first, and keeps ten minutes back for stopping the worker. The worker is stopped after a success, a failure, a stop by you, and when Aerora closes. If your computer loses power or its connection, the automatic stop on the worker itself ends it after 30 idle minutes or at the time limit, and Aerora checks again when it opens. The budget is an estimate from the list price of the worker. Storage and transfer are extra, so also set a budget alarm in AWS.

Steps 2 and 3 need a passed Isaac Sim sensor check (the simulator task `step1`). Aerora looks for it before it starts the worker, and refuses the run if it is missing. The smoke test does not need it.

A kept model is not approved for flight.

## Parametric CAD

1. In Fusion, create user parameters such as `arm_length` and use them in the sketches.
2. Add the same names under **CAD parameters**, with a value, a unit, a minimum and a maximum.
3. Open the design in Fusion and choose **Update the Fusion model**.

If a feature fails with the new values, the old ones come back. After a good update, mass and centre of gravity go to **Weight and balance**, and a STEP file is saved. Set the configurations of the new weight item once. The Fusion document stays unsaved until you save it.

## DGCA documents

**Draft all 14 documents** writes Word and PDF files. Each section shows your own text, matching records, or a marked gap. `GAPS.csv` lists all gaps. To fill a section, write in the group's document record:

```
## Pre-flight checklist
1. ...
```

Then draft again. The outline is a working outline, not an official DGCA format.

## Flight logs

The limits in `config/flight_analysis.json` are starting values. Set them for your aircraft. Each import says which checks the log had no data for. PX4 logs are not checked for vibration and motor output, because their scale depends on the setup.
