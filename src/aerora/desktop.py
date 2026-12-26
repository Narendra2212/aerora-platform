"""Starts the platform: the local service, and the window that shows it."""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import secrets
import socket
import sys
import threading
import time
import traceback
from pathlib import Path

import uvicorn

from .api import create_app
from .hub import Hub, load_connectors
from .paths import data_dir, find_workspace, write_private
from .seed import seed_if_empty
from .services import Services
from .store import Store
from .team import addresses, certificate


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


class _Quiet(uvicorn.Server):
    """The team server leaves Ctrl+C to the window's server, which stops both."""

    @contextlib.contextmanager
    def capture_signals(self):
        yield


def _team_server(store, services, data):
    """The same app for other computers, if a person turned it on. A problem here never stops the window."""
    want = store.setting("server") or {}
    store.save_setting("server.error", None)
    if not want.get("on"):
        return None, None
    try:
        names = sorted({*addresses(), *want["names"]})
        cert, key, mark = certificate(data / "tls", names)
        sock = socket.socket()
        sock.bind(("0.0.0.0", want["port"]))
        app = create_app(store, services.hub, "", "", want["port"], services, names)
        server = _Quiet(uvicorn.Config(app, log_config=None, access_log=False, lifespan="off", ssl_certfile=cert, ssl_keyfile=key, server_header=False))
    except Exception as e:  # noqa: BLE001 - shown on the Team page
        store.save_setting("server.error", str(e) or type(e).__name__)
        return None, None
    services.network = {"addresses": [f"https://{n}:{want['port']}" for n in names], "fingerprint": mark, "certificate": str(cert)}
    return server, sock


async def _serve(main, sock, team, team_sock):
    side = asyncio.create_task(team.serve(sockets=[team_sock])) if team else None
    try:
        await main.serve(sockets=[sock])
    finally:
        if side:
            team.should_exit = True
            await asyncio.wait([side], timeout=10)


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


def _self_check(workspace):
    """The exit code tells the result, because the packaged window app has no console. The reason of a failure goes to a file."""
    try:
        if not workspace:
            raise RuntimeError("The aerora-platform folder was not found. Add --workspace <folder>")
        from .selfcheck import run
        print(run(workspace))
    except Exception:  # noqa: BLE001 - any error means that the check failed
        report = data_dir() / "self-check.txt"
        report.write_text(traceback.format_exc(), encoding="utf-8")
        print(f"The self-check failed. The reason is in {report}")
        sys.exit(1)


def main():
    p = argparse.ArgumentParser(prog="aerora", description="Aerora engineering platform")
    p.add_argument("--workspace", help="folder that holds the aerora-platform repository")
    p.add_argument("--port", type=int, default=0)
    p.add_argument("--browser", action="store_true", help="print a private link instead of opening a window")
    p.add_argument("--agent", action="store_true", help="run as the MCP server for Claude")
    p.add_argument("--self-check", action="store_true", help="test that the AI agents can run, without using Claude")
    args = p.parse_args()
    if args.agent:
        from .agent_server import main as agent
        return agent()
    workspace = find_workspace(args.workspace)
    if args.self_check:
        return _self_check(workspace)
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
    write_private(data / "agent.json", json.dumps({"port": port, "token": agent_token}))
    hub = Hub(store, load_connectors(workspace, data))
    services = Services(store, hub, data)
    app = create_app(store, hub, ui, agent_token, port, services)
    # log_config=None: the packaged window app has no console for uvicorn to write to
    server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False))
    team, team_sock = _team_server(store, services, data)
    run = lambda: asyncio.run(_serve(server, sock, team, team_sock))  # noqa: E731
    url = f"http://127.0.0.1:{port}/?t={ui}"
    try:
        if args.browser:
            print(f"Aerora is running. Open this private link:\n{url}", flush=True)
            run()
            return
        import webview
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        while not server.started and thread.is_alive():
            time.sleep(0.05)
        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.create_window("Aerora", url, width=1360, height=860, min_size=(960, 600))
        webview.start()
        server.should_exit = True
        # A running vision job stops the GPU worker first, which can take a few minutes.
        thread.join(300 if store.setting("vision.gpu_on") else 20)
    finally:
        (data / "agent.json").unlink(missing_ok=True)


if __name__ == "__main__":
    main()
