"""Configuration loading and run-id helpers."""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Dict

REPO_ROOT = Path(__file__).resolve().parent.parent


def load_yaml(path) -> Dict[str, Any]:
    text = Path(path).read_text(encoding="utf-8-sig")
    if str(path).endswith(".json"):
        return json.loads(text)
    try:
        import yaml  # type: ignore
    except ImportError:
        # Runtimes without pyyaml (possible inside Isaac Sim's Python): use the JSON mirror that
        # `adp24ctl release` writes next to every YAML config (<name>.yaml.json).
        mirror = Path(str(path) + ".json")
        if mirror.is_file():
            return json.loads(mirror.read_text(encoding="utf-8"))
        raise RuntimeError("pyyaml is not installed and no JSON mirror exists for %s" % path)
    data = yaml.safe_load(text)
    return data or {}


def deep_merge(base: Dict[str, Any], over: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(path, overrides=None) -> Dict[str, Any]:
    """Load a YAML config. A top-level `extends: other.yaml` (relative) is merged first."""
    path = Path(path)
    cfg = load_yaml(path)
    parent = cfg.pop("extends", None)
    if parent:
        cfg = deep_merge(load_config(path.parent / parent), cfg)
    if overrides:
        cfg = deep_merge(cfg, overrides)
    return cfg


def config_hash(cfg: Dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(cfg, sort_keys=True, default=str).encode()).hexdigest()


def utc_stamp() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%d_%H%M%S")


def utc_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


RUN_ID_RE = re.compile(r"^adp24_[a-z0-9_]+_\d{8}_\d{6}$")


def make_run_id(kind: str) -> str:
    kind = re.sub(r"[^a-z0-9_]", "_", kind.lower())
    return "adp24_%s_%s" % (kind, utc_stamp())


def git_commit(root: Path = REPO_ROOT) -> str:
    env_commit = os.environ.get("ADP24_GIT_COMMIT")
    if env_commit:
        return env_commit
    try:
        c = subprocess.run(["git", "-C", str(root), "rev-parse", "--short", "HEAD"],
                           capture_output=True, text=True, timeout=10)
        if c.returncode == 0:
            dirty = subprocess.run(["git", "-C", str(root), "status", "--porcelain"],
                                   capture_output=True, text=True, timeout=10).stdout.strip()
            return c.stdout.strip() + ("-dirty" if dirty else "")
    except Exception:
        pass
    rel = REPO_ROOT / "RELEASE_ID"
    if rel.is_file():
        return rel.read_text().strip()
    return "UNKNOWN"


def sha256_file(path, chunk=1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(chunk), b""):
            h.update(b)
    return h.hexdigest()


def write_json(path, obj) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, sort_keys=False, default=_json_default), encoding="utf-8")
    os.replace(tmp, path)


def _json_default(o):
    try:
        import numpy as np
        if isinstance(o, np.generic):
            return o.item()
        if isinstance(o, np.ndarray):
            return o.tolist()
    except ImportError:
        pass
    if isinstance(o, Path):
        return str(o)
    raise TypeError("not JSON serialisable: %r" % type(o))
