"""Simulated camera and LiDAR models (Phase 2 Step 1 sensor targets).

Camera: ideal pinhole, no distortion (UNCALIBRATED simulation model).
  optical frame: x right, y down, z forward (OpenCV / ROS optical convention).
LiDAR: OS1-32-like spinning LiDAR, uniform elevation spacing, 512 azimuth steps, single return.
  sensor frame: x forward, y left, z up (ROS REP-103). Range noise optional (ASSUMED sigma).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict

import numpy as np

from ..scene.spec import SceneSpec
from .raycast import cast

# body frame (x fwd, y left, z up) -> optical frame (x right, y down, z fwd): columns = optical axes in body
BODY_TO_OPTICAL = np.array([[0.0, 0.0, 1.0],
                            [-1.0, 0.0, 0.0],
                            [0.0, -1.0, 0.0]])


@dataclass
class PinholeCamera:
    width: int
    height: int
    fx: float
    fy: float
    cx: float
    cy: float
    depth_min: float
    depth_max: float

    @staticmethod
    def from_config(c: Dict, scale: float = 1.0) -> "PinholeCamera":
        w, h = int(round(c["width"] * scale)), int(round(c["height"] * scale))
        fx = (w / 2.0) / math.tan(math.radians(float(c["hfov_deg"])) / 2.0)
        return PinholeCamera(w, h, fx, fx, (w - 1) / 2.0, (h - 1) / 2.0,
                             float(c["depth_min_m"]), float(c["depth_max_m"]))

    def K(self) -> np.ndarray:
        return np.array([[self.fx, 0, self.cx], [0, self.fy, self.cy], [0, 0, 1.0]])

    def optical_rays(self) -> np.ndarray:
        u, v = np.meshgrid(np.arange(self.width), np.arange(self.height))
        d = np.stack([(u - self.cx) / self.fx, (v - self.cy) / self.fy, np.ones_like(u, float)], -1).reshape(-1, 3)
        return d / np.linalg.norm(d, axis=1, keepdims=True)

    def intrinsics_dict(self) -> Dict:
        return {"model": "pinhole_no_distortion", "width": self.width, "height": self.height,
                "fx": self.fx, "fy": self.fy, "cx": self.cx, "cy": self.cy,
                "depth_min_m": self.depth_min, "depth_max_m": self.depth_max, "calibrated": False}


def camera_optical_pose(spec: SceneSpec):
    R_body, t = spec.sensor_pose_world(spec.camera_mount)
    return R_body @ BODY_TO_OPTICAL, t


@dataclass
class SpinningLidar:
    channels: int
    horizontal_resolution: int
    vfov_min_deg: float
    vfov_max_deg: float
    range_min: float
    range_max: float
    noise_std: float
    rate_hz: float
    model: str

    @staticmethod
    def from_config(c: Dict) -> "SpinningLidar":
        return SpinningLidar(int(c["channels"]), int(c["horizontal_resolution"]), float(c["vertical_fov_deg"][0]),
                             float(c["vertical_fov_deg"][1]), float(c["range_min_m"]), float(c["range_max_m"]),
                             float(c.get("range_noise_std_m", 0.0)), float(c["rate_hz"]), str(c["model"]))

    def beam_dirs(self) -> np.ndarray:
        """(channels*H, 3) unit directions in the sensor frame, ring-major."""
        el = np.radians(np.linspace(self.vfov_max_deg, self.vfov_min_deg, self.channels))  # ring 0 = top
        az = np.radians(np.arange(self.horizontal_resolution) * 360.0 / self.horizontal_resolution - 180.0)
        E, A = np.meshgrid(el, az, indexing="ij")
        return np.stack([np.cos(E) * np.cos(A), np.cos(E) * np.sin(A), np.sin(E)], -1).reshape(-1, 3)

    def scan(self, spec: SceneSpec, rng: np.random.Generator = None) -> Dict[str, np.ndarray]:
        R, t = spec.sensor_pose_world(spec.lidar_mount)
        d_s = self.beam_dirs()
        h = cast(t, d_s @ R.T, spec.primitives, max_range=self.range_max)
        rng_m = h.t.copy()
        valid = np.isfinite(rng_m) & (rng_m >= self.range_min)
        if self.noise_std > 0 and rng is not None:
            rng_m = rng_m + rng.normal(0, self.noise_std, rng_m.shape)
        rng_m = np.where(valid, rng_m, 0.0)
        cls = np.array([spec.primitives[i].class_id if i >= 0 else 0 for i in h.prim], dtype=np.int16)
        inst = np.array([spec.primitives[i].instance_id if i >= 0 else 0 for i in h.prim], dtype=np.int32)
        refl = np.array([spec.primitives[i].material.lidar_reflectivity if i >= 0 else 0.0 for i in h.prim])
        cosi = np.abs((h.normal * (d_s @ R.T)).sum(1))
        intensity = np.clip(refl * (0.3 + 0.7 * cosi), 0, 1) * valid
        pts = d_s * rng_m[:, None]
        ring = np.repeat(np.arange(self.channels), self.horizontal_resolution)
        sel = valid
        cloud = np.concatenate([pts[sel], intensity[sel, None], ring[sel, None], cls[sel, None]], 1).astype(np.float32)
        return {
            "points": cloud,   # (N,6) x,y,z [m, sensor frame], intensity [0..1], ring, class_id
            "instance": inst[sel],
            "range_image": rng_m.reshape(self.channels, self.horizontal_resolution).astype(np.float32),
            "class_image": cls.reshape(self.channels, self.horizontal_resolution).astype(np.uint8),
        }

    def config_dict(self) -> Dict:
        return {"model": self.model, "channels": self.channels, "horizontal_resolution": self.horizontal_resolution,
                "vertical_fov_deg": [self.vfov_min_deg, self.vfov_max_deg], "range_min_m": self.range_min,
                "range_max_m": self.range_max, "rate_hz": self.rate_hz, "range_noise_std_m": self.noise_std,
                "point_fields": ["x", "y", "z", "intensity", "ring", "class_id"], "frame": "lidar (x fwd, y left, z up)",
                "calibrated": False}
