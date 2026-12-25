#!/usr/bin/env python3
"""AD-P24 painting-mission node (ROS 2 Humble).

Wraps adp24.planning.core.MissionManager (the same logic regression-tested offline by
adp24.planning.sim_mission):
  LiDAR PointCloud2 + odometry -> survey -> RANSAC wall -> coverage plan -> safety monitor -> SIM follower

Subscribes:
  /adp24/lidar/points            sensor_msgs/PointCloud2   (Gazebo gpu_lidar via ros_gz_bridge; lidar frame)
  /model/adp24/odometry          nav_msgs/Odometry         (world pose of the AD-P24 base link)
  /adp24/perception/person_points sensor_msgs/PointCloud2  (optional, world frame; from a perception node)
Publishes:
  /adp24/gazebo/command/twist    geometry_msgs/Twist       SIMULATION-ONLY velocity set-point (body frame)
  /adp24/enable                  std_msgs/Bool             enables Gazebo's velocity controller
  /adp24/mission/state           std_msgs/String           JSON: state, events, safety
  /adp24/mission/path            nav_msgs/Path             planned coverage path (world)
  /adp24/safety/abort            std_msgs/Bool
  /adp24/paint/enable            std_msgs/Bool             ALWAYS False unless planning.yaml AND a human enable allow it
Parameters:
  planning_config (path), sensors_config (path), lidar_mount (x,y,z,yaw,pitch,roll body->lidar),
  report_path (JSON written on DONE/ABORTED/shutdown), rate_hz

SIMULATION ONLY. This node is not flight software and must never be connected to a real autopilot.
"""
import json
import math
import os
import sys
import time

import numpy as np
import rclpy
from geometry_msgs.msg import PoseStamped, Twist
from nav_msgs.msg import Odometry, Path
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import PointCloud2
from std_msgs.msg import Bool, String

sys.path.insert(0, os.environ.get("ADP24_RELEASE", os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))))
from adp24.config import load_config  # noqa: E402
from adp24.planning.core import MissionManager  # noqa: E402
from adp24.scene.spec import rot_zyx  # noqa: E402

_DT = {1: np.int8, 2: np.uint8, 3: np.int16, 4: np.uint16, 5: np.int32, 6: np.uint32, 7: np.float32, 8: np.float64}


def cloud_xyz(msg: PointCloud2) -> np.ndarray:
    """PointCloud2 -> (N,3) float64 (finite points only). No sensor_msgs_py dependency."""
    f = {x.name: x for x in msg.fields}
    if not all(k in f for k in ("x", "y", "z")):
        return np.zeros((0, 3))
    n = msg.width * msg.height
    if n == 0:
        return np.zeros((0, 3))
    dt = np.dtype({"names": ["x", "y", "z"], "formats": [_DT[f[k].datatype] for k in "xyz"],
                   "offsets": [f[k].offset for k in "xyz"], "itemsize": msg.point_step})
    if msg.is_bigendian:
        dt = dt.newbyteorder(">")
    a = np.frombuffer(bytes(msg.data), dtype=dt, count=n)
    p = np.stack([a["x"], a["y"], a["z"]], 1).astype(np.float64)
    return p[np.isfinite(p).all(1)]


def quat_to_R(q) -> np.ndarray:
    w, x, y, z = q.w, q.x, q.y, q.z
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


class MissionNode(Node):
    def __init__(self):
        super().__init__("adp24_mission")
        rel = os.environ.get("ADP24_RELEASE", ".")
        self.declare_parameter("planning_config", os.path.join(rel, "configs/phase2/planning.yaml"))
        self.declare_parameter("sensors_config", os.path.join(rel, "configs/phase2/sensors.yaml"))
        self.declare_parameter("lidar_mount", [0.0, 0.0, 0.22, 0.0, 0.0, 0.0])
        self.declare_parameter("report_path", "mission_node_report.json")
        self.declare_parameter("rate_hz", 10.0)
        self.cfg = load_config(self.get_parameter("planning_config").value)
        scfg = load_config(self.get_parameter("sensors_config").value)
        m = list(self.get_parameter("lidar_mount").value)
        self.R_mount = rot_zyx(math.radians(m[3]), math.radians(m[4]), math.radians(m[5]))
        self.t_mount = np.array(m[:3])
        self.mm = MissionManager(self.cfg, lidar_vfov_max_deg=float(scfg["lidar"]["vertical_fov_deg"][1]))
        self.pose = None
        self.cloud = None
        self.cloud_t = 0.0
        self.persons = None
        self.t0 = time.time()
        self.create_subscription(PointCloud2, "/adp24/lidar/points", self.on_cloud, qos_profile_sensor_data)
        self.create_subscription(Odometry, "/model/adp24/odometry", self.on_odom, 10)
        self.create_subscription(PointCloud2, "/adp24/perception/person_points", self.on_persons, 10)
        self.pub_cmd = self.create_publisher(Twist, "/adp24/gazebo/command/twist", 10)
        self.pub_en = self.create_publisher(Bool, "/adp24/enable", 10)
        self.pub_state = self.create_publisher(String, "/adp24/mission/state", 10)
        self.pub_path = self.create_publisher(Path, "/adp24/mission/path", 1)
        self.pub_abort = self.create_publisher(Bool, "/adp24/safety/abort", 10)
        self.pub_paint = self.create_publisher(Bool, "/adp24/paint/enable", 10)
        self.track = []
        self.path_sent = False
        self.create_timer(1.0 / float(self.get_parameter("rate_hz").value), self.tick)
        self.get_logger().info("AD-P24 mission node up (SIMULATION ONLY)")

    def on_odom(self, msg: Odometry):
        p, q = msg.pose.pose.position, msg.pose.pose.orientation
        self.pose = (np.array([p.x, p.y, p.z]), quat_to_R(q))

    def on_cloud(self, msg: PointCloud2):
        self.cloud = cloud_xyz(msg)
        self.cloud_t = time.time()

    def on_persons(self, msg: PointCloud2):
        self.persons = cloud_xyz(msg)

    def tick(self):
        en = Bool()
        en.data = True
        self.pub_en.publish(en)
        paint = Bool()
        paint.data = False
        if self.pose is None or self.cloud is None:
            self.pub_paint.publish(paint)
            return
        pos, R = self.pose
        yaw = math.atan2(R[1, 0], R[0, 0])
        pw = (self.cloud @ self.R_mount.T + self.t_mount) @ R.T + pos
        vb, yr = self.mm.step(time.time() - self.t0, pos, yaw, pw, self.persons, time.time() - self.cloud_t)
        tw = Twist()
        tw.linear.x, tw.linear.y, tw.linear.z = float(vb[0]), float(vb[1]), float(vb[2])
        tw.angular.z = float(yr)
        self.pub_cmd.publish(tw)
        st = self.mm.last_safety
        ab = Bool()
        ab.data = bool(self.mm.state == "ABORTED")
        self.pub_abort.publish(ab)
        paint.data = bool(st.paint_enable) if st is not None else False
        self.pub_paint.publish(paint)
        self.track.append([round(time.time() - self.t0, 2)] + [round(float(v), 3) for v in pos] + [round(yaw, 3)])
        if self.mm.plan is not None and not self.path_sent:
            path = Path()
            path.header.frame_id = "world"
            for w in self.mm.plan.waypoints:
                ps = PoseStamped()
                ps.header.frame_id = "world"
                ps.pose.position.x, ps.pose.position.y, ps.pose.position.z = (float(v) for v in w.position)
                ps.pose.orientation.z, ps.pose.orientation.w = math.sin(w.yaw / 2), math.cos(w.yaw / 2)
                path.poses.append(ps)
            self.pub_path.publish(path)
            self.path_sent = True
        s = String()
        s.data = json.dumps({"state": self.mm.state, "events": self.mm.events[-3:],
                             "safety": None if st is None else {"abort": st.abort, "reasons": st.reasons,
                                                                "min_obstacle_m": st.min_obstacle_distance_m,
                                                                "standoff_m": st.standoff_m}})
        self.pub_state.publish(s)
        if self.mm.state in ("DONE", "ABORTED"):
            self.write_report()

    def write_report(self):
        rep = {"state": self.mm.state, "events": self.mm.events, "replans": self.mm.replans,
               "plan": None if self.mm.plan is None else {"waypoints": len(self.mm.plan.waypoints),
                                                          "coverage_fraction": self.mm.plan.coverage_fraction,
                                                          "pass_spacing_m": self.mm.plan.pass_spacing_m,
                                                          "wall_area_m2": self.mm.plan.wall_area_m2},
               "wall": None if self.mm.wall is None else self.mm.wall.to_dict(),
               "track": self.track, "paint_enabled_ever": False, "simulation_only": True}
        with open(self.get_parameter("report_path").value, "w") as f:
            json.dump(rep, f)


def main():
    rclpy.init()
    node = MissionNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.write_report()
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
