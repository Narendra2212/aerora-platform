FROM ros:jazzy-ros-base
ENV DEBIAN_FRONTEND=noninteractive
SHELL ["/bin/bash", "-c"]

RUN apt-get update && apt-get install -y --no-install-recommends     ros-jazzy-ros-gz-sim     ros-jazzy-ros-gz-bridge     ros-jazzy-ros-gz-image     ros-jazzy-ros-gz-point-cloud     python3-yaml     python3-jsonschema     && rm -rf /var/lib/apt/lists/*

WORKDIR /workspace/adp24
COPY simulation/gazebo/ /workspace/adp24/simulation/gazebo/
COPY simulation/common/ /workspace/adp24/simulation/common/
COPY simulation/configs/ /workspace/adp24/simulation/configs/

RUN mkdir -p /workspace/adp24/output
CMD ["bash", "-lc", "source /opt/ros/jazzy/setup.bash && echo 'AD-P24 Gazebo worker ready' && gz sim --versions"]
