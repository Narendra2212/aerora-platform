# AD-P24 AWS runbook

1. Confirm the G/VT quota is approved and greater than zero.
2. Launch an ephemeral GPU worker for Isaac Sim.
3. Launch a separate worker for ROS 2 + Gazebo.
4. Run the same common smoke scenario.
5. Write results to separate S3 prefixes.
6. Validate manifests and sensor artifacts.
7. Terminate workers.
8. Scale only after the smoke test passes.

Required tags:
Project=Aerora-ADP24
Environment=dev
Owner=Aerora-Dynamics
ManagedBy=ClaudeCode

Never modify the existing deeptech-outreach-production instance.
Never commit cloud credentials or NGC keys.
