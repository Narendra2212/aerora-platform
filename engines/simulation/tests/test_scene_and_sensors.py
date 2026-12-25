import json
import math
import xml.dom.minidom

import numpy as np
import pytest

from adp24.classes import CLASS_IDS
from adp24.scene.randomize import sample_scene
from adp24.scene.sdf_writer import rpy_from_matrix, write_world_sdf
from adp24.scene.spec import Material, Primitive, SceneSpec, quat_from_matrix, rot_zyx
from adp24.sensors.models import PinholeCamera, SpinningLidar, camera_optical_pose
from adp24.sensors.raycast import cast, cast_bruteforce


def test_randomizer_deterministic_and_roundtrip(cfgs):
    a = sample_scene(cfgs["environment"], 42).to_dict()
    b = sample_scene(cfgs["environment"], 42).to_dict()
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    assert json.dumps(sample_scene(cfgs["environment"], 43).to_dict(), sort_keys=True) != json.dumps(a, sort_keys=True)
    s = SceneSpec.from_dict(json.loads(json.dumps(a)))
    assert json.dumps(s.to_dict(), sort_keys=True) == json.dumps(a, sort_keys=True)


def test_randomizer_covers_required_variation(cfgs):
    seen = {"wall": set(), "cond": set(), "light": set(), "person": 0, "classes": set()}
    for seed in range(120):
        s = sample_scene(cfgs["environment"], seed)
        seen["wall"].add(s.params["wall_type"])
        seen["cond"].add(s.params["wall_condition"])
        seen["light"].add(s.params["lighting"])
        seen["person"] += s.params["n_persons"] > 0
        seen["classes"] |= {p.class_id for p in s.primitives}
    assert seen["wall"] == {"wall_concrete", "wall_painted", "wall_metal"}
    assert seen["cond"] >= {"clean", "dirty", "worn", "painted", "partially_painted", "reflective", "rough", "damaged"}
    assert seen["light"] == {"daylight", "low_light", "high_intensity", "shadows", "directional", "industrial"}
    assert seen["person"] > 10
    for c in ("pipe", "window", "door", "beam", "obstacle", "person", "structure"):
        assert CLASS_IDS[c] in seen["classes"], c


def test_clutter_keeps_clearance_from_vehicle(cfgs):
    from adp24.planning.gazebo_eval import signed_distance
    for seed in range(60):
        s = sample_scene(cfgs["environment"], seed)
        v = np.array(s.vehicle.position)
        for p in s.primitives:
            if p.class_id in (CLASS_IDS["obstacle"], CLASS_IDS["person"]):
                assert signed_distance(v, p)[0] >= cfgs["environment"]["clutter"]["min_clearance_to_vehicle_m"] - 1e-6


def test_rotation_helpers():
    for yaw, pitch, roll in [(0.3, -0.2, 0.1), (2.0, 0.4, -0.3), (-1.2, 0.0, 0.0)]:
        R = rot_zyx(yaw, pitch, roll)
        assert np.allclose(R @ R.T, np.eye(3))
        assert np.allclose(rpy_from_matrix(R), (roll, pitch, yaw))
        w, x, y, z = quat_from_matrix(R)
        assert abs(w * w + x * x + y * y + z * z - 1) < 1e-9


def _mat():
    return Material("m", (0.5, 0.5, 0.5))


def test_raycast_analytic_primitives():
    box = Primitive("b", "box", 2, 1, _mat(), (0, 5, 0), half_extents=(1, 0.5, 1))
    cyl = Primitive("c", "cylinder", 5, 2, _mat(), (3, 4, 0), radius=0.5, half_length=1)
    sph = Primitive("s", "sphere", 10, 3, _mat(), (-3, 4, 0), radius=0.5)
    gnd = Primitive("g", "plane", 1, 4, _mat(), (0, 0, -2))
    d = np.array([[0, 1, 0], [0.6, 0.8, 0], [-0.6, 0.8, 0], [0, 0, -1]], float)
    h = cast(np.zeros(3), d, [box, cyl, sph, gnd])
    assert np.isclose(h.t[0], 4.5) and h.prim[0] == 0 and np.allclose(h.normal[0], [0, -1, 0])
    assert h.prim[1] == 1 and h.prim[2] == 2 and h.prim[3] == 3 and np.isclose(h.t[3], 2.0)


def test_raycast_culling_matches_bruteforce(cfgs):
    for seed in (5, 77, 123):
        s = sample_scene(cfgs["environment"], seed)
        cam = PinholeCamera.from_config(cfgs["sensors"]["camera"], 0.3)
        R, t = camera_optical_pose(s)
        d = cam.optical_rays() @ R.T
        h = cast(t, d, s.primitives)
        bt, bp = cast_bruteforce(t, d, s.primitives)
        assert (h.prim == bp).all()
        f = np.isfinite(bt)
        assert np.allclose(h.t[f], bt[f])


def test_lidar_model_os1_32(cfgs):
    lid = SpinningLidar.from_config(cfgs["sensors"]["lidar"])
    assert lid.channels == 32 and lid.horizontal_resolution == 512 and lid.rate_hz == 20
    s = sample_scene(cfgs["environment"], 9)
    scan = lid.scan(s, np.random.default_rng(0))
    p = scan["points"]
    r = np.linalg.norm(p[:, :3], axis=1)
    assert p.shape[1] == 6 and len(p) > 1000
    assert r.min() >= lid.range_min - 0.05 and r.max() <= lid.range_max + 0.05
    assert scan["range_image"].shape == (32, 512)
    assert set(np.unique(p[:, 5]).astype(int)) <= set(range(1, 12))


def test_usd_writer_and_validation(cfgs, tmp_path):
    pytest.importorskip("pxr")
    from pxr import Sdf, Usd
    from adp24.scene.usd_writer import validate_scene_usd, write_scene_usd
    s = sample_scene(cfgs["environment"], 11)
    write_scene_usd(s, tmp_path / "scene.usda", cfgs["sensors"])
    v = validate_scene_usd(tmp_path / "scene.usda", s)
    assert v["ok"], v["errors"]
    st = Usd.Stage.Open(str(tmp_path / "scene.usda"))
    wall = st.GetPrimAtPath("/World/Environment/IndustrialWall")
    assert wall.GetAttribute("adp24:classId").GetTypeName() == Sdf.ValueTypeNames.Int
    assert wall.GetAttribute("semantic:Semantics:params:semanticData").Get().startswith("wall_")
    assert st.GetPrimAtPath("/World/AD_P24")                 # USD-safe id; product id recorded as attribute
    assert st.GetPrimAtPath("/World/AD_P24").GetAttribute("adp24:product").Get() == "AD-P24"
    assert not st.GetPrimAtPath("/World/AD-P24")


def test_usd_baseline_is_referenced_not_modified(cfgs, tmp_path):
    pytest.importorskip("pxr")
    from pxr import Usd, UsdGeom
    from adp24.scene.usd_writer import write_scene_usd
    base = tmp_path / "phase1.usda"
    st = Usd.Stage.CreateNew(str(base))
    w = UsdGeom.Xform.Define(st, "/World")
    st.SetDefaultPrim(w.GetPrim())
    UsdGeom.Cube.Define(st, "/World/IndustrialWall")
    UsdGeom.Xform.Define(st, "/World/AD_P24").AddTranslateOp()
    st.GetRootLayer().Save()
    before = base.read_bytes()
    s = sample_scene(cfgs["environment"], 3)
    write_scene_usd(s, tmp_path / "scene.usda", cfgs["sensors"], phase1_baseline=str(base))
    assert base.read_bytes() == before
    st2 = Usd.Stage.Open(str(tmp_path / "scene.usda"))
    assert not st2.GetPrimAtPath("/World/IndustrialWall").IsActive()


def test_sdf_world_is_wellformed(cfgs, tmp_path):
    s = sample_scene(cfgs["environment"], 2)
    write_world_sdf(s, tmp_path / "w.sdf")
    dom = xml.dom.minidom.parse(str(tmp_path / "w.sdf"))
    models = dom.getElementsByTagName("model")
    assert len(models) == len(s.primitives)
    assert dom.getElementsByTagName("include")[0].getElementsByTagName("uri")[0].firstChild.data == "model://adp24"
