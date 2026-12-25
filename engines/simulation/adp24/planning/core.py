"""LiDAR-based wall estimation, coverage (painting) path planning, safety monitoring and a
SIMULATION-ONLY path follower. Pure numpy; used by the ROS 2 nodes (ros2/adp24_planning) and by the
offline kinematic mission simulator (adp24.planning.sim_mission).

Authority boundaries (project safety rules):
  * Nothing here commands motors. The planner outputs waypoints; the follower outputs a velocity
    set-point that only the Gazebo MulticopterVelocityControl plugin consumes in simulation.
  * The safety monitor can only REQUEST an abort / inhibit paint. paint_enable is always False
    unless planning.yaml enables it AND a human enable is present - and planning.yaml ships with
    paint_enable_autonomous: false.
All thresholds come from configs/phase2/planning.yaml and are TARGET / ASSUMED values.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np


# ------------------------------------------------------------------------------------------ wall

@dataclass
class WallEstimate:
    normal: np.ndarray        # unit, horizontal, pointing from the wall toward the sensor
    d: float                  # plane: normal . p + d = 0
    u_axis: np.ndarray        # unit horizontal axis along the wall
    u_range: Tuple[float, float]
    z_range: Tuple[float, float]
    inliers: int
    rms_m: float

    def distance(self, p) -> float:
        return float(np.dot(self.normal, np.asarray(p, float)) + self.d)

    def point_at(self, u: float, z: float, offset: float) -> np.ndarray:
        """World point on the wall at (u, z) moved 'offset' metres along the normal."""
        base = -self.d * self.normal
        base = base - np.dot(base, self.u_axis) * self.u_axis
        p = base + u * self.u_axis
        p[2] = z
        return p + offset * self.normal

    def to_dict(self) -> Dict:
        return {"normal": self.normal.tolist(), "d": self.d, "u_axis": self.u_axis.tolist(),
                "u_range": list(self.u_range), "z_range": list(self.z_range), "inliers": self.inliers,
                "rms_m": self.rms_m}


def estimate_wall(points_world: np.ndarray, sensor_pos, cfg: Dict, rng: Optional[np.random.Generator] = None,
                  min_height: float = 0.15, forward=None, max_angle_deg: float = 45.0) -> Optional[WallEstimate]:
    """RANSAC for the dominant VERTICAL plane facing the sensor (ground excluded by height).

    forward: optional horizontal unit vector the vehicle faces; only planes whose normal points back
    toward the vehicle within max_angle_deg are accepted (prevents locking onto side/return walls).
    """
    fwd = None
    if forward is not None:
        fwd = np.asarray(forward, float).copy()
        fwd[2] = 0.0
        fwd /= max(1e-9, np.linalg.norm(fwd))
    cos_max = math.cos(math.radians(max_angle_deg))
    rng = rng or np.random.default_rng(0)
    sp = np.asarray(sensor_pos, float)
    P = np.asarray(points_world, float)[:, :3]
    if len(P) == 0:
        return None
    P = P[(np.linalg.norm(P - sp, axis=1) <= cfg["max_range_m"]) & (P[:, 2] > min_height)]
    if len(P) < cfg["min_inliers"]:
        return None
    thr = float(cfg["inlier_threshold_m"])
    best = (0, None)
    for _ in range(int(cfg["ransac_iterations"])):
        i = rng.choice(len(P), 2, replace=False)
        a, b = P[i[0]], P[i[1]]
        h = b - a
        h[2] = 0.0
        if np.linalg.norm(h) < 0.3:
            continue
        n = np.cross(h / np.linalg.norm(h), [0.0, 0.0, 1.0])   # vertical plane through a, b
        n /= np.linalg.norm(n)
        d = -float(np.dot(n, a))
        if np.dot(n, sp) + d < 0:
            n, d = -n, -d
        if fwd is not None and float(np.dot(-n, fwd)) < cos_max:
            continue
        cnt = int((np.abs(P @ n + d) < thr).sum())
        if cnt > best[0]:
            best = (cnt, (n, d))
    if best[1] is None or best[0] < cfg["min_inliers"]:
        return None
    n, d = best[1]
    inl = P[np.abs(P @ n + d) < thr]
    # least-squares refinement constrained to vertical planes: fit line in XY
    c = inl[:, :2].mean(0)
    u, s, vt = np.linalg.svd(inl[:, :2] - c, full_matrices=False)
    t2 = vt[0]
    n = np.array([-t2[1], t2[0], 0.0])
    d = -float(np.dot(n[:2], c))
    if np.dot(n, sp) + d < 0:                       # face the sensor
        n, d = -n, -d
    if abs(n[2]) > 1 - cfg["min_verticality"]:
        return None
    if fwd is not None and float(np.dot(-n, fwd)) < cos_max:
        return None
    res = inl @ n + d
    inl = inl[np.abs(res) < thr]
    u_axis = np.array([-n[1], n[0], 0.0])
    us = inl @ u_axis
    return WallEstimate(n, d, u_axis, (float(np.percentile(us, 1)), float(np.percentile(us, 99))),
                        (float(max(0.0, inl[:, 2].min())), float(inl[:, 2].max())), int(len(inl)),
                        float(np.sqrt(np.mean((inl @ n + d) ** 2))))


# ------------------------------------------------------------------------------------------ coverage

@dataclass
class Waypoint:
    position: np.ndarray
    yaw: float
    painting: bool            # True on paint passes (simulation flag only; paint is never auto-enabled)


@dataclass
class CoveragePlan:
    waypoints: List[Waypoint]
    passes: int
    planned_area_m2: float
    wall_area_m2: float
    skipped_segments: int
    pass_spacing_m: float

    @property
    def coverage_fraction(self) -> float:
        return self.planned_area_m2 / max(1e-9, self.wall_area_m2)


def plan_coverage(wall: WallEstimate, cfg: Dict, obstacles_world: Optional[np.ndarray] = None,
                  start: Optional[np.ndarray] = None, sample_step: float = 0.25) -> CoveragePlan:
    so, cc, sc = cfg["standoff"], cfg["coverage"], cfg["safety"]
    standoff = float(so["target_m"])
    width = float(cc["spray_width_m"])
    spacing = width * (1.0 - float(cc["overlap"]))
    margin = float(cc["margin_m"])
    u0, u1 = wall.u_range[0] + margin, wall.u_range[1] - margin
    z0 = max(wall.z_range[0] + margin + width / 2, float(cc["min_altitude_m"]))
    z1 = min(wall.z_range[1] - margin - width / 2, float(cc["max_altitude_m"]))
    yaw = math.atan2(-wall.normal[1], -wall.normal[0])     # face the wall
    wall_area = max(0.0, (wall.u_range[1] - wall.u_range[0])) * max(0.0, (wall.z_range[1] - wall.z_range[0]))
    if u1 <= u0 or z1 < z0:
        return CoveragePlan([], 0, 0.0, wall_area, 0, spacing)
    rows = np.arange(z1, z0 - 1e-6, -spacing) if cc.get("orientation", "horizontal") == "horizontal" else None
    obs = None if obstacles_world is None or len(obstacles_world) == 0 else np.asarray(obstacles_world)[:, :3]
    buf = float(cc.get("planning_buffer_m", 0.4))        # plan clear of the abort thresholds
    clear = float(sc["obstacle_clearance_m"]) + buf
    near_clear = float(so["min_safe_m"]) + buf
    wps: List[Waypoint] = []
    planned, skipped = 0.0, 0
    for i, z in enumerate(rows):
        us = np.arange(u0, u1 + 1e-6, sample_step)
        if i % 2 == 1:
            us = us[::-1]
        pts = np.stack([wall.point_at(u, z, standoff) for u in us])
        ok = np.ones(len(pts), bool)
        if obs is not None:
            dist_w = obs @ wall.normal + wall.d
            band = float(sc.get("wall_attached_band_m", 0.6))
            far = obs[dist_w > band]
            near = obs[(dist_w > 0) & (dist_w <= band)]
            if len(far):
                ok &= np.min(np.linalg.norm(pts[:, None, :] - far[None, :, :], axis=2), axis=1) >= clear
            if len(near):
                ok &= np.min(np.linalg.norm(pts[:, None, :] - near[None, :, :], axis=2), axis=1) >= near_clear
        # split the pass into contiguous safe segments
        seg = []
        for k in range(len(pts) + 1):
            if k < len(pts) and ok[k]:
                seg.append(pts[k])
                continue
            if len(seg) >= 2:
                if wps:   # transit (non-painting) to the segment start, backed off from the wall
                    wps.append(Waypoint(seg[0] + wall.normal * 0.5, yaw, False))
                wps.append(Waypoint(seg[0], yaw, True))
                wps.append(Waypoint(seg[-1], yaw, True))
                planned += np.linalg.norm(seg[-1] - seg[0]) * spacing
            elif k < len(pts):
                pass
            if k < len(pts) and not ok[k]:
                skipped += 1 if (k == 0 or ok[k - 1]) else 0
            seg = []
    if wps and start is not None:
        s = np.asarray(start, float)
        approach = wps[0].position + wall.normal * 1.0
        wps.insert(0, Waypoint(np.array([s[0], s[1], approach[2]]), yaw, False))
        wps.insert(1, Waypoint(approach, yaw, False))
    if wps:
        wps.append(Waypoint(wps[-1].position + wall.normal * 1.5, yaw, False))   # retreat
    truncated = 0
    if obs is not None and wps:
        wps, truncated = _validate_legs(wps, wall, obs, clear - buf * 0.5, near_clear - buf * 0.5,
                                        float(sc.get("wall_attached_band_m", 0.6)))
    plan = CoveragePlan(wps, len(rows), float(planned), float(wall_area), skipped + truncated, float(spacing))
    return plan


def _leg_clear(a, b, far, near, c_far, c_near, step=0.2) -> bool:
    n = max(2, int(np.linalg.norm(b - a) / step) + 1)
    pts = a[None, :] + (b - a)[None, :] * np.linspace(0, 1, n)[:, None]
    for P, c in ((far, c_far), (near, c_near)):
        if len(P) and np.min(np.linalg.norm(pts[:, None, :] - P[None, :, :], axis=2)) < c:
            return False
    return True


def _validate_legs(wps, wall, obs, c_far, c_near, band, first_leg_relax=0.0):
    """Every leg must keep clearance; unsafe transit legs get a detour away from the wall; if a leg
    still cannot be made safe the plan is truncated before it (never planned through an obstacle)."""
    dist_w = obs @ wall.normal + wall.d
    far, near = obs[dist_w > band], obs[(dist_w > 0) & (dist_w <= band)]
    out = [wps[0]]
    for j, w in enumerate(wps[1:]):
        a, b = out[-1].position, w.position
        r = first_leg_relax if j == 0 else 0.0
        if _leg_clear(a, b, far, near, c_far - r, c_near - r):
            out.append(w)
            continue
        if not w.painting or not out[-1].painting:
            for off in (2.0, 3.0):
                a2, b2 = a + wall.normal * off, b + wall.normal * off
                if all(_leg_clear(x, y, far, near, c_far, c_near) for x, y in ((a, a2), (a2, b2), (b2, b))):
                    out += [Waypoint(a2, w.yaw, False), Waypoint(b2, w.yaw, False), w]
                    break
            else:
                return out + [Waypoint(out[-1].position + wall.normal * 1.0, w.yaw, False)], 1
            continue
        return out, 1
    return out, 0


# ------------------------------------------------------------------------------------------ safety

@dataclass
class SafetyState:
    abort: bool
    reasons: List[str]
    min_obstacle_distance_m: float
    min_person_distance_m: float
    standoff_m: Optional[float]
    paint_enable: bool = False


class SafetyMonitor:
    """Deterministic, rule-based. Inputs: LiDAR points in world (optionally class-labelled), wall,
    vehicle position, optional person detections (world points) from perception."""

    def __init__(self, cfg: Dict):
        self.cfg = cfg
        self.latched: List[str] = []

    def evaluate(self, pos, points_world: np.ndarray, wall: Optional[WallEstimate],
                 person_points: Optional[np.ndarray] = None, scan_age_s: float = 0.0,
                 human_paint_enable: bool = False) -> SafetyState:
        sc, so = self.cfg["safety"], self.cfg["standoff"]
        pos = np.asarray(pos, float)
        reasons = []
        P = np.asarray(points_world, float)[:, :3] if points_world is not None and len(points_world) else np.zeros((0, 3))
        attached = np.zeros((0, 3))
        if wall is not None and len(P):
            dist_w = P @ wall.normal + wall.d
            P = P[np.abs(dist_w) > 0.10]                                # drop wall returns
            dist_w = P @ wall.normal + wall.d
            band = float(sc.get("wall_attached_band_m", 0.6))
            attached = P[(dist_w > 0) & (dist_w <= band)]               # pipes / beams / frames on the wall
            P = P[(dist_w <= 0) | (dist_w > band)]
        P = P[P[:, 2] > 0.10] if len(P) else P                       # drop ground returns
        attached = attached[attached[:, 2] > 0.10] if len(attached) else attached
        dmin = float(np.min(np.linalg.norm(P - pos, axis=1))) if len(P) else float("inf")
        amin = float(np.min(np.linalg.norm(attached - pos, axis=1))) if len(attached) else float("inf")
        pmin = float("inf")
        if person_points is not None and len(person_points):
            pmin = float(np.min(np.linalg.norm(np.asarray(person_points)[:, :3] - pos, axis=1)))
        standoff = wall.distance(pos) if wall is not None else None
        if scan_age_s > sc["stale_scan_timeout_s"]:
            reasons.append("stale_lidar_scan")
        if dmin < sc["obstacle_clearance_m"]:
            reasons.append("obstacle_within_%.2fm" % dmin)
        if amin < so["min_safe_m"]:
            reasons.append("wall_feature_within_%.2fm" % amin)
        if pmin < sc["person_clearance_m"]:
            reasons.append("person_within_%.2fm" % pmin)
        if standoff is not None and standoff < so["min_safe_m"]:
            reasons.append("standoff_below_min_%.2fm" % standoff)
        if reasons:
            self.latched = sorted(set(self.latched) | set(reasons))
        paint = bool(sc.get("paint_enable_autonomous", False) and human_paint_enable and not reasons
                     and standoff is not None and so["band_m"][0] <= standoff <= so["band_m"][1])
        return SafetyState(bool(reasons), reasons, min(dmin, amin), pmin, standoff, paint)


# ------------------------------------------------------------------------------------------ follower

class SimPathFollower:
    """SIMULATION-ONLY waypoint follower -> body-frame velocity set-point for Gazebo's
    MulticopterVelocityControl. Not flight software."""

    def __init__(self, waypoints: List[Waypoint], cfg: Dict):
        self.wps = waypoints
        self.f = cfg["follower"]
        self.i = 0

    @property
    def done(self) -> bool:
        return self.i >= len(self.wps)

    def command(self, pos, yaw: float, abort: bool = False):
        """Returns (v_body[3], yaw_rate, current_waypoint_index). Abort -> zero velocity (hover)."""
        if abort or self.done:
            return np.zeros(3), 0.0, self.i
        f = self.f
        wp = self.wps[self.i]
        e = wp.position - np.asarray(pos, float)
        if np.linalg.norm(e) < f["waypoint_tolerance_m"]:
            self.i += 1
            return self.command(pos, yaw, abort)
        v = np.array([f["kp_xy"] * e[0], f["kp_xy"] * e[1], f["kp_z"] * e[2]])
        vh = np.linalg.norm(v[:2])
        if vh > f["max_speed_mps"]:
            v[:2] *= f["max_speed_mps"] / vh
        v[2] = float(np.clip(v[2], -f["max_vertical_speed_mps"], f["max_vertical_speed_mps"]))
        ey = (wp.yaw - yaw + math.pi) % (2 * math.pi) - math.pi
        yr = float(np.clip(f["kp_yaw"] * ey, -f["max_yaw_rate_rps"], f["max_yaw_rate_rps"]))
        c, s = math.cos(yaw), math.sin(yaw)
        vb = np.array([c * v[0] + s * v[1], -s * v[0] + c * v[1], v[2]])
        return vb, yr, self.i


# ------------------------------------------------------------------------------------------ mission

class MissionManager:
    """SURVEY -> PLAN -> EXECUTE -> DONE | ABORTED  (shared by the ROS 2 node and the offline simulator).

    SURVEY: climb vertically at the start point, accumulating LiDAR points, until the wall's top edge is
            observed inside the LiDAR field of view (or max survey altitude) -> robust full-height estimate.
    PLAN:   coverage plan at the target stand-off; obstacle points (non-wall, non-ground) carve the passes.
    EXECUTE: follow waypoints; the safety monitor is evaluated every cycle and latches ABORTED (hover).
    """

    def __init__(self, cfg: Dict, lidar_vfov_max_deg: float = 22.5, survey_max_alt_m: float = 6.0,
                 survey_climb_mps: float = 0.5, rng: Optional[np.random.Generator] = None):
        self.cfg = cfg
        self.tan_up = math.tan(math.radians(lidar_vfov_max_deg))
        self.survey_max_alt = min(float(survey_max_alt_m), float(cfg["coverage"]["max_altitude_m"]))
        self.climb = float(survey_climb_mps)
        self.rng = rng or np.random.default_rng(0)
        self.state = "SURVEY"
        self.wall: Optional[WallEstimate] = None
        self.plan: Optional[CoveragePlan] = None
        self.follower: Optional[SimPathFollower] = None
        self.monitor = SafetyMonitor(cfg)
        self.acc: List[np.ndarray] = []
        self.events: List[Dict] = []
        self.start: Optional[np.ndarray] = None
        self.last_safety: Optional[SafetyState] = None
        self.obstacle_map = np.zeros((0, 3))
        self.replans = 0
        self._check_every = 5
        self._k = 0

    def _update_map(self, pw: np.ndarray):
        if self.wall is None or len(pw) == 0:
            return
        o = pw[(np.abs(pw @ self.wall.normal + self.wall.d) > 0.15) & (pw[:, 2] > 0.15)]
        if not len(o):
            return
        m = np.concatenate([self.obstacle_map, o]) if len(self.obstacle_map) else o
        _, idx = np.unique(np.floor(m / 0.1).astype(np.int64), axis=0, return_index=True)
        self.obstacle_map = m[np.sort(idx)]

    def _revalidate(self, t, pos):
        """Re-check the remaining path against the accumulated obstacle map; detour/truncate if needed."""
        f = self.follower
        if f is None or f.done or not len(self.obstacle_map):
            return
        sc, so, cc = self.cfg["safety"], self.cfg["standoff"], self.cfg["coverage"]
        buf = float(cc.get("planning_buffer_m", 0.4))
        rest = [Waypoint(np.asarray(pos, float), f.wps[f.i].yaw, False)] + f.wps[f.i:]
        # the leg from the current position only has to respect the abort thresholds (+5 cm):
        # the vehicle may legitimately be inside the planning buffer already
        new, trunc = _validate_legs(rest, self.wall, self.obstacle_map, float(sc["obstacle_clearance_m"]) + buf * 0.5,
                                    float(so["min_safe_m"]) + buf * 0.5, float(sc.get("wall_attached_band_m", 0.6)),
                                    first_leg_relax=buf * 0.5 - 0.05)
        changed = len(new) != len(rest) or any(not np.allclose(x.position, y.position) for x, y in zip(new[1:], rest[1:]))
        if changed:
            f.wps = f.wps[:f.i] + new[1:]
            self.replans += 1
            self._event(t, "replan", truncated=bool(trunc), remaining=len(new) - 1)

    def _event(self, t, name, **kw):
        self.events.append(dict({"t": round(float(t), 2), "event": name}, **kw))

    def step(self, t: float, pos, yaw: float, points_world: np.ndarray, person_points=None, scan_age_s=0.0):
        pos = np.asarray(pos, float)
        if self.start is None:
            self.start = pos.copy()
        if self.state in ("DONE", "ABORTED"):
            return np.zeros(3), 0.0
        st = self.monitor.evaluate(pos, points_world, self.wall, person_points, scan_age_s)
        self.last_safety = st
        if st.abort:
            self.state = "ABORTED"
            self._event(t, "abort", reasons=st.reasons)
            return np.zeros(3), 0.0
        if self.state == "SURVEY":
            pw = np.asarray(points_world, float)[:, :3]
            self.acc.append(pw[::2])
            if sum(len(a) for a in self.acc) > 400000:
                self.acc = self.acc[len(self.acc) // 2:]
            self.wall = estimate_wall(np.concatenate(self.acc), pos, self.cfg["wall_estimation"], self.rng,
                                      forward=(math.cos(yaw), math.sin(yaw), 0.0))
            top_seen = False
            if self.wall is not None:
                dist = max(0.1, self.wall.distance(pos))
                top_seen = self.wall.z_range[1] < pos[2] + dist * self.tan_up - 0.5
            if (self.wall is not None and top_seen) or pos[2] >= self.survey_max_alt:
                if self.wall is None:
                    self.state = "ABORTED"
                    self._event(t, "abort", reasons=["no_wall_found"])
                    return np.zeros(3), 0.0
                self.state = "PLAN"
                self._event(t, "survey_done", altitude=round(float(pos[2]), 2), top_seen=bool(top_seen),
                            wall=self.wall.to_dict())
            else:
                return np.array([0.0, 0.0, self.climb]), 0.0
        if self.state == "PLAN":
            for a in self.acc:
                self._update_map(a)
            self._update_map(np.asarray(points_world, float)[:, :3])
            self.acc = []
            self.plan = plan_coverage(self.wall, self.cfg, self.obstacle_map, start=pos)
            if not self.plan.waypoints:
                self.state = "ABORTED"
                self._event(t, "abort", reasons=["empty_plan"])
                return np.zeros(3), 0.0
            self.follower = SimPathFollower(self.plan.waypoints, self.cfg)
            self.state = "EXECUTE"
            self._event(t, "plan", waypoints=len(self.plan.waypoints), passes=self.plan.passes,
                        planned_coverage=round(self.plan.coverage_fraction, 3), skipped_segments=self.plan.skipped_segments)
        self._update_map(np.asarray(points_world, float)[:, :3])
        self._k += 1
        if self._k % self._check_every == 0:
            self._revalidate(t, pos)
        vb, yr, _ = self.follower.command(pos, yaw)
        if self.follower.done:
            self.state = "DONE"
            self._event(t, "complete")
            return np.zeros(3), 0.0
        return vb, yr

    def current_waypoints(self):
        if not self.follower or self.follower.done:
            return None, None
        i = self.follower.i
        return self.follower.wps[i], (self.follower.wps[i - 1] if i > 0 else None)


def find_clear_start(points_world: np.ndarray, wall_hint_y: float = 0.0, x_range=(-3, 3), y_range=(-7, -3.5),
                     clearance: float = 2.5, step: float = 0.5):
    """Pick a ground start point with the largest clearance from non-ground returns (test harness helper)."""
    P = np.asarray(points_world, float)[:, :3]
    P = P[P[:, 2] > 0.1]
    best, bd = None, -1.0
    for x in np.arange(x_range[0], x_range[1] + 1e-6, step):
        for y in np.arange(y_range[0], y_range[1] + 1e-6, step):
            q = np.array([x, y, 0.5])
            d = float(np.min(np.linalg.norm(P - q, axis=1))) if len(P) else 99.0
            if d > bd:
                best, bd = q, d
            if d >= clearance + 1.0:
                return q, d
    return best, bd
