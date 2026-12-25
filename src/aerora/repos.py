"""Status of the linked Git repositories (ground station, certification, this platform)."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path


def _run(*cmd, cwd=None) -> str | None:
    try:
        done = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", timeout=20,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def status(workspace: Path) -> list[dict]:
    out = []
    for repo in json.loads((workspace / "config" / "repos.json").read_text(encoding="utf-8")):
        path = (workspace / repo["path"]).resolve()
        info = {**repo, "cloned": (path / ".git").exists()}
        if info["cloned"]:
            log = _run("git", "log", "-1", "--format=%h%x09%cI%x09%s", cwd=path)
            changes = _run("git", "status", "--porcelain", cwd=path)
            ahead = _run("git", "rev-list", "--left-right", "--count", "HEAD...@{upstream}", cwd=path)
            info |= {"branch": _run("git", "branch", "--show-current", cwd=path),
                     "last": dict(zip(("commit", "date", "subject"), log.split("\t", 2))) if log else None,
                     "uncommitted": len(changes.splitlines()) if changes is not None else None,
                     "ahead_behind": ahead.split() if ahead else None}
        if repo.get("github") and shutil.which("gh"):
            for key, args in {"pull_requests": ["pr", "list", "--json", "number,title,url"],
                              "ci": ["run", "list", "--limit", "1", "--json", "name,status,conclusion,url"]}.items():
                raw = _run("gh", *args, "--repo", repo["github"])
                info[key] = json.loads(raw) if raw else None
        out.append(info)
    return out
