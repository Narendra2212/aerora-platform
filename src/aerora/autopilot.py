"""Watches board and model files and runs their checks when they change."""
from __future__ import annotations

import asyncio
import datetime as dt

from . import fleet, issues, reports
from .boards import find_cli
from .store import now, sha256


class Autopilot:
    poll_s = 60

    def __init__(self, store, hub, boards, repairs, firmware, alert):
        self.store, self.hub, self.boards, self.repairs, self.firmware, self.alert = store, hub, boards, repairs, firmware, alert
        self._seen, self._task, self.busy, self.error = {}, None, "", ""

    @property
    def on(self) -> bool:
        return self.store.setting("autopilot.on", True)

    def status(self) -> dict:
        return {"on": self.on, "busy": self.busy, "error": self.error, "kicad": bool(find_cli()), "history": self.store.setting("autopilot.history", [])}

    def switch(self, actor, on: bool) -> dict:
        self.store.save_setting("autopilot.on", on)
        with self.store.tx():
            self.store.log(actor, "autopilot", "settings", {"on": on})
        return self.status()

    def _note(self, what, text):
        self.store.save_setting("autopilot.history", ([{"at": now(), "what": what, "text": text}] + self.store.setting("autopilot.history", []))[:30])

    def start(self):
        self._task = asyncio.get_running_loop().create_task(self._loop())

    async def stop(self):
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _loop(self):
        while True:
            try:
                if self.on:
                    await self.tick()
                await self._weekly()
                await self._maintenance()
                self.error = ""
            except Exception as e:  # noqa: BLE001 - one bad round must not end the watch
                self.error = str(e) or type(e).__name__
            finally:
                self.busy = ""
            await asyncio.sleep(self.poll_s)

    def _settled(self, key, mark) -> bool:
        """True once the files are the same in two rounds, so that a half-saved design is not checked."""
        same, self._seen[key] = self._seen.get(key) == mark, mark
        return same

    async def tick(self):
        tried = self.store.setting("autopilot.tried", {})
        if find_cli() and not any(r["status"] == "applying" for r in self.repairs.list()):
            for b in await asyncio.to_thread(self.boards.list):
                mark = await asyncio.to_thread(lambda: self.boards.fingerprint(*self.boards.design(b["path"])))
                if b["check_is_current"] or not self._settled(b["path"], mark) or tried.get(b["path"]) == mark:
                    continue
                self.store.save_setting("autopilot.tried", tried := tried | {b["path"]: mark})
                self.busy = f"Checking {b['name']}"
                try:
                    r = await asyncio.to_thread(issues.check_design, self.store, self.boards, "system:autopilot", b["path"])
                except Exception as e:  # noqa: BLE001 - noted, and tried again after the next change
                    self._note(b["name"], f"The check failed: {e}")
                    self.alert("default", "An automatic design check could not finish.")
                    continue
                worse, i = (r["change"] or {}).get("worse", []), r["issues"]
                self._note(b["name"], (f"Worse: {'; '.join(worse)}. " if worse else "Better. " if (r["change"] or {}).get("better") else "First check. " if not r["change"] else "No change in the result. ")
                           + f"{len(i['new'])} new issues, {len(i['back'])} came back, {len(i['fixed'])} look fixed.")
                if worse:
                    self.alert("high", "A board check got worse after a change.")
        await self._model(tried)

    async def _model(self, tried):
        s = self.firmware.status()
        if not s["model"] or s["current"] or all(x["missing"] for x in s["scenarios"]):
            return
        mark = [await asyncio.to_thread(sha256, self.firmware.model()), self.firmware._config()[1]]
        if self._settled("model", mark) and tried.get("model") != mark:
            self.store.save_setting("autopilot.tried", tried | {"model": mark})
            run = await self.hub.request("system:autopilot", "aerora", "firmware_regression", {}, "The flight model or its scenarios changed")
            self._note("Flight model", f"Started the firmware regression as run {run['id']}")

    async def _weekly(self):
        last = self.store.setting("weekly.last")
        if self.store.setting("weekly.on", True) and (not last or dt.datetime.now() - dt.datetime.fromisoformat(last["at"]) >= dt.timedelta(days=7)):
            self.busy = "Writing the weekly report"
            r = await asyncio.to_thread(reports.weekly, self.store, "system:weekly")
            self.alert("default", f"The weekly report is ready: {r['overdue']} overdue tasks, {r['blocked_milestones']} blocked milestones.")

    async def _maintenance(self):
        """Once a day, open the maintenance that has become due."""
        today = f"{dt.date.today()}"
        if self.store.setting("fleet.planned") != today:
            made = (await asyncio.to_thread(fleet.plan, self.store, "system:fleet"))["opened"]
            self.store.save_setting("fleet.planned", today)
            if made:
                self.alert("high", f"Maintenance is due: {len(made)} new records.")
