"""Phase 2 Step 1 v2 builder + script on a Phase-1-LIKE stage (offline; Isaac RTX itself is not tested here)."""
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("pxr")

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tests" / "fixtures"))
import phase1_like  # noqa: E402


def _sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _cfgs():
    from adp24.config import load_config
    return load_config(REPO / "configs/phase2/sensors.yaml"), load_config(REPO / "configs/phase2/environment.yaml")["mounts"]


def test_build_preserves_phase1_and_types_metadata(tmp_path):
    from pxr import Sdf, Usd
    from adp24.step1 import build
    p1 = phase1_like.make(tmp_path / "p1.usda")
    before = _sha(p1)
    sensors, mounts = _cfgs()
    b = build.build(str(p1), str(tmp_path / "out.usda"), sensors, mounts, "adp24_step1_20260101_000000",
                    "adp24_phase1_20260930_095714", 1280, 720)
    assert _sha(p1) == before                                     # baseline never modified
    st = Usd.Stage.Open(str(tmp_path / "out.usda"))
    src = Usd.Stage.Open(str(p1))
    for prim in src.Traverse():                                   # every Phase 1 prim preserved
        assert st.GetPrimAtPath(prim.GetPath()).IsValid(), prim.GetPath()
    lid = st.GetPrimAtPath(build.LIDAR)
    assert lid.GetAttribute("adp24:lidar:channels").GetTypeName() == Sdf.ValueTypeNames.Int
    assert lid.GetAttribute("adp24:lidar:channels").Get() == 32
    v = st.GetPrimAtPath(build.VEHICLE)
    assert v.GetAttribute("adp24:state:orientation_quat_wxyz").GetTypeName() == Sdf.ValueTypeNames.Quatd
    assert abs(v.GetAttribute("adp24:surface:standoff_m").Get() - 3.4) < 1e-6     # nozzle x=0.5, wall face x=3.9
    assert st.GetPrimAtPath("/World/IndustrialWall").GetAttribute("semantics:labels:class").Get() == ["wall_concrete"]
    # LiDAR world pose = vehicle (0,0,2) + ASSUMED mount (0,0,0.22)
    R, t = build.rc.pose(lid)
    assert np.allclose(t, [0, 0, 2.22]) and np.allclose(R, np.eye(3))


def test_lidar_and_camera_geometry_are_exact_for_boxes(tmp_path):
    from pxr import Usd
    from adp24.step1 import build
    p1 = phase1_like.make(tmp_path / "p1.usda")
    sensors, mounts = _cfgs()
    build.build(str(p1), str(tmp_path / "out.usda"), sensors, mounts, "r", "p", 1280, 720)
    st = Usd.Stage.Open(str(tmp_path / "out.usda"))
    scan = build.lidar_scan(st, sensors["lidar"], rng=None)
    pts = scan["points"]
    assert scan["returns"] > 1000 and scan["approximate_geometry_prims"] == []
    front = pts[np.abs(pts[:, 1]) < 1.0]
    assert abs(front[:, 0].max() - 3.9) < 1e-4                    # wall face at x = 4.0 - 0.1
    assert pts[:, 2].min() > -2.23 and abs(pts[:, 2].min() + 2.22) < 1e-3   # ground top z = 0
    cam = build.camera_model(st, 1280, 720)
    z, exact, _, _ = build.analytic_camera_depth(st, cam, step=8)
    assert np.allclose(z[exact], 3.5, atol=1e-4)                  # camera x=0.4 -> wall face 3.5 m


def test_script_offline_passes_validator_and_is_marked_unpublishable(tmp_path):
    p1 = phase1_like.make(tmp_path / "p1.usda")
    out, log = tmp_path / "run", tmp_path / "run.log"
    t0 = time.time()
    with open(log, "w") as f:
        r = subprocess.run([sys.executable, str(REPO / "simulation/isaac/scripts/phase2_step1_sensorized_v2.py"),
                            "--phase1", str(p1), "--out", str(out), "--run-id", "adp24_step1_20260101_000000",
                            "--rgb-backend", "test_pattern", "--frames", "1"], stdout=f, stderr=subprocess.STDOUT,
                           cwd=str(REPO), timeout=600)
    assert r.returncode == 0, log.read_text()
    m = json.loads((out / "manifest.json").read_text())
    assert m["sensors"]["rgb"]["backend"] == "test_pattern_NOT_FOR_PUBLICATION"
    assert m["safety"]["ai_direct_motor_control"] is False and m["release_status"] == "simulation_artifact_only"
    v = subprocess.run([sys.executable, str(REPO / "tools/phase2/validate_phase2_step1.py"), "--run-dir", str(out),
                        "--log", str(log), "--out-dir", str(tmp_path / "val"), "--run-id", "adp24_step1_20260101_000000",
                        "--run-start", str(t0)], capture_output=True, text=True, timeout=600)
    assert "VALIDATION_STATUS=PASS" in v.stdout, v.stdout
    rep = json.loads((tmp_path / "val/validation_report.json").read_text())
    assert rep["status"] == "PASS" and not rep["blocking_failures"]


R2 = REPO / "simulation/isaac/scenes/adp24_phase1_r2"


def test_scene_r2_matches_its_generator_and_manifest():
    r = subprocess.run([sys.executable, str(REPO / "tools/phase1/make_scene_r2.py"), "--check"],
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr                 # also proves the baseline is unchanged
    m = json.loads((R2 / "manifest.json").read_text())
    data = (R2 / "adp24_phase1.usda").read_bytes().replace(b"\r\n", b"\n")
    assert m["sha256"] == hashlib.sha256(data).hexdigest() and m["gpu_verified"] is False


def test_scene_r2_geometry_is_where_it_should_be(tmp_path):
    """F31: the baseline had the drone inside the ground, a floating wall, and the tank in the body."""
    from pxr import Usd, UsdGeom
    st = Usd.Stage.Open(str(R2 / "adp24_phase1.usda"))
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_])

    def box(p):
        r = cache.ComputeWorldBound(st.GetPrimAtPath("/World/" + p)).ComputeAlignedRange()
        return np.array(r.GetMin()), np.array(r.GetMax())

    g, w, v = box("Ground"), box("IndustrialWall"), box("AD_P24")
    assert np.allclose(g, [[-15, -15, -0.1], [15, 15, 0]], atol=1e-6)
    assert np.allclose(w, [[-0.1, -4, 0], [0.1, 4, 5]], atol=1e-6)
    assert v[0][2] > 1.0 and v[1][0] < w[0][0] - 1.5              # above the ground, clear of the wall
    assert np.isclose(box("AD_P24/PaintTank")[1][2], box("AD_P24/Body")[0][2])   # tank hangs under the body


def test_scene_r2_gives_the_sensors_something_to_see(tmp_path):
    from pxr import Usd
    from adp24.step1 import build
    sensors, mounts = _cfgs()
    b = build.build(str(R2 / "adp24_phase1.usda"), str(tmp_path / "out.usda"), sensors, mounts, "r", "p", 1280, 720)
    st = Usd.Stage.Open(str(tmp_path / "out.usda"))
    scan = build.lidar_scan(st, sensors["lidar"], rng=None)
    assert scan["returns"] > 5000
    assert set(scan["hit_prims"]) == {"/World/Ground", "/World/IndustrialWall", build.WALL + "_PaintedArea"}
    cam = build.camera_model(st, 1280, 720)
    hfov = 2 * np.degrees(np.arctan(640 / cam["fx"]))
    assert abs(hfov - sensors["camera"]["hfov_deg"]) < 0.01
    z, _, hits, boxes = build.analytic_camera_depth(st, cam, step=8)
    assert (z > 0).all() and abs(np.median(z) - 2.62) < 0.02      # 3.0 m minus the 0.38 m camera mount
    seen = [boxes[i].path for i in hits.idx]
    for p in (build.WALL, build.WALL + "_PaintedArea"):           # both colours fill part of the picture
        assert seen.count(p) > 0.2 * len(seen)
    left = np.array([p.endswith("_PaintedArea") for p in seen]).reshape(z.shape)
    assert left[:, 0].all() and not left[:, -1].any()             # drone's left is the picture's left: not mirrored
    assert b["record"]["semantic_labels"][build.WALL + "_PaintedArea"] == "wall_painted"
    assert abs(b["record"]["surface"]["standoff_m"] - 3.0) < 1e-6
    assert b["record"]["surface"]["camera_incidence_deg"] < 0.01


def test_script_refuses_missing_phase1_camera(tmp_path):
    from pxr import Usd
    p1 = phase1_like.make(tmp_path / "p1.usda")
    s = Usd.Stage.Open(str(p1))
    s.RemovePrim("/World/AD_P24/Sensors/RGBCamera")
    s.GetRootLayer().Save()
    r = subprocess.run([sys.executable, str(REPO / "simulation/isaac/scripts/phase2_step1_sensorized_v2.py"),
                        "--phase1", str(p1), "--out", str(tmp_path / "run"), "--run-id", "x",
                        "--rgb-backend", "test_pattern"], capture_output=True, text=True, cwd=str(REPO), timeout=600)
    assert r.returncode == 1 and "must be preserved" in r.stderr + r.stdout and "STEP1_STATUS=FAIL" in r.stdout
