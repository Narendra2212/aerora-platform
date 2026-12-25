"""Surface relationship ground truth: vehicle/camera vs the target wall."""
from __future__ import annotations

import math
from typing import Dict, Sequence

import numpy as np

from .classes import CLASS_IDS, WALL_CLASSES
from .scene.spec import SceneSpec
from .sensors.models import camera_optical_pose


def wall_front_plane(spec: SceneSpec):
    """(point_on_plane, unit_normal) of the target wall's front face; normal points to open space."""
    w = spec.target_wall()
    R = w.R()
    n = R @ np.array([0.0, -1.0, 0.0])
    p0 = np.asarray(w.center, float) + R @ np.array([0.0, -w.half_extents[1], 0.0])
    return p0, n / np.linalg.norm(n)


def surface_relationship(spec: SceneSpec, labels: Dict, standoff_band: Sequence[float],
                         max_incidence_deg: float = 30.0) -> Dict:
    p0, n = wall_front_plane(spec)
    R, t = camera_optical_pose(spec)
    axis = R[:, 2]
    standoff = float(np.dot(t - p0, n))                      # perpendicular camera->wall distance
    cosang = float(np.clip(np.dot(axis, -n), -1, 1))
    incidence = math.degrees(math.acos(cosang))
    # distance along the optical axis to the wall plane (inf if looking away)
    denom = float(np.dot(axis, n))
    axis_range = float(-standoff / denom) if denom < -1e-9 else float("inf")
    sem, inst = labels["semantic"], labels["instance"]
    total = sem.size
    wall_px = inst == spec.wall_instance_id
    paint = labels["paintable"]
    coated = labels["coated"]
    plane_cam = np.concatenate([R.T @ n, [float(-np.dot(R.T @ n, R.T @ (p0 - t)))]])  # n_c . x + d = 0
    vpos = np.asarray(spec.vehicle.position, float)
    return {
        "target_wall_instance_id": int(spec.wall_instance_id),
        "target_wall_class": [k for k, v in CLASS_IDS.items() if v == spec.target_wall().class_id][0],
        "target_wall_condition": spec.target_wall().material.condition,
        "standoff_m": standoff,
        "vehicle_standoff_m": float(np.dot(vpos - p0, n)),
        "incidence_deg": incidence,
        "optical_axis_range_m": axis_range,
        "wall_plane_camera_frame": [float(v) for v in plane_cam],
        "wall_plane_world": {"point": [float(v) for v in p0], "normal": [float(v) for v in n]},
        "in_standoff_band": bool(standoff_band[0] <= standoff <= standoff_band[1]),
        "incidence_ok": bool(incidence <= max_incidence_deg),
        "target_wall_pixel_fraction": float(wall_px.sum() / total),
        "wall_pixel_fraction": float(np.isin(sem, list(WALL_CLASSES)).sum() / total),
        "paintable_pixel_fraction": float(paint.sum() / total),
        "coated_fraction_of_target_wall": float((coated & wall_px).sum() / max(1, wall_px.sum())),
        "person_pixel_fraction": float((sem == CLASS_IDS["person"]).sum() / total),
        "obstacle_pixel_fraction": float((sem == CLASS_IDS["obstacle"]).sum() / total),
        "height_agl_m": float(vpos[2]),
        "band_definition": "planning.yaml standoff.band_m (TARGET)",
    }
