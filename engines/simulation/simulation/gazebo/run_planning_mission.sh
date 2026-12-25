#!/usr/bin/env bash
# =============================================================================
# AD-P24 Gazebo (ign gazebo 6 / Fortress) + ROS 2 Humble painting-mission run - SIMULATION ONLY.
#   run_planning_mission.sh <OUT_DIR> <SEED> <DURATION_S>
# Called by remote/adp24_task.sh (task gazebo_planning). Writes <OUT_DIR>/mission_report.json.
# STATUS: UNVERIFIED on the worker until the first run (world, model, bridge and plugin names target
# Gazebo Sim 6.18 / ros_gz Humble; see docs/PHASE2_ARCHITECTURE.md).
# =============================================================================
set -uo pipefail
OUT="${1:?out dir}"; SEED="${2:-1}"; DURATION="${3:-240}"
REL="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
mkdir -p "$OUT"
set +u; source /opt/ros/humble/setup.bash; set -u
PY=/usr/bin/python3
export ADP24_RELEASE="$REL" PYTHONPATH="$REL:${PYTHONPATH:-}"
export IGN_GAZEBO_RESOURCE_PATH="$REL/simulation/gazebo/models${IGN_GAZEBO_RESOURCE_PATH:+:$IGN_GAZEBO_RESOURCE_PATH}"
export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-42}"

echo "== versions"; ign gazebo --version 2>&1 | head -2; echo "ROS_DISTRO=$ROS_DISTRO"
"$PY" -c "import numpy, yaml; print('numpy', numpy.__version__)" || { echo "MISSION_ERROR=python deps missing"; exit 3; }
"$PY" "$REL/simulation/gazebo/models/generate_adp24_model.py" || exit 3
"$PY" -m adp24.planning.gazebo_eval make-world --seed "$SEED" --out "$OUT" || exit 3

FLAGS=(-s -r)
ign gazebo --help 2>&1 | grep -q -- '--headless-rendering' && FLAGS+=(--headless-rendering)
echo "IGN_FLAGS=${FLAGS[*]}"
PIDS=()
cleanup() {
    for p in "${PIDS[@]}"; do kill -INT "$p" 2>/dev/null; done
    sleep 5
    for p in "${PIDS[@]}"; do kill -TERM "$p" 2>/dev/null; done
    pkill -f "ign gazebo.*$OUT/world.sdf" 2>/dev/null
}
trap cleanup EXIT

ign gazebo "${FLAGS[@]}" "$OUT/world.sdf" > "$OUT/gazebo.log" 2>&1 &
PIDS+=($!)
sleep 15
ign topic -l > "$OUT/ign_topics.txt" 2>&1
grep -q "adp24/lidar/points" "$OUT/ign_topics.txt" || echo "WARN: lidar topic not listed yet"
ros2 run ros_gz_bridge parameter_bridge \
    /adp24/lidar/points@sensor_msgs/msg/PointCloud2[ignition.msgs.PointCloudPacked \
    /model/adp24/odometry@nav_msgs/msg/Odometry[ignition.msgs.Odometry \
    /adp24/gazebo/command/twist@geometry_msgs/msg/Twist]ignition.msgs.Twist \
    /adp24/enable@std_msgs/msg/Bool]ignition.msgs.Boolean \
    /clock@rosgraph_msgs/msg/Clock[ignition.msgs.Clock > "$OUT/bridge.log" 2>&1 &
PIDS+=($!)
sleep 5
"$PY" "$REL/ros2/adp24_planning/adp24_planning/mission_node.py" --ros-args \
    -p report_path:="$OUT/mission_node_report.json" \
    -p planning_config:="$REL/configs/phase2/planning.yaml" -p sensors_config:="$REL/configs/phase2/sensors.yaml" \
    > "$OUT/mission_node.log" 2>&1 &
MPID=$!
PIDS+=($MPID)

END=$(( $(date +%s) + DURATION ))
STATE=""
while [ "$(date +%s)" -lt "$END" ]; do
    sleep 5
    kill -0 "$MPID" 2>/dev/null || { echo "mission node exited"; break; }
    if [ -f "$OUT/mission_node_report.json" ]; then
        STATE="$("$PY" -c "import json;print(json.load(open('$OUT/mission_node_report.json'))['state'])" 2>/dev/null)"
        [ "$STATE" = "DONE" ] || [ "$STATE" = "ABORTED" ] && break
    fi
done
echo "NODE_STATE=${STATE:-RUNNING_AT_TIMEOUT}"
kill -INT "$MPID" 2>/dev/null; sleep 3
tail -n 20 "$OUT/mission_node.log"
"$PY" -m adp24.planning.gazebo_eval score --scene "$OUT/scene_spec.json" --report "$OUT/mission_node_report.json" \
    --out "$OUT/mission_report.json"
RC=$?
cat "$OUT/mission_report.json" | head -40
exit $RC
