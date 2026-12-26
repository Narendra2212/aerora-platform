"""Builds and tests a linked repository with the commands in config/repos.json, and keeps the log as evidence."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from . import issues
from .repos import _run
from .store import RuleError

PRIVATE = re.compile(r"KEY|SECRET|TOKEN|PASSWORD|CREDENTIAL|^AWS_|^AERORA_", re.I)
VSWHERE = r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _msvc(env: dict) -> dict:
    """The environment of a Visual Studio x64 prompt."""
    folder = _run(VSWHERE, "-latest", "-products", "*", "-requires", "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property", "installationPath")
    script = Path(folder or "") / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
    if not folder or not script.is_file():
        raise RuleError("Install Visual Studio 2022 with 'Desktop development with C++' first")
    done = subprocess.run(f'cmd /d /s /c ""{script}" >nul && set"', env=env, capture_output=True, text=True, timeout=120, creationflags=NO_WINDOW)
    found = dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)
    if done.returncode or "INCLUDE" not in found:
        raise RuleError("The Visual Studio build tools did not start")
    return found


class Builder:
    def __init__(self, store, hub):
        self.store, self.hub = store, hub

    def _repos(self):
        return json.loads((self.store.workspace / "config" / "repos.json").read_text(encoding="utf-8"))

    def last(self) -> dict:
        return self.store.setting("builds", {})

    async def build(self, run_id, a) -> dict:
        repo = next((r for r in self._repos() if r["name"] == a["repository"]), None)
        cmd = (repo or {}).get("commands", {}).get(a["command"])
        if not cmd:
            raise RuleError("config/repos.json has no such repository or command")
        if cmd.get("platform") and cmd["platform"] != sys.platform:
            raise RuleError(f"'{cmd['label']}' runs only on {'Windows' if cmd['platform'] == 'win32' else cmd['platform']}")
        path = (self.store.workspace / repo["path"]).resolve()
        if not (path / ".git").exists():
            raise RuleError(f"Clone {repo['name']} to {path} first")
        say = lambda text: self.hub.progress(run_id, text)  # noqa: E731
        commit, changes = await asyncio.to_thread(_run, "git", "rev-parse", "HEAD", cwd=path), await asyncio.to_thread(_run, "git", "status", "--porcelain", cwd=path)
        gh = cmd["steps"][0][0] == "gh"  # only GitHub's own tool gets its login
        env = {k: v for k, v in os.environ.items() if not PRIVATE.search(k) or (gh and k in ("GH_TOKEN", "GITHUB_TOKEN"))} | cmd.get("env", {})
        if cmd.get("msvc"):
            env = await asyncio.to_thread(_msvc, env)
        stamp = f"{dt.datetime.now():%Y%m%d-%H%M%S-%f}"
        log = self.store.workspace / "reports" / "builds" / stamp / "build.txt"
        log.parent.mkdir(parents=True)
        failed, started = None, dt.datetime.now()
        with log.open("w", encoding="utf-8") as out:
            out.write(f"{repo['name']} at {commit}{' with local changes' if changes else ''}\n")
            for step in cmd["steps"]:
                args = [self.hub.expand(x) if x.startswith("${") else x for x in step]
                program = shutil.which(args[0], path=env.get("PATH") or env.get("Path"))
                if not program:
                    raise RuleError(f"Program not found: {args[0]}")
                say(" ".join(args))
                out.write(f"\n$ {' '.join(args)}\n")
                out.flush()
                code = await self._step([program, *args[1:]], path, env, out, cmd.get("timeout_min", 60) * 60)
                if code:
                    failed = f"{' '.join(args[:3])} ended with {'a timeout' if code is True else f'code {code}'}"
                    out.write(f"\n{failed}\n")
                    break
        tail = log.read_text(encoding="utf-8", errors="replace")[-3000:]
        ev = self.store.add_evidence("system:builds", log.relative_to(self.store.workspace), f"{repo['name']}: {cmd['label']}", origin=f"commit {commit}")["ref"]
        found = {a["command"]: (f"{repo['name']}: '{cmd['label']}' fails", "high", failed)} if failed else {}
        made = issues.sync(self.store, "system:builds", f"build:{repo['name']}:{a['command']}", repo["area"], found, ev, "Automatic build")
        result = {"commit": commit, "local_changes": bool(changes), "passed": not failed, "evidence": ev, "log": log.relative_to(self.store.workspace).as_posix(), "minutes": round((dt.datetime.now() - started).total_seconds() / 60, 1), "at": f"{started.astimezone().isoformat(timespec='seconds')}"}
        self.store.save_setting("builds", self.last() | {f"{repo['name']}|{a['command']}": result})
        if failed:
            raise RuleError(f"{failed}. The log is {ev}.\n{tail}")
        return result | {"issues": made}

    @staticmethod
    async def _step(args, cwd, env, out, limit) -> int | bool:
        """The exit code, or True after a timeout. A stop ends the whole process tree."""
        more = {"creationflags": NO_WINDOW} if sys.platform == "win32" else {"start_new_session": True}
        p = await asyncio.create_subprocess_exec(*args, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, **more)
        try:
            return await asyncio.wait_for(p.wait(), limit)
        except TimeoutError:
            return True
        finally:
            if p.returncode is None:
                if sys.platform == "win32":
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True, creationflags=NO_WINDOW)
                else:
                    import signal
                    os.killpg(p.pid, signal.SIGKILL)
                await p.wait()

    def register(self, wf):
        wf.add("build_code", "write", "Build or test a linked repository with a command from config/repos.json. It runs that repository's code on this computer.", {"repository": {"type": "string"}, "command": {"type": "string"}}, self.build, ["repository", "command"])
