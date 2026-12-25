"""Phase 2 Step 1 frame capture backends.

isaac_rtx     - Isaac Sim RTX via Replicator annotators on the Phase 1 RGB camera:
                rgb, distance_to_image_plane, semantic_segmentation. The only backend whose
                output may be published as a validated Step 1 artifact.
test_pattern  - offline test double (Lambert shading of the analytic ray cast). Exists so the
                pipeline can be tested without a GPU; the step1 task refuses to publish it.

STATUS: isaac_rtx is UNVERIFIED until the first worker run passes the validator.
"""
from __future__ import annotations

import numpy as np


class IsaacCapture:
    backend = "isaac_rtx"

    def __init__(self, width: int, height: int, renderer: str = "RaytracedLighting", rt_subframes: int = 8,
                 warmup_frames: int = 30):
        from isaacsim import SimulationApp
        self.app = SimulationApp({"headless": True, "hide_ui": True, "renderer": renderer,
                                  "width": int(width), "height": int(height)})
        self.size = (int(width), int(height))
        self.rt_subframes = int(rt_subframes)
        self.warmup = int(warmup_frames)
        self.annot = {}
        self.rp = None

    def open(self, usd_path: str, camera_path: str):
        import omni.replicator.core as rep
        import omni.usd
        self.rep = rep
        try:
            rep.orchestrator.set_capture_on_play(False)
        except Exception:
            pass
        ctx = omni.usd.get_context()
        if ctx.open_stage(str(usd_path)) is False:
            raise RuntimeError("Isaac failed to open stage %s" % usd_path)
        for _ in range(3000):
            self.app.update()
            try:
                if ctx.get_stage_loading_status()[2] == 0:
                    break
            except Exception:
                break
        if not ctx.get_stage().GetPrimAtPath(camera_path):
            raise RuntimeError("camera %s missing after open" % camera_path)
        self.rp = rep.create.render_product(camera_path, self.size)
        for name, kw in (("rgb", {}), ("distance_to_image_plane", {}), ("semantic_segmentation", {"colorize": False})):
            try:
                a = rep.AnnotatorRegistry.get_annotator(name, init_params=kw) if kw else \
                    rep.AnnotatorRegistry.get_annotator(name)
                a.attach([self.rp])
                self.annot[name] = a
            except Exception as e:                       # segmentation is optional (non-blocking)
                if name != "semantic_segmentation":
                    raise
                print("STEP1_NOTE=semantic_segmentation annotator unavailable: %s" % type(e).__name__)
        for _ in range(self.warmup):
            self.app.update()
        # F28: app.update() alone never drives the Replicator annotator graph - only
        # orchestrator.step() does. Without this, the first real step() in frame() can be the
        # annotator pipeline's first trigger ever, and its GPU readback is not guaranteed to have
        # landed by the time get_data() is called (observed on the worker: rgb shape (0,)).
        # Step the real orchestrator here, during warmup, and discard the result.
        for _ in range(3):
            self.rep.orchestrator.step(rt_subframes=self.rt_subframes)

    def frame(self):
        w, h = self.size
        last_shape = None
        for attempt in range(5):                                  # F28: real renderer steps only, never fabricated
            self.rep.orchestrator.step(rt_subframes=self.rt_subframes)
            rgb = np.asarray(self.annot["rgb"].get_data())
            if rgb.ndim == 3 and rgb.shape[:2] == (h, w):
                break
            last_shape = rgb.shape
        else:
            raise RuntimeError("rgb annotator never returned a (%d, %d, C) frame after %d real steps "
                               "(last shape %r)" % (h, w, attempt + 1, last_shape))
        depth = np.asarray(self.annot["distance_to_image_plane"].get_data(), dtype=np.float32).reshape(h, w)
        out = {"rgb": rgb[..., :3].astype(np.uint8), "depth": depth}
        if "semantic_segmentation" in self.annot:
            d = self.annot["semantic_segmentation"].get_data()
            if isinstance(d, dict) and "data" in d:
                out["semantic"] = np.asarray(d["data"]).reshape(h, w)
                out["semantic_info"] = d.get("info", {})
        return out

    def close(self):
        """Never call SimulationApp.close(): Kit ends the process with exit code 0 (F21)."""
        try:
            self.rep.orchestrator.wait_until_complete()
        except Exception:
            pass


class TestPatternCapture:
    """OFFLINE TEST DOUBLE ONLY - never a source of published data."""
    backend = "test_pattern_NOT_FOR_PUBLICATION"

    def __init__(self, width: int, height: int, **_):
        self.size = (int(width), int(height))

    def open(self, usd_path: str, camera_path: str):
        from pxr import Usd
        from . import build
        self.stage = Usd.Stage.Open(str(usd_path))
        self.cam = build.camera_model(self.stage, *self.size)
        self.z, _, self.hits, self.boxes = build.analytic_camera_depth(self.stage, self.cam)

    def frame(self):
        w, h = self.size
        light = np.array([0.4, 0.3, 0.866])
        shade = np.clip(0.25 + 0.75 * np.abs(self.hits.normal @ light), 0, 1).reshape(h, w)
        base = (np.where(self.hits.idx >= 0, (self.hits.idx * 53) % 160 + 60, 30)).reshape(h, w)
        g = np.clip(base * shade, 0, 255).astype(np.uint8)
        rgb = np.stack([g, (g * 0.9).astype(np.uint8), (g * 0.8).astype(np.uint8)], -1)
        sem = np.where(self.hits.idx >= 0, self.hits.idx + 1, 0).reshape(h, w).astype(np.uint32)
        return {"rgb": rgb, "depth": self.z.copy(), "semantic": sem, "semantic_info": {"note": "test pattern ids"}}

    def close(self):
        pass
