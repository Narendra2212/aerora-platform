"""Isaac Sim 6.1 photoreal RGB backend (Replicator annotators).

STATUS: UNVERIFIED on the real worker (written against the Isaac Sim 4.x-6.x public APIs:
SimulationApp, omni.usd, omni.replicator.core render_product / AnnotatorRegistry /
orchestrator.step). Labels never come from here - only RGB plus a 'distance_to_image_plane'
depth used by QA to cross-check that the USD camera matches the analytic camera (a frame
whose median |isaac_depth - analytic_depth| exceeds the tolerance is REJECTED by QA).

The data camera is authored by adp24.scene.usd_writer with pxr only (no isaacsim Camera
wrapper, so the Step 1 'set_horizontal_apertures' class of API break cannot recur here).
"""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np

CAMERA_PATH = "/World/DataSensors/DataCamera"


def _isaac_version() -> str:
    root = os.environ.get("ADP24_ISAAC", "/opt/dlami/nvme/adp24/isaac-sim")
    v = Path(root) / "VERSION"
    if v.is_file():
        return "isaac_sim-" + v.read_text().strip().split()[0]
    try:
        import isaacsim  # noqa
        return "isaac_sim-" + str(getattr(isaacsim, "__version__", "unknown"))
    except Exception:
        return "isaac_sim-unknown"


class IsaacRenderer:
    def __init__(self, width: int, height: int, renderer: str = "RaytracedLighting", rt_subframes: int = 8,
                 warmup_frames: int = 20):
        from isaacsim import SimulationApp
        self.app = SimulationApp({"headless": True, "hide_ui": True, "renderer": renderer,
                                  "width": int(width), "height": int(height)})
        import omni.replicator.core as rep  # noqa: E402  (must follow SimulationApp)
        import omni.usd  # noqa: E402
        self.rep = rep
        self.omni_usd = omni.usd
        self.size = (int(width), int(height))
        self.rt_subframes = int(rt_subframes)
        self.warmup = int(warmup_frames)
        self.version = _isaac_version()
        self.rp = None
        self.annot_rgb = None
        self.annot_depth = None
        try:
            rep.orchestrator.set_capture_on_play(False)
        except Exception:
            pass

    def _wait_loaded(self):
        ctx = self.omni_usd.get_context()
        for _ in range(2000):
            self.app.update()
            try:
                _, _, loading = ctx.get_stage_loading_status()
            except Exception:
                loading = 0
            if loading == 0:
                break

    def load(self, usd_path):
        if self.rp is not None:
            for a in (self.annot_rgb, self.annot_depth):
                try:
                    a.detach()
                except Exception:
                    pass
            try:
                self.rp.destroy()
            except Exception:
                pass
        ctx = self.omni_usd.get_context()
        ok = ctx.open_stage(str(usd_path))
        if ok is False:
            raise RuntimeError("Isaac failed to open stage %s" % usd_path)
        self._wait_loaded()
        stage = ctx.get_stage()
        if not stage.GetPrimAtPath(CAMERA_PATH):
            raise RuntimeError("data camera %s missing in %s" % (CAMERA_PATH, usd_path))
        self.rp = self.rep.create.render_product(CAMERA_PATH, self.size)
        self.annot_rgb = self.rep.AnnotatorRegistry.get_annotator("rgb")
        self.annot_depth = self.rep.AnnotatorRegistry.get_annotator("distance_to_image_plane")
        self.annot_rgb.attach([self.rp])
        self.annot_depth.attach([self.rp])
        for _ in range(self.warmup):
            self.app.update()

    def render(self, spec, cam):
        """Move the camera to the spec's pose, render, return (rgb uint8 HxWx3, depth float32 HxW)."""
        from pxr import UsdGeom
        from ..scene.usd_writer import _matrix, camera_world_pose
        if (cam.width, cam.height) != self.size:
            raise ValueError("camera %dx%d != render product %dx%d" % (cam.width, cam.height, *self.size))
        stage = self.omni_usd.get_context().get_stage()
        xf = UsdGeom.Xformable(stage.GetPrimAtPath(CAMERA_PATH))
        ops = xf.GetOrderedXformOps()
        R, t = camera_world_pose(spec)
        if len(ops) == 1 and ops[0].GetOpType() == UsdGeom.XformOp.TypeTransform:
            ops[0].Set(_matrix(R, t))
        else:
            xf.ClearXformOpOrder()
            xf.AddTransformOp().Set(_matrix(R, t))
        self.rep.orchestrator.step(rt_subframes=self.rt_subframes)
        rgb = np.asarray(self.annot_rgb.get_data())
        depth = np.asarray(self.annot_depth.get_data(), dtype=np.float32)
        if rgb.ndim != 3 or rgb.shape[0] != cam.height or rgb.shape[1] != cam.width:
            raise RuntimeError("unexpected rgb annotator output shape %r" % (rgb.shape,))
        depth = np.where(np.isfinite(depth) & (depth >= cam.depth_min) & (depth <= cam.depth_max), depth, 0.0)
        return rgb[..., :3].astype(np.uint8), depth.reshape(cam.height, cam.width).astype(np.float32)

    def close(self):
        try:
            self.rep.orchestrator.wait_until_complete()
        except Exception:
            pass
        self.app.close()
