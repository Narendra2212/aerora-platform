---
name: fusion-parametric-cad
description: Create or update Fusion 360 parametric CAD in a controlled revision
---

# Fusion CAD workflow

1. Identify active document, data panel version, configuration, units, components and source hash.
2. Inspect sketches, constraints, parameters, bodies, joints, materials and feature health.
3. Create a copy/version.
4. Produce exact parameter change table and preconditions.
5. Obtain approval for source-model mutation.
6. Apply the smallest parameter/feature change.
7. Rebuild and read back the model; check failed features, interference, dimensions, mass, CG and inertia.
8. Export STEP only as a derived artifact; record export settings and hash.
9. Submit for independent design review.
