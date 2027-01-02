"""Everything that works behind the API, built once and shared by the window and the network server."""
from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path

from . import bench, bom, design, dgca, fleet, production, repos, reports, weight
from .agents import Agents
from .alerts import Alerts
from .autopilot import Autopilot
from .boards import Boards
from .builder import Builder
from .cad import Cad
from .firmware import Firmware
from .engineering_execution import Execution
from .engineeringos import EngineeringSupervisor
from .engineeringos_execution import EngineeringWorkflowExecution
from .flash import Flasher
from .hil import Hil
from .hub import LOCAL, Hub
from .purchasing import Purchasing
from .repair import Repairs
from .security import Security
from .store import RuleError, Store, is_human
from .team import Team
from .tools import Tools
from .vision import Vision
from .workflows import LocalConnector


class Services:
    def __init__(self, store: Store, hub: Hub, data=None, claude=None):
        """`data` is this app's own folder. `claude` stands in for the Claude client in tests."""
        self.store, self.hub, self.network = store, hub, None
        self.boards, self.team, self.alerts = Boards(store), Team(store), Alerts(store)
        self.repairs, self.firmware, self.cad = Repairs(store, self.boards), Firmware(store, hub), Cad(store, hub)
        self.vision = Vision(store, hub, self.alerts.send)
        self.autopilot = Autopilot(store, hub, self.boards, self.repairs, self.firmware, self.alerts.send)
        self.security = Security(store, hub, data)
        self.flasher, self.hil, self.builder, self.purchasing = Flasher(store, hub, self.security), Hil(store, hub), Builder(store, hub), Purchasing(store, hub)
        self.tools = Tools(store, hub, data)
        self.agents = Agents(store, hub, self.views(), self.alerts.send, claude)
        self.engineeringos = EngineeringSupervisor(store, alert=self.alerts.send, standby=True, connectors=hub.known)
        self.execution = Execution(self.engineeringos, self.agents, hub, self.alerts.send)
        self.engineeringos.local_work.append(self.execution.pump)
        hub.authorizers.append(self.engineeringos.authorize_call)
        hub.approval_checks.append(self.engineeringos.check_approval)
        hub.observers.append(self.engineeringos.on_run)
        hub.on_event = self.alerts.on_run
        wf = hub.connectors[LOCAL] = LocalConnector()
        for part in (self.repairs, self.firmware, self.cad, self.vision, self.security, self.flasher, self.hil, self.builder, self.purchasing):
            part.register(wf)
        wf.add("import_kicad_bom", "write", "Read the parts of a KiCad schematic into the bill of materials. Approved parts are only compared.", {"design": {"type": "string"}},
               lambda run, a: asyncio.to_thread(bom.import_kicad, store, f"workflow:run-{run}", a["design"]), ["design"])
        self._recovery = None

    def views(self) -> dict:
        """The summaries that the agents may read."""
        s = self.store
        issues = lambda: [{k: i[k] for k in ("ref", "title", "status", "data")} for i in s.items("issue") if i["status"] != "closed"]  # noqa: E731
        return {"overview": lambda: {"open_issues": issues(), "records": {r["kind"]: r["n"] for r in s.rows("SELECT kind, count(*) AS n FROM items GROUP BY kind")}}, "progress": lambda: reports.progress(s),
                "boards": lambda: self.boards.list(), "weight": lambda: weight.compute(s), "parts_cost": lambda: bom.totals(s), "system_design": lambda: design.overview(s), "bench": lambda: self.bench(),
                "automation": lambda: {"firmware": self.firmware.status(), "repairs": self.repairs.list(), "vision": self.vision.status(), "autopilot": self.autopilot.status()},
                "purchasing": lambda: self.purchasing.overview(), "production": lambda: production.overview(s), "fleet": lambda: fleet.overview(s), "security": lambda: self.security.overview(),
                "dgca": lambda: dgca.readiness(s), "repositories": lambda: repos.status(s.workspace)}

    def bench(self) -> dict:
        return {"results": bench.recent(self.store), "flash": self.flasher.status(), "hil": self.hil.status()}

    async def start(self):
        self.execution.recover()
        await self.engineeringos.start()
        await asyncio.to_thread(self.repairs.recover)
        if left := self.store.setting("vision.gpu_on"):
            self.alerts.send("urgent", "Aerora closed while the GPU worker was on. It is being stopped now.")
            with self.store.tx():
                self.store.log("system:recovery", "stop-worker", f"run-{left['run']}")
            self._recovery = asyncio.get_running_loop().create_task(self.vision.stop_worker())
        self.autopilot.start()

    async def stop(self):
        await self.engineeringos_execution.close()
        await self.engineeringos.stop()
        await self.autopilot.stop()
        await self.agents.close()
        await self.hub.close()
