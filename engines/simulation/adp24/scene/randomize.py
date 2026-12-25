"""Phase 2 Step 2: deterministic industrial-environment domain randomization.

sample_scene(cfg, seed) -> SceneSpec. Same (cfg, seed) -> identical scene on any machine
(numpy PCG64; no global RNG state). Every sampled parameter is recorded in spec.params so
failure mining can bias future generation (targeted generation, Step 3).
"""
from __future__ import annotations

import math
from typing import Dict, List, Tuple

import numpy as np

from ..classes import CLASS_IDS
from .spec import Light, Material, Primitive, SceneSpec, SensorMount, VehicleState, rot_zyx

# ---------------------------------------------------------------------------- materials
_BASE_ALBEDO = {
    "wall_concrete": (0.55, 0.54, 0.52),
    "wall_painted": (0.75, 0.74, 0.70),
    "wall_metal": (0.50, 0.53, 0.56),
    "pipe": (0.62, 0.35, 0.12),
    "window": (0.15, 0.22, 0.28),
    "door": (0.30, 0.25, 0.22),
    "beam": (0.70, 0.55, 0.10),
    "obstacle": (0.35, 0.30, 0.20),
    "person": (0.85, 0.45, 0.10),     # high-visibility clothing proxy
    "structure": (0.45, 0.45, 0.47),
    "ground": (0.38, 0.36, 0.33),
}
_PAINTED_COLOURS = [(0.80, 0.80, 0.78), (0.65, 0.72, 0.80), (0.82, 0.78, 0.60), (0.55, 0.70, 0.55),
                    (0.85, 0.60, 0.55), (0.60, 0.60, 0.62)]
_COAT_COLOUR = (0.92, 0.92, 0.90)


def _choice(rng, weights: Dict[str, float]) -> str:
    keys = sorted(weights)
    w = np.array([max(0.0, float(weights[k])) for k in keys])
    if w.sum() <= 0:
        raise ValueError("all weights are zero: %r" % weights)
    return keys[int(rng.choice(len(keys), p=w / w.sum()))]


def _uniform(rng, rng_pair) -> float:
    lo, hi = rng_pair
    return float(rng.uniform(lo, hi))


def _randint(rng, pair) -> int:
    lo, hi = int(pair[0]), int(pair[1])
    return int(rng.integers(lo, hi + 1))


def _jitter(rng, colour, amount=0.05) -> Tuple[float, float, float]:
    c = np.clip(np.asarray(colour) + rng.uniform(-amount, amount, 3), 0.02, 0.98)
    return tuple(float(v) for v in c)


def _material(rng, cls: str, condition: str = "clean", paintable=None) -> Material:
    albedo = _jitter(rng, _BASE_ALBEDO[cls])
    rough, metal, refl, tex, stain = 0.85, 0.0, 0.5, 0.06, 0.0
    if cls == "wall_painted":
        albedo = _jitter(rng, _PAINTED_COLOURS[int(rng.integers(len(_PAINTED_COLOURS)))], 0.03)
        rough, refl = 0.6, 0.65
    elif cls == "wall_metal":
        rough, metal, refl = 0.45, 0.7, 0.75
    elif cls == "window":
        rough, metal, refl = 0.05, 0.0, 0.1
    elif cls in ("pipe", "beam"):
        rough, metal, refl = 0.5, 0.5, 0.6
    elif cls == "person":
        refl = 0.4
    if condition == "dirty":
        albedo = tuple(v * 0.75 for v in albedo); stain = 0.35; tex = 0.10
    elif condition == "worn":
        stain = 0.2; tex = 0.14; rough = min(1.0, rough + 0.1)
    elif condition == "reflective":
        rough, metal, refl = 0.12, max(metal, 0.6), 0.9
    elif condition == "rough":
        tex = 0.20; rough = 0.95
    elif condition == "damaged":
        stain = 0.5; tex = 0.18
    return Material(name="%s_%s" % (cls, condition), albedo=albedo, roughness=rough, metallic=metal,
                    condition=condition, paintable=bool(paintable) if paintable is not None else False,
                    lidar_reflectivity=refl, texture_seed=int(rng.integers(1, 2 ** 31 - 1)),
                    texture_strength=tex, stain_density=stain)


class _Builder:
    def __init__(self):
        self.prims: List[Primitive] = []
        self.next_instance = 1

    def new_instance(self) -> int:
        iid = self.next_instance
        self.next_instance += 1
        return iid

    def add(self, **kw) -> Primitive:
        p = Primitive(**kw)
        self.prims.append(p)
        return p


def _overlaps(rect, rects, margin=0.15) -> bool:
    x0, x1, z0, z1 = rect
    for a0, a1, b0, b1 in rects:
        if x0 < a1 + margin and a0 - margin < x1 and z0 < b1 + margin and b0 - margin < z1:
            return True
    return False


def sample_scene(cfg: Dict, seed: int, scene_id: str = None) -> SceneSpec:
    rng = np.random.default_rng(np.random.PCG64(int(seed)))
    b = _Builder()
    params: Dict = {"seed": int(seed)}
    wc = cfg["wall"]

    # --- ground -------------------------------------------------------------------------------
    b.add(name="Ground", kind="plane", class_id=CLASS_IDS["ground"], instance_id=b.new_instance(),
          material=_material(rng, "ground", "worn"), center=(0.0, 0.0, 0.0))

    # --- target wall --------------------------------------------------------------------------
    W = _uniform(rng, wc["width_m"])
    H = _uniform(rng, wc["height_m"])
    T = float(wc["thickness_m"])
    wall_type = _choice(rng, wc["types"])
    condition = _choice(rng, wc["conditions"])
    if wall_type == "wall_metal" and condition == "painted":
        condition = "clean"
    wall_cls = "wall_painted" if condition == "painted" else wall_type
    wall_mat = _material(rng, wall_cls, condition, paintable=True)
    wall_iid = b.new_instance()
    coated = []
    if condition == "partially_painted":
        frac = _uniform(rng, wc["partially_painted_coverage"])
        n_stripes = int(rng.integers(1, 4))
        stripe_w = W * frac / n_stripes
        starts = sorted(rng.uniform(-W / 2, W / 2 - stripe_w, n_stripes))
        x = -W / 2
        for s in starts:
            s = max(s, x)
            e = min(s + stripe_w, W / 2)
            if e > s:
                coated.append((float(s), float(e), float(-H / 2), float(rng.uniform(0.3, 1.0) * H - H / 2)))
            x = e
        params["coated_fraction_target"] = frac
    b.add(name="IndustrialWall", kind="box", class_id=CLASS_IDS[wall_cls], instance_id=wall_iid,
          material=wall_mat, center=(0.0, T / 2, H / 2), half_extents=(W / 2, T / 2, H / 2),
          coated_rects=coated)
    params.update(wall_type=wall_cls, wall_condition=condition, wall_width_m=W, wall_height_m=H)

    # --- wall-mounted features (non-overlapping on the wall face, local x/z) -------------------
    fc = cfg["features"]
    used: List[Tuple[float, float, float, float]] = []

    def place_rect(w, h, z_lo=None):
        for _ in range(40):
            cx = rng.uniform(-W / 2 + w / 2 + 0.2, W / 2 - w / 2 - 0.2)
            cz = (z_lo + h / 2) if z_lo is not None else rng.uniform(h / 2 + 0.3, H - h / 2 - 0.2)
            r = (cx - w / 2, cx + w / 2, cz - h / 2, cz + h / 2)
            if r[3] <= H and not _overlaps(r, used):
                used.append(r)
                return cx, cz
        return None

    n_doors = _randint(rng, fc["doors"])
    for i in range(n_doors):
        w, h = rng.uniform(0.9, 2.2), min(rng.uniform(2.0, 3.2), H - 0.3)
        pos = place_rect(w, h, z_lo=0.0)
        if pos:
            b.add(name="Door_%d" % i, kind="box", class_id=CLASS_IDS["door"], instance_id=b.new_instance(),
                  material=_material(rng, "door"), center=(pos[0], -0.025, pos[1]),
                  half_extents=(w / 2, 0.025, h / 2))
    n_windows = _randint(rng, fc["windows"])
    for i in range(n_windows):
        w, h = rng.uniform(0.6, 2.0), rng.uniform(0.6, 1.6)
        pos = place_rect(w, h)
        if pos:
            b.add(name="Window_%d" % i, kind="box", class_id=CLASS_IDS["window"], instance_id=b.new_instance(),
                  material=_material(rng, "window"), center=(pos[0], -0.02, pos[1]),
                  half_extents=(w / 2, 0.02, h / 2))
    n_beams = _randint(rng, fc["beams"])
    for i in range(n_beams):
        vertical = bool(rng.random() < 0.6)
        bw, bd = rng.uniform(0.15, 0.35), rng.uniform(0.10, 0.30)
        if vertical:
            cx = rng.uniform(-W / 2 + 0.3, W / 2 - 0.3)
            he, c = (bw / 2, bd / 2, H / 2), (cx, -bd / 2, H / 2)
        else:
            cz = rng.uniform(0.5, H - 0.3)
            he, c = (W / 2, bd / 2, bw / 2), (0.0, -bd / 2, cz)
        b.add(name="Beam_%d" % i, kind="box", class_id=CLASS_IDS["beam"], instance_id=b.new_instance(),
              material=_material(rng, "beam", paintable=True), center=c, half_extents=he)
    n_pipes = _randint(rng, fc["pipes"])
    for i in range(n_pipes):
        r = rng.uniform(0.04, 0.20)
        off = -(r + rng.uniform(0.05, 0.30))
        if rng.random() < 0.5:   # horizontal along x
            cz = rng.uniform(0.4, H - 0.2)
            R, c, hl = rot_zyx(0, math.pi / 2, 0), (0.0, off, cz), W / 2
        else:                    # vertical
            cx = rng.uniform(-W / 2 + 0.3, W / 2 - 0.3)
            R, c, hl = np.eye(3), (cx, off, H / 2), H / 2
        b.add(name="Pipe_%d" % i, kind="cylinder", class_id=CLASS_IDS["pipe"], instance_id=b.new_instance(),
              material=_material(rng, "pipe"), center=c, rotation=R.tolist(), radius=r, half_length=hl)
    n_side = _randint(rng, fc["side_walls"])
    for i in range(n_side):
        side = -1 if i == 0 else 1
        phi = math.radians(rng.uniform(70, 90))   # 90 = perpendicular return; <90 leans outward (never into the work area)
        L = rng.uniform(3.0, 8.0)
        d = np.array([side * math.cos(phi), -math.sin(phi), 0.0])   # runs from the wall end toward -Y
        R = rot_zyx(math.atan2(d[1], d[0]))
        start = np.array([side * (W / 2 + T / 2), 0.0, 0.0])
        c = start + d * (L / 2)
        b.add(name="SideWall_%d" % i, kind="box", class_id=CLASS_IDS["structure"], instance_id=b.new_instance(),
              material=_material(rng, "structure", "worn"), center=(float(c[0]), float(c[1]), H / 2),
              rotation=R.tolist(), half_extents=(L / 2, T / 2, H / 2))
    params.update(n_doors=n_doors, n_windows=n_windows, n_beams=n_beams, n_pipes=n_pipes, n_side_walls=n_side)

    # --- vehicle pose (sampled before clutter so clutter can keep clearance) --------------------
    vc = cfg["vehicle"]
    cam_mount = SensorMount(**cfg["mounts"]["camera"])
    lidar_mount = SensorMount(**cfg["mounts"]["lidar"])
    standoff = _uniform(rng, vc["standoff_m"])
    vx = -W / 2 + _uniform(rng, vc["lateral_fraction"]) * W
    vz = max(1.0, _uniform(rng, vc["height_fraction"]) * H)
    yaw = 90.0 + float(rng.uniform(-1, 1)) * vc["yaw_jitter_deg"]
    pitch = float(rng.uniform(-1, 1)) * vc["pitch_jitter_deg"]
    roll = float(rng.uniform(-1, 1)) * vc["roll_jitter_deg"]
    # place so the CAMERA (not body origin) is at the sampled stand-off along the wall normal
    Rv = rot_zyx(math.radians(yaw), math.radians(pitch), math.radians(roll))
    cam_offset = Rv @ np.asarray(cam_mount.translation)
    vy = -standoff - cam_offset[1]
    speed = _uniform(rng, vc["speed_mps"])
    vdir = rng.normal(size=3); vdir /= np.linalg.norm(vdir) + 1e-9
    vehicle = VehicleState(position=(float(vx), float(vy), float(vz)), yaw_deg=yaw, pitch_deg=pitch,
                           roll_deg=roll, linear_velocity=tuple(float(v) for v in vdir * speed),
                           angular_velocity=tuple(float(v) for v in rng.normal(0, 0.05, 3)))
    params.update(standoff_sampled_m=standoff, vehicle_yaw_deg=yaw)

    # --- clutter: obstacles and person proxies on the ground -----------------------------------
    cc = cfg["clutter"]
    vpos = np.array(vehicle.position)
    clear = float(cc["min_clearance_to_vehicle_m"])

    def free_spot(radius, height):
        for _ in range(60):
            x = rng.uniform(-W / 2 - 1.0, W / 2 + 1.0)
            y = rng.uniform(-6.0, -0.4)
            # nearest point of a vertical column [0,height] to the vehicle
            dz = 0.0 if 0 <= vpos[2] <= height else min(abs(vpos[2]), abs(vpos[2] - height))
            d = math.sqrt((x - vpos[0]) ** 2 + (y - vpos[1]) ** 2 + dz ** 2) - radius
            if d >= clear:
                return x, y
        return None

    n_obs = _randint(rng, cc["obstacles"])
    for i in range(n_obs):
        if rng.random() < 0.6:
            hx, hy, hz = rng.uniform(0.2, 0.8), rng.uniform(0.2, 0.8), rng.uniform(0.3, 1.6)
            spot = free_spot(math.hypot(hx, hy), 2 * hz)
            if spot:
                b.add(name="Obstacle_%d" % i, kind="box", class_id=CLASS_IDS["obstacle"],
                      instance_id=b.new_instance(), material=_material(rng, "obstacle"),
                      center=(spot[0], spot[1], hz), rotation=rot_zyx(rng.uniform(0, math.pi)).tolist(),
                      half_extents=(hx, hy, hz))
        else:
            r, hl = rng.uniform(0.15, 0.5), rng.uniform(0.3, 1.2)
            spot = free_spot(r, 2 * hl)
            if spot:
                b.add(name="Obstacle_%d" % i, kind="cylinder", class_id=CLASS_IDS["obstacle"],
                      instance_id=b.new_instance(), material=_material(rng, "obstacle"),
                      center=(spot[0], spot[1], hl), radius=r, half_length=hl)
    n_persons = _randint(rng, cc["persons"]) if rng.random() < float(cc["person_probability"]) else 0
    placed_persons = 0
    for i in range(n_persons):
        h = rng.uniform(1.55, 1.90)
        spot = free_spot(0.3, h)
        if not spot:
            continue
        iid = b.new_instance()
        mat = _material(rng, "person")
        body_h = h - 0.25
        b.add(name="Person_%d_Body" % i, kind="cylinder", class_id=CLASS_IDS["person"], instance_id=iid,
              material=mat, center=(spot[0], spot[1], body_h / 2), radius=0.20, half_length=body_h / 2)
        b.add(name="Person_%d_Head" % i, kind="sphere", class_id=CLASS_IDS["person"], instance_id=iid,
              material=mat, center=(spot[0], spot[1], body_h + 0.12), radius=0.12)
        placed_persons += 1
    params.update(n_obstacles=n_obs, n_persons=placed_persons)

    # --- lighting --------------------------------------------------------------------------------
    preset = _choice(rng, cfg["lighting"]["presets"])
    lights = _lighting(rng, preset, W, H)
    params["lighting"] = preset

    sid = scene_id or "adp24_scene_%010d" % int(seed)
    return SceneSpec(scene_id=sid, seed=int(seed), primitives=b.prims, lights=lights, vehicle=vehicle,
                     camera_mount=cam_mount, lidar_mount=lidar_mount, wall_instance_id=wall_iid,
                     params=params)


def _sun(rng, elev_deg, azim_deg, intensity, colour=(1.0, 0.97, 0.92), shadows=True) -> Light:
    e, a = math.radians(elev_deg), math.radians(azim_deg)
    d = (-math.cos(e) * math.cos(a), -math.cos(e) * math.sin(a), -math.sin(e))
    return Light(kind="distant", intensity=intensity, color=colour, direction=d, cast_shadows=shadows)


def _lighting(rng, preset: str, W: float, H: float) -> List[Light]:
    az = rng.uniform(30, 150)   # sun mostly from the camera side (-Y) so the wall is lit
    if preset == "daylight":
        return [_sun(rng, rng.uniform(35, 70), -az, rng.uniform(0.9, 1.1)),
                Light(kind="dome", intensity=rng.uniform(0.35, 0.5), color=(0.85, 0.9, 1.0))]
    if preset == "low_light":
        return [_sun(rng, rng.uniform(10, 30), -az, rng.uniform(0.12, 0.25), (1.0, 0.8, 0.6)),
                Light(kind="dome", intensity=rng.uniform(0.05, 0.12), color=(0.7, 0.75, 0.9))]
    if preset == "high_intensity":
        return [_sun(rng, rng.uniform(50, 80), -az, rng.uniform(1.4, 1.8)),
                Light(kind="dome", intensity=rng.uniform(0.6, 0.8))]
    if preset == "shadows":
        return [_sun(rng, rng.uniform(8, 20), -az, rng.uniform(1.0, 1.3), (1.0, 0.85, 0.7)),
                Light(kind="dome", intensity=rng.uniform(0.08, 0.15))]
    if preset == "directional":
        return [_sun(rng, rng.uniform(20, 60), -rng.uniform(0, 180), rng.uniform(0.8, 1.2)),
                Light(kind="dome", intensity=rng.uniform(0.15, 0.3))]
    if preset == "industrial":
        lights = [Light(kind="dome", intensity=rng.uniform(0.1, 0.2), color=(0.9, 0.95, 1.0))]
        for i in range(int(rng.integers(2, 5))):
            lights.append(Light(kind="point", intensity=rng.uniform(0.8, 1.8),
                                color=(1.0, rng.uniform(0.85, 1.0), rng.uniform(0.7, 0.95)),
                                position=(float(rng.uniform(-W / 2, W / 2)), float(rng.uniform(-4.0, -1.0)),
                                          float(rng.uniform(H * 0.6, H + 1.0)))))
        return lights
    raise ValueError("unknown lighting preset %r" % preset)
