"""Everything that works behind the API, built once and shared by the window and the network server."""
from __future__ import annotations

import asyncio

from . import bom
from .alerts import Alerts
from .autopilot import Autopilot
from .boards import Boards
from .cad import Cad
from .firmware import Firmware
from .hub import LOCAL, Hub
from .repair import Repairs
from .store import Store
from .team import Team
from .vision import Vision
from .workflows import LocalConnector


class Services:
    def __init__(self, store: Store, hub: Hub):
        self.store, self.hub, self.network = store, hub, None
        self.boards, self.team, self.alerts = Boards(store), Team(store), Alerts(store)
        self.repairs, self.firmware, self.cad = Repairs(store, self.boards), Firmware(store, hub), Cad(store, hub)
        self.vision = Vision(store, hub, self.alerts.send)
        self.autopilot = Autopilot(store, hub, self.boards, self.repairs, self.firmware, self.alerts.send)
        hub.on_event = self.alerts.on_run
        wf = hub.connectors[LOCAL] = LocalConnector()
        for part in (self.repairs, self.firmware, self.cad, self.vision):
            part.register(wf)
        wf.add("import_kicad_bom", "write", "Read the parts of a KiCad schematic into the bill of materials. Approved parts are only compared.", {"design": {"type": "string"}},
               lambda run, a: asyncio.to_thread(bom.import_kicad, store, f"workflow:run-{run}", a["design"]), ["design"])
        self._recovery = None

    async def start(self):
        await asyncio.to_thread(self.repairs.recover)
        if left := self.store.setting("vision.gpu_on"):
            self.alerts.send("urgent", "Aerora closed while the GPU worker was on. It is being stopped now.")
            with self.store.tx():
                self.store.log("system:recovery", "stop-worker", f"run-{left['run']}")
            self._recovery = asyncio.get_running_loop().create_task(self.vision.stop_worker())
        self.autopilot.start()

    async def stop(self):
        await self.autopilot.stop()
        await self.hub.close()
