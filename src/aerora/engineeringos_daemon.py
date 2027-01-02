"""Standalone EngineeringOS monitor for deployments that need it beyond the UI lifetime."""
from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from .alerts import Alerts
from .engineeringos import EngineeringSupervisor
from .paths import data_dir, find_workspace
from .store import Store


async def _run(store: Store, poll_seconds: int) -> None:
    supervisor = EngineeringSupervisor(store, alert=Alerts(store).send, poll_seconds=poll_seconds, standby=True)
    active = await supervisor.start()
    state = "running" if active else "waiting for the desktop monitor to release its database lock"
    print(f"EngineeringOS supervisor is {state} (poll interval: {poll_seconds}s). Press Ctrl+C to stop.", flush=True)
    try:
        await asyncio.Event().wait()
    finally:
        await supervisor.stop()


def main() -> None:
    parser = argparse.ArgumentParser(prog="aerora-supervisor", description="Run the persistent EngineeringOS monitor")
    parser.add_argument("--workspace", help="folder that holds the aerora-platform repository")
    parser.add_argument("--db", type=Path, help="Aerora SQLite database path (default: the desktop app database)")
    parser.add_argument("--poll-seconds", type=int, default=20)
    args = parser.parse_args()
    if args.poll_seconds < 1:
        parser.error("--poll-seconds must be at least 1")
    workspace = find_workspace(args.workspace)
    if not workspace:
        parser.error("Aerora workspace not found; pass --workspace <folder>")
    db_path = args.db or data_dir() / "aerora.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    store = Store(db_path, workspace)
    try:
        asyncio.run(_run(store, args.poll_seconds))
    except KeyboardInterrupt:
        pass
    finally:
        store.db.close()


if __name__ == "__main__":
    main()
