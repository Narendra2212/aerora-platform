# Aerora AD-P24 AI Engineering Rules

## Project

Company: Aerora Dynamics Private Limited

Aircraft:
Aerora AD-P24 AI-enabled industrial painting hexacopter

Aircraft baseline:
- MTOW: 24 kg
- Configuration: hexacopter
- Propulsion channels: 6
- Static thrust design target: >= 60 kgf total
- Nominal paint tank: 6 L
- Battery baseline: 14S 30 Ah
- Flight controller: STM32
- Companion computer: Jetson-class
- AI framework: TensorFlow
- CV framework: OpenCV
- Robotics: ROS 2
- Simulation: Isaac Sim 6.1 (synthetic data, AWS worker) + Gazebo Sim 6 / ROS 2 Humble (planning, AWS worker) + MATLAB/Simulink (controls)
- Cloud: AWS

---

# PRIMARY MISSION

Build a production-oriented AI infrastructure for autonomous industrial painting.

The AI system shall eventually support:

1. Surface detection and segmentation
2. Worker/person detection
3. Obstacle detection
4. Depth estimation / depth fusion
5. Surface geometry estimation
6. Surface-normal estimation
7. Paintable-area estimation
8. Stand-off estimation
9. Coverage estimation
10. Paint-process perception
11. Failure detection
12. Autonomous mission support

---

# ARCHITECTURE RULE

AI must NOT directly control motors.

The intended hierarchy is:

Sensors
    ↓
AI / perception
    ↓
ROS 2 perception layer
    ↓
World representation
    ↓
Constrained autonomy / mission planner
    ↓
Safety layer
    ↓
Flight controller
    ↓
ESC
    ↓
Motor

The STM32 flight controller remains responsible for deterministic flight stabilization and safety-critical control.

---

# AI SAFETY RULES

Never:

- directly command motors from an AI model
- bypass the flight controller
- disable failsafes
- change arming logic
- change safety limits without explicit human approval
- automatically enable paint release
- claim a model is flight-safe without evidence
- fabricate test results
- fabricate accuracy metrics
- fabricate regulatory approval

AI confidence must be represented explicitly.

Invalid or low-confidence perception must be handled as a system state.

---

# ENGINEERING RULES

Always:

1. Inspect the existing repository before modifying it.
2. Reuse working components.
3. Do not reinstall software unnecessarily.
4. Make small reversible changes.
5. Run tests after meaningful changes.
6. Record configuration versions.
7. Keep experiments reproducible.
8. Never silently change safety-critical parameters.
9. Explain destructive operations before executing them.
10. Prefer deterministic tooling over manual undocumented operations.

---

# DATA RULES

Dataset versions must be immutable.

Every dataset version should record:

- dataset ID
- source
- license
- collection method
- sensor
- timestamp
- labels
- preprocessing version
- train/validation/test split
- manifest
- quality status

Never mix test data into training data.

Prevent duplicate or near-duplicate leakage.

---

# MODEL RULES

Every model must have:

- model ID
- version
- Git commit
- dataset version
- training configuration
- framework version
- training seed
- metrics
- hardware
- inference latency
- memory usage
- known failure cases
- deployment target

Model lifecycle:

development
    ↓
evaluation
    ↓
candidate
    ↓
edge benchmark
    ↓
simulation
    ↓
HIL
    ↓
controlled field test
    ↓
approved release

No model may skip stages.

---

# DEFAULT AI STACK

Python 3.12 (Isaac Sim runtime and worker venv); ROS 2 Humble nodes run on the worker's system Python 3.10.
Code in adp24/ must stay compatible with 3.10-3.13.

TensorFlow
OpenCV
NumPy
SciPy
Pandas

Use additional dependencies only when there is a clear engineering reason.

---

# CLOUD RULES

AWS is for:

- dataset storage
- synthetic-data generation
- training
- evaluation
- experiment artifacts
- model artifacts
- MLOps

Aircraft flight must NOT depend on AWS connectivity.

Cloud credentials must never be committed to Git.

Use IAM least privilege.

Use budgets and automatic GPU shutdown.

---

# DOCUMENTATION RULE

Every major implementation must update documentation.

Every experiment must produce machine-readable metadata.

Every model release must have a model card.

Every dataset release must have a dataset card/manifest.

---

# HUMAN APPROVAL REQUIRED

Stop and ask for approval before:

- deleting large datasets
- deleting cloud resources
- modifying IAM permissions
- changing AWS budgets
- changing safety limits
- modifying flight-controller safety behavior
- changing autonomous-flight authority
- changing paint safety interlocks
- flashing physical aircraft
- arming aircraft
- conducting physical flight

---

# CODING STANDARD

Prefer:

- typed Python
- modular packages
- unit tests
- integration tests
- deterministic configuration
- YAML/JSON configuration
- structured logging
- clear error handling

Do not create giant monolithic scripts when a reusable module is appropriate.

---

# SUCCESS CRITERION

The final AI infrastructure should allow:

Data
→ validation
→ versioning
→ training
→ evaluation
→ benchmark
→ model registry
→ edge deployment
→ ROS 2
→ aircraft

with complete traceability.
---

# COMMAND CENTRE (v0.3)

The local machine only issues commands. All compute runs on the AWS GPU worker; S3 is authoritative.

- Start here: `docs/SETUP_GUIDE.md`, `docs/PHASE2_ARCHITECTURE.md`, `reports/current_artifact_inventory.md`.
- Operate via MCP tools (`aerora_status`, `adp24_worker`, `adp24_run_task`, `adp24_task_status`, `aws_artifacts`) or
  `tools\adp24.ps1` -> `tools/adp24ctl.py`. Never hand-craft SSM commands when a task exists.
- Worker power: MCP `adp24_worker` (state/start/stop) or `tools\adp24.ps1 worker start|stop|state`. Starting bills GPU
  time: only when the user asks. After `persist_isaac` (one-time) Isaac/workspace survive stops (`WORKER_PERSISTENCE=PERSISTED`).
- Phase 2 Step 1: task `step1` (clean v2 implementation, `simulation/isaac/scripts/phase2_step1_sensorized_v2.py`);
  legacy patch path in `tools/phase2/` (`Invoke-ADP24Phase2Step1.ps1`).
- Task success is the `ADP24_TASK_STATUS=` line of the S3 task log, never an exit code or SSM "Success".
- Validated publication (Step 2, synthetic datasets) is gated on the Phase 2 Step 1 `_VALIDATED.json` marker;
  use `--smoke` for trials (writes only to `experiments/smoke/`).
- Do not run `tools/bootstrap_adp24_realworld.ps1` (overwrites worker scripts). Check worker NVMe persistence
  (`worker_inventory`) before stopping the worker.
- Run `python -m pytest -m "not slow"` after changes to adp24/, tools/, remote/, training/, evaluation/.
