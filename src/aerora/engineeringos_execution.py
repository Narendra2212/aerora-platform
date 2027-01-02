"""Run explicitly requested, read-only EngineeringOS workflow steps through Aerora Agents and Hub."""
from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path

from .errors import RuleError
from .store import Store, is_human


class EngineeringWorkflowExecution:
    def __init__(self, store: Store, hub, agents, supervisor):
        self.store, self.hub, self.agents, self.supervisor = store, hub, agents, supervisor
        self.watchers = {}
        self.agents.on_engineering_event = self.event

    def event(self, task_id, actor, event_type, payload):
        self.supervisor.ingest(actor, task_id, f"worker:{task_id}:{uuid.uuid4().hex}", event_type, payload)

    async def start_workflow(self, actor, workflow_id):
        if not is_human(actor):
            raise RuleError("Only a person can start an EngineeringOS workflow")
        if not self.agents.settings()["on"]:
            raise RuleError("Turn on Aerora Agents and set a spending limit before running workflow tasks")
        workflow = next((item for item in self.supervisor.workflows() if item["id"] == workflow_id), None)
        if not workflow:
            raise KeyError(workflow_id)
        started, skipped = [], []
        for task_id in workflow["task_ids"]:
            task = self.supervisor.get(task_id)
            contract = task["contract"]
            if task["status"] != "queued":
                continue
            incomplete = [dep for dep in task["dependencies"] if self.supervisor.get(dep)["status"] != "completed"]
            if incomplete:
                skipped.append({"task_id": task_id, "reason": "Dependencies need independent verification first."})
                continue
            if contract["risk"] != "read" or contract["approvals"]:
                skipped.append({"task_id": task_id, "reason": "Only read-only tasks with no approvals can run automatically."})
                continue
            budget = float(contract.get("budget", {}).get("usd", 0))
            if budget <= 0:
                skipped.append({"task_id": task_id, "reason": "Set a positive per-task model budget in the workflow template."})
                continue
            definition_path = self.store.workspace / ".claude" / "agents" / f"{task['accountable_agent']}.md"
            if not definition_path.is_file():
                skipped.append({"task_id": task_id, "reason": "The specialist definition is unavailable."})
                continue
            definition = definition_path.read_text(encoding="utf-8")
            system_prompt = definition.split("---", 2)[-1].strip() if definition.startswith("---") else definition
            allowed_tools, connector_errors = {}, []
            for connector_id in contract["tool_allowlist"]:
                connector = self.hub.connectors.get(connector_id)
                if not connector or not connector.cfg.get("enabled", True):
                    connector_errors.append(f"{connector_id} is not enabled")
                    continue
                try:
                    tools = await self.hub.tools(connector_id)
                    allowed_tools[connector_id] = [tool["name"] for tool in tools if tool["risk"] == "read"]
                except Exception as exc:  # record unavailable integration context for this task
                    connector_errors.append(f"{connector_id} unavailable: {str(exc)[:150]}")
            connectors = [name for name, tools in allowed_tools.items() if tools]
            context = {
                "task_id": task_id, "objective": task["objective"], "baseline": task["baseline"],
                "inputs": contract["inputs"], "assumptions": contract["assumptions"],
                "acceptance": contract["acceptance"], "verification": contract["verification"],
                "required_outputs": contract["outputs"], "read_only_tools": allowed_tools,
                "unavailable_connectors": connector_errors, "timeout_seconds": contract["timeout_seconds"],
            }
            prompt = ("Work only on this EngineeringOS task. Use read-only discovery and the listed read-only Hub tools. "
                      "Do not modify designs, source files, records, hardware, fabrication outputs or external systems. "
                      "Do not invent missing inputs, measurements or evidence. Clearly mark unavailable tools and missing data. "
                      "Finish with the exact baseline, findings, evidence references, verification performed and blocked items.\n\n" +
                      json.dumps(context, ensure_ascii=False, indent=2))
            specialist_actor = f"agent:engineeringos/{task['accountable_agent']}"
            try:
                self.supervisor.claim(specialist_actor, task_id, task["accountable_agent"])
                self.supervisor.ingest(specialist_actor, task_id, f"workflow-start:{workflow_id}:{task_id}", "started", {"workflow_id": workflow_id})
                run = self.agents.start_engineering_task(
                    specialist_actor, task_id, task["accountable_agent"], prompt, system_prompt,
                    connectors, allowed_tools, min(budget, self.agents.settings()["run_usd"]),
                )
            except (RuleError, OSError, ValueError) as exc:
                try:
                    self.supervisor.ingest(specialist_actor, task_id, f"workflow-start-failed:{workflow_id}:{task_id}",
                                           "failed", {"reason": str(exc)[:250]})
                except (KeyError, RuleError):
                    pass
                skipped.append({"task_id": task_id, "reason": str(exc)[:250]})
                continue
            self.watchers[run["id"]] = asyncio.create_task(self._watch(run["id"], task_id, task["accountable_agent"]))
            started.append({"task_id": task_id, "agent_run_id": run["id"], "agent": task["accountable_agent"]})
        return {"workflow_id": workflow_id, "started": started, "skipped": skipped}

    async def _watch(self, run_id, task_id, agent_name):
        actor = f"agent:engineeringos/{agent_name}"
        try:
            while True:
                run = self.agents.get_row(run_id)
                if run["status"] not in ("running", "waiting"):
                    break
                self.supervisor.heartbeat(actor, task_id, agent_name)
                await asyncio.sleep(15)
            if run["status"] == "done":
                messages = json.loads(run["messages"])
                blocks = messages[-1]["content"] if messages and messages[-1]["role"] == "assistant" else []
                report = "\n\n".join(block.get("text", "") for block in blocks if block.get("type") == "text").strip()
                if not report:
                    report = run["note"] or "The specialist returned without a text report."
                relative = Path(".aerora") / "engineeringos" / "reports" / f"{task_id}-{run_id}.md"
                target = self.store.inside(relative.as_posix())
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(report[:100_000] + "\n", encoding="utf-8")
                evidence = self.store.add_evidence(actor, relative.as_posix(), f"EngineeringOS specialist report for {task_id}", origin=actor)
                self.supervisor.attach_evidence(actor, task_id, evidence["ref"], "output")
                self.supervisor.ingest(actor, task_id, f"workflow-complete:{task_id}:{run_id}", "completed",
                                       {"evidence_ids": [evidence["ref"]], "artifact_hashes": [evidence["data"]["sha256"]],
                                        "cost_usd": run["spent"], "agent_run_id": run_id})
                self.supervisor.request_review("system:engineering-supervisor", task_id, "independent-verifier",
                                               [evidence["ref"]], "Verify the baseline, specialist report claims and attached evidence independently.")
            elif run["status"] == "stopped":
                self.supervisor.ingest(actor, task_id, f"workflow-unknown:{task_id}:{run_id}", "timeout",
                                       {"reason": "The agent run stopped before verified completion.", "agent_run_id": run_id})
            else:
                self.supervisor.ingest(actor, task_id, f"workflow-failed:{task_id}:{run_id}", "failed",
                                       {"reason": run["note"] or run["status"], "agent_run_id": run_id, "cost_usd": run["spent"]})
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            try:
                self.supervisor.ingest(actor, task_id, f"workflow-error:{task_id}:{run_id}", "failed", {"reason": str(exc)[:300]})
            except (KeyError, RuleError):
                pass
        finally:
            self.watchers.pop(run_id, None)

    async def close(self):
        watchers = list(self.watchers.values())
        for watcher in watchers:
            watcher.cancel()
        await asyncio.gather(*watchers, return_exceptions=True)
        self.watchers.clear()
