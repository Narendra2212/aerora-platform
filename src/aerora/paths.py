import json
import os
import sys
from pathlib import Path


def data_dir() -> Path:
    base = os.environ.get("AERORA_DATA") or (
        Path(os.environ["LOCALAPPDATA"]) / "Aerora" if sys.platform == "win32" else Path.home() / ".local/share/aerora")
    path = Path(base)
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_private(path: Path, text: str):
    """A file that only this user can read."""
    path.unlink(missing_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        f.write(text)


def is_workspace(path: Path) -> bool:
    return (path / "config" / "connectors.json").is_file() and (path / "config" / "repos.json").is_file()


def find_workspace(given: str | None = None) -> Path | None:
    """The folder that holds this repository: as given, as saved, or above the current one."""
    saved = data_dir() / "settings.json"
    if given:
        path = Path(given).resolve()
        if not is_workspace(path):
            return None
        saved.write_text(json.dumps({"workspace": str(path)}), encoding="utf-8")
        return path
    options = [Path.cwd(), *Path.cwd().parents, *Path(__file__).resolve().parents]
    if saved.exists():
        options.insert(0, Path(json.loads(saved.read_text(encoding="utf-8"))["workspace"]))
    return next((p for p in options if is_workspace(p)), None)
