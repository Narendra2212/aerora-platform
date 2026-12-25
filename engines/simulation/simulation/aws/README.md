# AWS dual-simulation execution

Workers:
1. ROS 2 + Gazebo worker
2. Isaac Sim + Replicator GPU worker
3. TensorFlow training worker

S3 paths:
simulation/gazebo/
simulation/isaac/
synthetic/
manifests/
validation/
experiments/
reports/
logs/

The Windows PC is the control plane: Git + AWS CLI + Claude Code.
GPU workers are ephemeral and terminated after jobs.
