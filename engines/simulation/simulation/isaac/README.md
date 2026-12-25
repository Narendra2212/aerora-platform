# AD-P24 Isaac Sim

Phase 1 creates a parameterized USD skeleton for the Aerora AD-P24:
- 24 kg MTOW target
- 6 rotor positions
- 60 kgf total static-thrust target
- 14S 30 Ah battery configuration documented in YAML
- 6 L paint tank
- two-channel paint-system placeholder
- landing gear
- industrial concrete wall
- basic RGB camera placeholder

The geometry is an engineering scaffold, not a validated aircraft model.
Do not use it for physical flight decisions.

AWS execution uses the native Isaac Sim Python launcher:
`python.sh simulation/isaac/scripts/adp24_scene.py --headless`

Isaac Sim supports headless `SimulationApp` workflows and standalone Python automation.
See NVIDIA Isaac Sim 6.1 documentation for SimulationApp and standalone scripting.
