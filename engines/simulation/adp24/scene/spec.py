"""Analytic scene description shared by every backend.

One SceneSpec is rendered identically by:
  * the geometric raycaster (exact labels: depth, segmentation, normals, LiDAR)
  * the USD writer (Isaac Sim photoreal RGB)
  * the SDF writer (Gazebo / ROS 2 planning)

World frame: Z-up, metres (matches the Phase 1 USD baseline: metersPerUnit 1, upAxis Z).
The reference wall's front face lies on the plane y = 0 and faces -Y; the vehicle stands
off at negative y looking +Y (same layout as industrial_wall_smoke.yaml).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional, Tuple

import numpy as np


def rot_zyx(yaw: float, pitch: float = 0.0, roll: float = 0.0) -> np.ndarray:
    """Rotation matrix (body->world) for intrinsic Z-Y-X (yaw, pitch, roll) in radians."""
    cy, sy = math.cos(yaw), math.sin(yaw)
    cp, sp = math.cos(pitch), math.sin(pitch)
    cr, sr = math.cos(roll), math.sin(roll)
    rz = np.array([[cy, -sy, 0], [sy, cy, 0], [0, 0, 1]])
    ry = np.array([[cp, 0, sp], [0, 1, 0], [-sp, 0, cp]])
    rx = np.array([[1, 0, 0], [0, cr, -sr], [0, sr, cr]])
    return rz @ ry @ rx


def quat_from_matrix(r: np.ndarray) -> Tuple[float, float, float, float]:
    """(w, x, y, z) unit quaternion from a rotation matrix."""
    m = np.asarray(r, dtype=float)
    t = m[0, 0] + m[1, 1] + m[2, 2]
    if t > 0:
        s = math.sqrt(t + 1.0) * 2
        w, x, y, z = 0.25 * s, (m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s, (m[1, 0] - m[0, 1]) / s
    elif m[0, 0] > m[1, 1] and m[0, 0] > m[2, 2]:
        s = math.sqrt(1.0 + m[0, 0] - m[1, 1] - m[2, 2]) * 2
        w, x, y, z = (m[2, 1] - m[1, 2]) / s, 0.25 * s, (m[0, 1] + m[1, 0]) / s, (m[0, 2] + m[2, 0]) / s
    elif m[1, 1] > m[2, 2]:
        s = math.sqrt(1.0 + m[1, 1] - m[0, 0] - m[2, 2]) * 2
        w, x, y, z = (m[0, 2] - m[2, 0]) / s, (m[0, 1] + m[1, 0]) / s, 0.25 * s, (m[1, 2] + m[2, 1]) / s
    else:
        s = math.sqrt(1.0 + m[2, 2] - m[0, 0] - m[1, 1]) * 2
        w, x, y, z = (m[1, 0] - m[0, 1]) / s, (m[0, 2] + m[2, 0]) / s, (m[1, 2] + m[2, 1]) / s, 0.25 * s
    q = np.array([w, x, y, z])
    q /= np.linalg.norm(q)
    if q[0] < 0:
        q = -q
    return tuple(float(v) for v in q)


@dataclass
class Material:
    name: str
    albedo: Tuple[float, float, float]
    roughness: float = 0.8
    metallic: float = 0.0
    condition: str = "clean"
    paintable: bool = False
    lidar_reflectivity: float = 0.5   # 0..1, used for synthetic LiDAR intensity
    texture_seed: int = 0
    texture_strength: float = 0.08    # procedural albedo variation (dirt, wear, roughness)
    stain_density: float = 0.0        # 0..1 dark stain blotches (dirty / worn / damaged)


@dataclass
class Primitive:
    """Analytic primitive. kind in {box, cylinder, sphere, plane}.

    box:      center, half_extents, rotation (3x3, local->world)
    cylinder: center, rotation (local z = axis), radius, half_length (capped)
    sphere:   center, radius
    plane:    center (point), rotation (local z = normal); infinite
    coated_rects: painted regions on a box's front (-local Y) face, in local (x, z) metres:
                  [(xmin, xmax, zmin, zmax), ...]  -> per-pixel 'coated' ground truth.
    """
    name: str
    kind: str
    class_id: int
    instance_id: int
    material: Material
    center: Tuple[float, float, float]
    rotation: List[List[float]] = field(default_factory=lambda: np.eye(3).tolist())
    half_extents: Tuple[float, float, float] = (0.5, 0.5, 0.5)
    radius: float = 0.5
    half_length: float = 0.5
    coated_rects: List[Tuple[float, float, float, float]] = field(default_factory=list)
    paintable: Optional[bool] = None   # None -> material.paintable

    @property
    def is_paintable(self) -> bool:
        return self.material.paintable if self.paintable is None else bool(self.paintable)

    def R(self) -> np.ndarray:
        return np.asarray(self.rotation, dtype=float)


@dataclass
class Light:
    kind: str                    # distant | dome | point
    intensity: float             # relative radiance used by geometric shading; mapped for USD
    color: Tuple[float, float, float] = (1.0, 1.0, 1.0)
    direction: Tuple[float, float, float] = (0.0, 0.0, -1.0)   # distant: direction light travels
    position: Tuple[float, float, float] = (0.0, 0.0, 5.0)     # point
    cast_shadows: bool = True


@dataclass
class SensorMount:
    """Sensor pose in the vehicle body frame (x forward, y left, z up)."""
    translation: Tuple[float, float, float]
    yaw_deg: float = 0.0
    pitch_deg: float = 0.0
    roll_deg: float = 0.0

    def R(self) -> np.ndarray:
        return rot_zyx(math.radians(self.yaw_deg), math.radians(self.pitch_deg), math.radians(self.roll_deg))


@dataclass
class VehicleState:
    position: Tuple[float, float, float]
    yaw_deg: float
    pitch_deg: float = 0.0
    roll_deg: float = 0.0
    linear_velocity: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    angular_velocity: Tuple[float, float, float] = (0.0, 0.0, 0.0)

    def R(self) -> np.ndarray:
        return rot_zyx(math.radians(self.yaw_deg), math.radians(self.pitch_deg), math.radians(self.roll_deg))


@dataclass
class SceneSpec:
    scene_id: str
    seed: int
    primitives: List[Primitive]
    lights: List[Light]
    vehicle: VehicleState
    camera_mount: SensorMount
    lidar_mount: SensorMount
    wall_instance_id: int                      # the reference (target) wall
    params: Dict = field(default_factory=dict)  # sampled randomization parameters (traceability)
    spec_version: str = "1.0"

    def to_dict(self) -> Dict:
        d = asdict(self)
        return d

    @staticmethod
    def from_dict(d: Dict) -> "SceneSpec":
        prims = []
        for p in d["primitives"]:
            p = dict(p)
            p["material"] = Material(**p["material"])
            p["coated_rects"] = [tuple(r) for r in p.get("coated_rects", [])]
            prims.append(Primitive(**p))
        return SceneSpec(
            scene_id=d["scene_id"], seed=d["seed"], primitives=prims,
            lights=[Light(**l) for l in d["lights"]],
            vehicle=VehicleState(**d["vehicle"]),
            camera_mount=SensorMount(**d["camera_mount"]),
            lidar_mount=SensorMount(**d["lidar_mount"]),
            wall_instance_id=d["wall_instance_id"], params=d.get("params", {}),
            spec_version=d.get("spec_version", "1.0"))

    def primitive_by_instance(self, iid: int) -> Optional[Primitive]:
        for p in self.primitives:
            if p.instance_id == iid:
                return p
        return None

    def target_wall(self) -> Primitive:
        w = self.primitive_by_instance(self.wall_instance_id)
        if w is None:
            raise ValueError("scene has no target wall instance %d" % self.wall_instance_id)
        return w

    def sensor_pose_world(self, mount: SensorMount):
        """(R_world_sensor_body, t_world) for a mount (sensor body frame: x fwd, y left, z up)."""
        Rv = self.vehicle.R()
        t = np.asarray(self.vehicle.position, float) + Rv @ np.asarray(mount.translation, float)
        return Rv @ mount.R(), t
