"""Build a Phase-1-LIKE test stage (same prim paths as the real checkpoint; geometry invented for tests)."""
from pxr import Gf, Usd, UsdGeom, UsdPhysics


def make(path):
    s = Usd.Stage.CreateNew(str(path))
    UsdGeom.SetStageUpAxis(s, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(s, 1.0)
    w = UsdGeom.Xform.Define(s, "/World")
    s.SetDefaultPrim(w.GetPrim())
    UsdPhysics.Scene.Define(s, "/World/PhysicsScene")
    g = UsdGeom.Cube.Define(s, "/World/Ground")
    g.AddTranslateOp().Set(Gf.Vec3d(0, 0, -0.05)); g.AddScaleOp().Set(Gf.Vec3f(20, 20, 0.05))
    wall = UsdGeom.Cube.Define(s, "/World/IndustrialWall")
    wall.AddTranslateOp().Set(Gf.Vec3d(4.0, 0, 3.0)); wall.AddScaleOp().Set(Gf.Vec3f(0.1, 6, 3))
    v = UsdGeom.Xform.Define(s, "/World/AD_P24")
    v.AddTranslateOp().Set(Gf.Vec3d(0, 0, 2.0))
    for i in range(1, 7):
        UsdGeom.Cylinder.Define(s, "/World/AD_P24/Motor_%d" % i)
    for p in ("PaintTank", "PaintChannel_1", "PaintChannel_2"):
        UsdGeom.Cube.Define(s, "/World/AD_P24/" + p).AddScaleOp().Set(Gf.Vec3f(0.1, 0.1, 0.1))
    n = UsdGeom.Sphere.Define(s, "/World/AD_P24/Nozzle")   # F29: bare, no PaintSystem Xform - matches the real baseline
    n.AddTranslateOp().Set(Gf.Vec3d(0.5, 0, 0))
    UsdGeom.Xform.Define(s, "/World/AD_P24/Sensors")
    c = UsdGeom.Camera.Define(s, "/World/AD_P24/Sensors/RGBCamera")
    m = Gf.Matrix4d(0, -1, 0, 0,  0, 0, 1, 0,  -1, 0, 0, 0,  0.4, 0, 0, 1)   # looks along +X (toward the wall)
    c.AddTransformOp().Set(m)
    c.GetFocalLengthAttr().Set(18.0)
    s.GetRootLayer().Save()
    return path
