"""Aerora AD-P24 simulation, dataset and planning library.

Pure-Python core (numpy, optional pyyaml / pxr) shared by:
  * Phase 2 Step 2  environment + domain randomization   (adp24.scene)
  * Phase 2 Step 3  synthetic-data generator              (adp24.sensors, adp24.render, adp24.sample)
  * Phase 2 Step 4  dataset QA + splits                   (adp24.qa, adp24.dataset)
  * Phase 2 Step 5  one-command pipeline                  (adp24.pipeline)
  * Gazebo / ROS 2 LiDAR planning cores                   (adp24.planning)

Everything here is SIMULATION / SOFTWARE infrastructure. No value in this package is a
physical measurement; aircraft and sensor parameters are TARGET / ASSUMED unless a
verification record says otherwise. AI outputs never command motors.
"""

__version__ = "0.2.0"
PRODUCT_ID = "AD-P24"      # product identity - never change
USD_VEHICLE_PRIM = "AD_P24"  # USD-safe identifier only
