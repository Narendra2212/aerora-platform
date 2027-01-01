---
name: isaac-sim-workflow
description: Build and validate Isaac Sim scenes, assets, sensors and synthetic data
---

# Isaac Sim workflow

1. Determine whether the connector is documentation-only or controls a live simulator.
2. Verify Isaac Sim build, extension versions, GPU/driver compatibility, USD stage and asset hashes.
3. Import approved CAD/URDF/USD asset copies; preserve source geometry.
4. Configure transforms, materials, sensors, physics and environment.
5. Run smoke test before long jobs.
6. Verify frame rates, sensor outputs, physics settings and scene stability.
7. Keep synthetic data labels/schema and train/validation/test splits reproducible.
8. Track AWS worker cost, runtime, artifacts and auto-stop.
9. Sim-to-real claims require physical validation evidence.
