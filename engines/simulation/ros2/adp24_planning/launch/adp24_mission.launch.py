"""Launch the ros_gz bridge + AD-P24 mission node (requires `colcon build` of adp24_planning and the
adp24 library on PYTHONPATH via ADP24_RELEASE). The scripted path (simulation/gazebo/run_planning_mission.sh)
runs the same processes without colcon."""
import os

from launch import LaunchDescription
from launch.actions import ExecuteProcess
from launch_ros.actions import Node

BRIDGE = [
    "/adp24/lidar/points@sensor_msgs/msg/PointCloud2[ignition.msgs.PointCloudPacked",
    "/model/adp24/odometry@nav_msgs/msg/Odometry[ignition.msgs.Odometry",
    "/adp24/gazebo/command/twist@geometry_msgs/msg/Twist]ignition.msgs.Twist",
    "/adp24/enable@std_msgs/msg/Bool]ignition.msgs.Boolean",
    "/adp24/imu@sensor_msgs/msg/Imu[ignition.msgs.IMU",
    "/clock@rosgraph_msgs/msg/Clock[ignition.msgs.Clock",
]


def generate_launch_description():
    rel = os.environ.get("ADP24_RELEASE", ".")
    return LaunchDescription([
        ExecuteProcess(cmd=["ros2", "run", "ros_gz_bridge", "parameter_bridge"] + BRIDGE, output="screen"),
        Node(package="adp24_planning", executable="mission_node", output="screen",
             parameters=[{"planning_config": os.path.join(rel, "configs/phase2/planning.yaml"),
                          "sensors_config": os.path.join(rel, "configs/phase2/sensors.yaml"),
                          "report_path": os.environ.get("ADP24_MISSION_REPORT", "mission_node_report.json")}]),
    ])
