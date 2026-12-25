"""Make `pxr` importable in every runtime we use.

* Isaac Sim 6.1 (`python.sh`): pxr is provided by Kit extensions; on some launch paths it is only
  importable after a SimulationApp has started. ensure_pxr(start_app=True) starts a minimal
  headless app in that case and returns it (caller must close it).
* Offline / CI: `pip install usd-core==25.11` (same pxr 0.25.11 as Isaac Sim 6.1.0).
"""
from __future__ import annotations


def ensure_pxr(start_app: bool = True, renderer: str = "MinimalRendering"):
    try:
        from pxr import Usd  # noqa: F401
        return None
    except ImportError:
        if not start_app:
            raise
    try:
        from isaacsim import SimulationApp  # Isaac Sim >= 4
    except ImportError as e:  # pragma: no cover
        raise ImportError("pxr not importable and Isaac Sim SimulationApp unavailable. "
                          "Install usd-core==25.11 or run via isaac-sim/python.sh") from e
    app = SimulationApp({"headless": True, "hide_ui": True, "disable_viewport_updates": True,
                         "renderer": renderer})
    from pxr import Usd  # noqa: F401,F811
    return app
