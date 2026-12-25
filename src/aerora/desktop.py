"""Starts the platform: the local service, and the window that shows it."""
from __future__ import annotations

import argparse
import json
import os
import secrets
import socket
import sys
import threading
import time
from pathlib import Path

import uvicorn

from .api import create_app
from .hub import Hub, load_connectors
from .paths import data_dir, find_workspace
from .seed import seed_if_empty
from .store import Store


def _lock(folder: Path):
    """Held while the app runs, so that two copies never share one database."""
    f = open(folder / "app.lock", "a+")
    try:
        if sys.platform == "win32":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        _stop("Aerora is already open.")
    return f


def _write_private(path: Path, text: str):
    path.unlink(missing_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        f.write(text)


def _pick_folder() -> str | None:
    from tkinter import Tk, filedialog
    root = Tk()
    root.withdraw()
    folder = filedialog.askdirectory(title="Choose the aerora-platform folder")
    root.destroy()
    return folder or None


def _stop(message: str):
    if sys.platform == "win32" and sys.stderr is None:  # the packaged app has no console
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, "Aerora", 0x10)
    raise SystemExit(message)


def main():
    p = argparse.ArgumentParser(prog="aerora", description="Aerora engineering platform")
    p.add_argument("--workspace", help="folder that holds the aerora-platform repository")
    p.add_argument("--port", type=int, default=0)
    p.add_argument("--browser", action="store_true", help="print a private link instead of opening a window")
    p.add_argument("--agent", action="store_true", help="run as the MCP server for Claude")
    args = p.parse_args()
    if args.agent:
        from .agent_server import main as agent
        return agent()
    workspace = find_workspace(args.workspace)
    if not workspace and not args.browser and (folder := _pick_folder()):
        workspace = find_workspace(folder)
    if not workspace:
        _stop("The aerora-platform folder was not found. Start with --workspace <folder>.")
    data = data_dir()
    lock = _lock(data)  # noqa: F841 - held until the app closes
    store = Store(data / "aerora.db", workspace)
    store.backup(data / "backups")
    seed_if_empty(store)
    sock = socket.socket()
    sock.bind(("127.0.0.1", args.port))
    port, ui, agent_token = sock.getsockname()[1], secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    _write_private(data / "agent.json", json.dumps({"port": port, "token": agent_token}))
    app = create_app(store, Hub(store, load_connectors(workspace, data)), ui, agent_token, port)
    # log_config=None: the packaged window app has no console for uvicorn to write to
    server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False))
    url = f"http://127.0.0.1:{port}/?t={ui}"
    try:
        if args.browser:
            print(f"Aerora is running. Open this private link:\n{url}", flush=True)
            server.run(sockets=[sock])
            return
        import webview
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        while not server.started and thread.is_alive():
            time.sleep(0.05)
        webview.create_window("Aerora", url, width=1360, height=860, min_size=(960, 600))
        webview.start()
        server.should_exit = True
        thread.join(15)
    finally:
        (data / "agent.json").unlink(missing_ok=True)


if __name__ == "__main__":
    main()
