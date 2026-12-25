import json
import math

import numpy as np
import pytest

from adp24.config import REPO_ROOT, load_config
from adp24.planning.core import SafetyMonitor, estimate_wall, plan_coverage
from adp24.planning.sim_mission import lidar_world, run_mission
from adp24.scene.randomize import sample_scene
from adp24.sensors.models import SpinningLidar
from adp24.surface import wall_front_plane

PLAN = load_config(REPO_ROOT / "configs/phase2/planning.yaml")


def _scan_from(cfgs, seed, pos, yaw_deg=90.0):
    s = sample_scene(cfgs["environment"], seed)
    s.vehicle.position, s.vehicle.yaw_deg = tuple(pos), yaw_deg
    s.vehicle.pitch_deg = s.vehicle.roll_deg = 0.0
    pw, cls = lidar_world(s, SpinningLidar.from_config(cfgs["sensors"]["lidar"]), np.random.default_rng(seed))
    return s, pw, cls


def test_wall_estimate_matches_truth(cfgs):
    for seed in (2, 6, 10):
        s, pw, _ = _scan_from(cfgs, seed, (0.0, -4.0, 3.0))
        w = estimate_wall(pw, (0, -4, 3), PLAN["wall_estimation"], np.random.default_rng(0), forward=(0, 1, 0))
        p0, n = wall_front_plane(s)
        assert w is not None
        assert math.degrees(math.acos(min(1, abs(float(np.dot(w.normal, n)))))) < 2.0
        assert abs(w.distance((0, -4, 3)) - float(np.dot(np.array([0, -4, 3]) - p0, n))) < 0.08


def test_coverage_plan_respects_standoff_and_clearance(cfgs):
    s, pw, cls = _scan_from(cfgs, 4, (0.0, -4.0, 3.0))
    w = estimate_wall(pw, (0, -4, 3), PLAN["wall_estimation"], np.random.default_rng(0), forward=(0, 1, 0))
    obs = pw[(np.abs(pw @ w.normal + w.d) > 0.15) & (pw[:, 2] > 0.15)]
    plan = plan_coverage(w, PLAN, obs, start=np.array([0, -4, 0.5]))
    assert plan.waypoints and plan.coverage_fraction > 0.2
    for wp in plan.waypoints:
        if wp.painting:
            assert abs(w.distance(wp.position) - PLAN["standoff"]["target_m"]) < 1e-6
            assert abs((wp.yaw - math.atan2(-w.normal[1], -w.normal[0]) + math.pi) % (2 * math.pi) - math.pi) < 1e-9


def test_safety_monitor_rules():
    m = SafetyMonitor(PLAN)
    pts = np.array([[0.0, 0.5, 2.0]])                      # obstacle 0.5 m away
    st = m.evaluate((0, 0, 2), pts, None)
    assert st.abort and any(r.startswith("obstacle") for r in st.reasons) and st.paint_enable is False
    st = m.evaluate((0, 0, 2), np.zeros((0, 3)), None, person_points=np.array([[2.0, 0, 2]]))
    assert st.abort and any(r.startswith("person") for r in st.reasons)
    st = m.evaluate((0, 0, 2), np.zeros((0, 3)), None, scan_age_s=5.0)
    assert "stale_lidar_scan" in st.reasons
    st = m.evaluate((0, 0, 2), np.array([[20.0, 0, 2]]), None, human_paint_enable=True)
    assert not st.abort and st.paint_enable is False       # planning.yaml: paint_enable_autonomous false


@pytest.mark.slow
def test_kinematic_mission_completes_safely(cfgs):
    r = run_mission(6, cfgs["environment"], cfgs["sensors"], PLAN)
    assert r["status"] == "PASS", json.dumps(r["events"])[:500]
    assert r["standoff_mean_abs_error_m"] < 0.15
    assert r["achieved_coverage_fraction_of_true_wall"] > 0.4
    assert not r["collision"] and r["paint_enabled_ever"] is False


@pytest.mark.slow
def test_person_near_start_aborts(cfgs):
    r = run_mission(5, cfgs["environment"], cfgs["sensors"], PLAN)
    assert r["status"] == "SAFE_ABORT" and any("person" in ",".join(e.get("reasons", [])) for e in r["events"])
