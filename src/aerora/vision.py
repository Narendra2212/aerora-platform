"""Vision pipeline on AWS: data, training, evaluation on a fixed test set, and keeping only a better model.

The GPU worker is stopped however the run ends. If this computer loses power or
its connection, an automatic stop on the worker itself is the second safety net.
"""
from __future__ import annotations

import asyncio
import math
import re
import time

from .store import RuleError, now

RESERVE_S = 600  # time kept back for stopping the worker
TEST_SEED = 990001


class Vision:
    poll_s, stop_wait_s, no_log_limit_s = 60, 30, 900

    def __init__(self, store, hub, alert):
        self.store, self.hub, self.alert = store, hub, alert

    def status(self) -> dict:
        return {k: self.store.setting(f"vision.{k}") for k in ("champion", "test_set", "gpu_on", "last")}

    async def _task(self, run, task, params, smoke, deadline) -> dict:
        """Start one job on the worker and wait for it, within the time that the budget allows."""
        began = await self.hub.child(run, "simulation", "adp24_run_task", {"task": task, "params": params, "smoke": smoke, "detach": True})
        if began.get("state") != "DETACHED":
            raise RuleError(f"{task} did not start: {began.get('ssm_stderr_tail') or began.get('state')}")
        self.hub.progress(run, f"{task} started as {began['run_id']}")
        start = time.monotonic()
        while True:
            if time.monotonic() > deadline:
                raise RuleError(f"The spending limit was reached during {task}")
            await asyncio.sleep(self.poll_s)
            s = await self.hub.peek("simulation", "adp24_task_status", {"run_id": began["run_id"]})
            if s["state"] == "FINISHED":
                if s["ADP24_TASK_STATUS"] != "PASS":
                    raise RuleError(f"{task} ended with {s['ADP24_TASK_STATUS']}: {s.get('log_tail', '')[-500:]}")
                self.hub.progress(run, f"{task} passed after {(time.monotonic() - start) / 60:.0f} minutes")
                return s
            if s["state"] == "NO_LOG" and time.monotonic() - start > self.no_log_limit_s:
                raise RuleError(f"{task} never wrote a log")

    async def stop_worker(self, run=None):
        """Keeps trying until AWS confirms that the worker is stopped."""
        for _ in range(6):
            try:
                if run:
                    done = await self.hub.child(run, "simulation", "adp24_worker", {"action": "stop"})
                else:
                    done = self.hub._value(await self.hub.connectors["simulation"].call("adp24_worker", {"action": "stop"}))
                if done.get("state") == "stopped":
                    self.store.save_setting("vision.gpu_on", None)
                    return True
            except Exception:  # noqa: BLE001 - tried again, then reported
                pass
            await asyncio.sleep(self.stop_wait_s)
        self.alert("urgent", "The GPU worker may still be running. Stop it in the AWS console now, because it costs money.")
        return False

    async def pipeline(self, run, args) -> dict:
        smoke, making_test_set = args["purpose"] == "smoke test", args["purpose"] == "create test set"
        test_set, champion = self.store.setting("vision.test_set"), self.store.setting("vision.champion")
        if args["purpose"] == "train" and not test_set:
            raise RuleError("Create the fixed test set first, with purpose 'create test set'")
        if making_test_set and test_set and champion:
            raise RuleError("A fixed test set already exists, and the current model was scored on it. Keep it, so that scores stay comparable")
        if not making_test_set and args["seed"] == (test_set or {}).get("seed", TEST_SEED):
            raise RuleError("Training data needs a different seed than the test set")
        if not smoke:  # the worker refuses to publish real data without this, but only after the GPU time is spent
            gate = (await self.hub.child(run, "simulation", "aerora_status", {})).get("step1_gate") or {}
            if gate.get("validated") is not True:
                raise RuleError("The Isaac Sim sensor check has not passed, so real data would be refused after paying for the GPU. "
                                "The worker was not started. Run the simulator task 'step1' until it passes. A smoke test still works")
        state = await self.hub.child(run, "simulation", "adp24_worker", {"action": "state"})
        if state["state"] != "stopped":
            raise RuleError(f"The worker is {state['state']}. Stop it first, so that this run controls its cost")
        rate = (await self.hub.child(run, "simulation", "adp24_cost", {"action": "report"}))["assumptions"]["worker_usd_per_hour"]
        allowed = min(args["budget_usd"] / rate, args["max_hours"]) * 3600
        if allowed < RESERVE_S * 2:
            raise RuleError(f"The budget allows only {allowed / 60:.0f} minutes at ${rate} an hour. Allow at least 20")
        started = time.monotonic()
        deadline = started + allowed - RESERVE_S
        self.store.save_setting("vision.gpu_on", {"run": run, "since": now()})
        outcome = None
        try:
            async with asyncio.timeout_at(asyncio.get_running_loop().time() + allowed - RESERVE_S):
                await self.hub.child(run, "simulation", "adp24_worker", {"action": "start"})
                await self.hub.child(run, "simulation", "adp24_cost", {"action": "install_autostop",
                                     "params": ["IDLE_MIN=30", f"MAX_UPTIME_H={max(1, math.ceil(allowed / 3600))}"]})
                outcome = await self._work(run, args, smoke, making_test_set, test_set, champion, deadline)
        except TimeoutError:
            raise RuleError("The spending limit was reached, so the run was stopped") from None
        finally:
            stopped = await asyncio.shield(self.stop_worker(run))
            spent = (time.monotonic() - started) / 3600 * rate
            self.hub.progress(run, f"GPU worker {'stopped' if stopped else 'NOT CONFIRMED STOPPED'}. Estimated GPU cost ${spent:.2f}")
            self.store.save_setting("vision.last", {"run": run, "at": now(), "purpose": args["purpose"], "estimated_usd": round(spent, 2),
                                                    "worker_stopped": stopped, "outcome": outcome})
        return outcome

    async def _work(self, run, args, smoke, making_test_set, test_set, champion, deadline) -> dict:
        seed = args["seed"] if not making_test_set else TEST_SEED
        data = await self._task(run, "pipeline", [f"SCENES={args['scenes']}", f"SEED={seed}"], smoke, deadline)
        dataset = data.get("DATASET_ID")
        if not dataset:
            raise RuleError("The data job did not report a dataset")
        if making_test_set:
            self.store.save_setting("vision.test_set", {"dataset": dataset, "seed": seed, "scenes": args["scenes"], "created": now()})
            return {"test_set": dataset}
        extra = [f"SMOKE_PREFIX=experiments/smoke/pipeline/{data['run_id']}"] if smoke else []
        trained = await self._task(run, "train", [f"DATASET_ID={dataset}", *extra, *([f"EPOCHS={args['epochs']}"] if args.get("epochs") else []),
                                                  *(["MAX_STEPS=20"] if smoke else [])], smoke, deadline)
        model = trained["run_id"]
        exam = dataset if smoke else test_set["dataset"]
        if not smoke and exam == dataset:
            raise RuleError("The training data is the same as the test set")
        result = await self._task(run, "evaluate", [f"MODEL_RUN={model}", f"DATASET_ID={exam}", *extra], smoke, deadline)
        score = re.search(r"EVAL_STATUS=PASS ELIGIBLE=(True|False) MIOU=([0-9.]+)", result.get("log_tail", ""))
        if not score:
            raise RuleError("The evaluation did not report a score")
        eligible, miou = score[1] == "True", float(score[2])
        out = {"model": model, "miou": miou, "passed_gates": eligible, "previous_best": (champion or {}).get("miou"), "test_set": exam}
        if smoke:
            return out | {"kept": False, "why": "A smoke test only proves that the pipeline works"}
        best = champion["miou"] if champion else 0
        if not eligible or miou <= best:
            return out | {"kept": False, "why": "It did not pass the quality gates" if not eligible else f"It scored {miou:.4f}, and the current model scored {best:.4f}"}
        await self._task(run, "export", [f"MODEL_RUN={model}", f"DATASET_ID={dataset}"], False, deadline)
        self.store.save_setting("vision.champion", {"model": model, "miou": miou, "test_set": exam, "since": now()})
        return out | {"kept": True, "why": "Best score so far on the fixed test set. It is not approved for flight"}

    def register(self, wf):
        wf.add("vision_pipeline", "critical", "Start the GPU worker, generate data, train, evaluate on the fixed test set, keep the model only if it is better, and stop the worker. Costs money up to the budget.",
               {"purpose": {"type": "string", "enum": ["smoke test", "create test set", "train"]},
                "scenes": {"type": "integer", "minimum": 1, "maximum": 5000}, "seed": {"type": "integer", "minimum": 1, "maximum": 2_000_000_000},
                "epochs": {"type": "integer", "minimum": 1, "maximum": 500},
                "budget_usd": {"type": "number", "exclusiveMinimum": 0, "maximum": 500}, "max_hours": {"type": "number", "exclusiveMinimum": 0, "maximum": 48}},
               self.pipeline, ["purpose", "scenes", "seed", "budget_usd", "max_hours"])
