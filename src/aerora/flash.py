"""Flashing a board on the bench: one approved image, one named probe, read back and recorded.

The debugger's own flash tools are blocked, so every flash goes through this workflow and its approval.
"""
from __future__ import annotations

import datetime as dt
import json
import re

from .store import RuleError, sha256

DIRECT = {"flash_program", "flash_erase", "run_firmware"}
PROBE = re.compile(r"^\d+\.\s+(.+)$", re.M)


def _found(text) -> list[dict]:
    """The probes in the debugger's list, with their USB serial numbers."""
    out = []
    for block in re.split(r"\n(?=\d+\.\s)", str(text)):
        if name := PROBE.search(block):
            serial = re.search(r"Serial:\s*(\S+)", block)
            out.append({"name": name[1].strip(), "serial": serial[1] if serial else None})
    return out


class Flasher:
    def __init__(self, store, hub, security):
        self.store, self.hub, self.security = store, hub, security
        hub.guards.append(self._guard)

    @staticmethod
    def _guard(cid, tool, args):
        if cid == "debugger" and tool in DIRECT:
            raise RuleError("Boards are flashed with the flash_board automation, which checks the image and records the result")

    def targets(self) -> dict:
        return json.loads((self.store.workspace / "config" / "flash_targets.json").read_text(encoding="utf-8"))

    def status(self) -> dict:
        return {"targets": self.targets(), "history": self.store.setting("flash.history", [])}

    def image(self, evidence: str):
        """The firmware file behind an evidence record, unchanged since it was recorded."""
        ev = self.store.get(evidence)
        if ev["kind"] != "evidence":
            raise RuleError(f"{evidence} is not evidence. Add the firmware file as evidence first")
        self.store.check_evidence(ev)
        path = self.store.inside(ev["data"]["path"])
        if path.suffix.lower() not in (".elf", ".hex"):
            raise RuleError("Use an .elf or .hex image. A .bin file does not say where it belongs in memory")
        return ev, path

    async def flash(self, run_id, a) -> dict:
        target = self.targets().get(a["target"])
        if not target:
            raise RuleError(f"Unknown board '{a['target']}'. Use one of: {', '.join(self.targets())}")
        if not a["propellers_removed"] or not a["power_stage_off"]:
            raise RuleError("Remove the propellers and disconnect the motor power first. Then say so in the request")
        ev, path = self.image(a["image"])
        component = self.store.get(a["component"]) if a.get("component") else None
        if component and component["kind"] != "component":
            raise RuleError(f"{a['component']} is not a serialised component")
        if component:
            craft = [c for c in self.store.get(component["ref"])["links"] if c["kind"] == "aircraft" and c["status"] in ("released", "in_service")]
            if craft:
                raise RuleError(f"{component['ref']} is part of {craft[0]['ref']}, which is {craft[0]['status'].replace('_', ' ')}. Take the aircraft out of service first")
        if a["purpose"] == "release":
            self.security.require_signed(a.get("release") or "", ev["data"]["sha256"])
        say = lambda text: self.hub.progress(run_id, text)  # noqa: E731
        step = lambda tool, args=None: self.hub.child(run_id, "debugger", tool, args)  # noqa: E731
        probes = _found(await step("list_probes"))
        mine = [p for p in probes if a["probe"] in (p["name"], p["serial"])]
        if len(mine) != 1 or sum(mine[0]["name"] in p["name"] for p in probes) != 1:
            raise RuleError(f"Connect exactly one probe named {a['probe']}. Found: {', '.join(p['name'] + (' (' + p['serial'] + ')' if p['serial'] else '') for p in probes) or 'none'}")
        opened = str(await step("connect", {"probe_selector": mine[0]["name"], "target_chip": target["chip"], "speed_khz": target.get("speed_khz", 4000), "connect_under_reset": True, "halt_after_connect": True}))
        session = re.search(r"Session ID:\s*(\S+)", opened)
        if not session:
            raise RuleError("The debugger connected, but gave no session. Nothing was flashed")
        session, wrote, verified = session[1], False, False
        try:
            if sha256(path) != ev["data"]["sha256"]:
                raise RuleError("The image changed after it was approved. Nothing was flashed")
            say(f"Writing {path.name} to {a['target']} ({target['chip']})")
            wrote = True
            done = str(await step("flash_program", {"session_id": session, "file_path": str(path), "format": path.suffix[1:].lower(), "verify": True}))
            verified = bool(re.search(r"Verification:\s*Passed", done))
            if not verified:
                raise RuleError("The debugger did not confirm the read-back check")
            await step("reset", {"session_id": session, "reset_type": "hardware", "halt_after_reset": False})
        except Exception as e:
            if wrote and not verified:
                self._note(a, ev, "failed")
                raise RuleError(f"{e}. The board may hold a partly written image. Do not use it until it has been flashed again") from None
            raise
        finally:
            try:
                await step("disconnect", {"session_id": session})
            except RuleError as e:
                say(f"The debugger did not close its session: {e}")
        stamp = f"{dt.datetime.now():%Y%m%d-%H%M%S-%f}"
        out = self.store.workspace / "reports" / "flash" / stamp / "flash.json"
        out.parent.mkdir(parents=True)
        out.write_text(json.dumps({"target": a["target"], "chip": target["chip"], "image": ev["ref"], "sha256": ev["data"]["sha256"], "probe": mine[0], "component": a.get("component"), "purpose": a["purpose"],
                                   "release": a.get("release"), "approved_by": self.hub.run(run_id)["decided_by"], "debugger": done}, indent=1), encoding="utf-8")
        actor = f"workflow:run-{run_id}"
        record = self.store.add_evidence(actor, out.relative_to(self.store.workspace), f"Flashed {a['target']} with {path.name}", [ev["ref"], *([component["ref"]] if component else [])], origin="Flashing")["ref"]
        if component:
            self.store.record(actor, component["ref"], firmware={"image": ev["ref"], "sha256": ev["data"]["sha256"], "evidence": record, "purpose": a["purpose"]})
        self._note(a, ev, "verified")
        return {"flashed": True, "verified": True, "evidence": record, "next": "Run the hardware-in-the-loop scenarios before the propellers go back on."}

    def _note(self, a, ev, result):
        entry = {"at": f"{dt.datetime.now().astimezone().isoformat(timespec='seconds')}", "target": a["target"], "image": ev["ref"], "component": a.get("component"), "purpose": a["purpose"], "result": result}
        self.store.save_setting("flash.history", ([entry] + self.store.setting("flash.history", []))[:50])

    def register(self, wf):
        yes = {"type": "boolean"}
        text = {"type": "string"}
        wf.add("flash_board", "critical", "Flash one board on the bench over ST-Link or J-Link. The image is an evidence record of an .elf or .hex file. Name the probe by its serial number.",
               {"target": text, "image": text, "probe": {"type": "string", "minLength": 4}, "purpose": {"enum": ["bench", "release"]}, "release": text, "component": text, "propellers_removed": yes, "power_stage_off": yes},
               self.flash, ["target", "image", "probe", "purpose", "propellers_removed", "power_stage_off"])
