"""
Minimal MCP stdio server for the Aerora AD-P24 engineering control plane (v0.3.1).

Exposes narrow operations only, all routed through tools/adp24ctl.py:
Claude Code -> MCP -> AWS CLI (profile aerora-adp24) -> SSM -> GPU worker -> S3.
No unrestricted shell, no IAM changes, no deletes.

v0.2 changes (inventory finding F6):
  * tools now call the release-based task runner (remote/adp24_task.sh) instead of the legacy
    remote/*.sh scripts, which launched raw Kit Python and reported "completed" unconditionally;
  * task success is taken from the task log's ADP24_TASK_STATUS line, never from SSM "Success";
  * aerora_status checks isaac-sim/python.sh (the launcher actually used);
  * the error handler no longer references an unbound request on malformed input.

v0.3.1 fix (inventory finding F26): the old main() read one stdin line, handled it fully
(blocking up to an hour inside run_task's SSM poll for a non-detached task), and only then
read the next line. Any other call made while one was in flight - even a fast, read-only
aws_artifacts listing - sat unread in the pipe until the first one finished, and was reported
by the client as "timed out" even though nothing had actually failed. Each request is now
dispatched on its own thread so the stdin loop never stops accepting new calls; adp24_run_task
also now defaults to detach=True over MCP specifically (the local CLI keeps each task's own
synchronous default), since a detached SSM launch returns in seconds and the long wait moves
to adp24_task_status polling, which is cheap and itself unaffected by any other call in flight.
"""
import json
import sys
import threading
import traceback
from pathlib import Path

from .config import CFG

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import adp24ctl  # noqa: E402

# F27: install_autostop is deliberately excluded here - it must only run via adp24ctl.autostop()
# (CLI `autostop`, or the adp24_cost tool's install_autostop action below), which verifies the
# instance's shutdown behaviour first. adp24_run_task itself also now refuses it defensively.
TASK_NAMES = sorted(t for t in adp24ctl.TASKS if t != "install_autostop")

TOOLS = [
    {
        "name": "aerora_status",
        "description": "Preflight: AWS identity/account, worker SSM status, Phase 1 checkpoint presence, "
                       "Phase 2 Step 1 gate (validated marker in S3). Read-only.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "adp24_run_task",
        "description": "Run an AD-P24 task on the GPU worker from a fresh immutable code release. Tasks: "
                       + ", ".join(TASK_NAMES) + ". Params are KEY=VALUE strings (e.g. SCENES=50, SEED=3, "
                       "BACKEND=isaac, DATASET_ID=..., MODEL_RUN=...). smoke=true writes only to experiments/smoke/. "
                       "Long tasks (pipeline, train, evaluate) detach by default: poll with adp24_task_status.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task": {"type": "string", "enum": TASK_NAMES},
                "params": {"type": "array", "items": {"type": "string", "pattern": "^[A-Z][A-Z0-9_]*=[A-Za-z0-9_./:,+-]*$"}},
                "smoke": {"type": "boolean", "default": False},
                "detach": {"type": "boolean"},
            },
            "required": ["task"],
        },
    },
    {
        "name": "adp24_worker",
        "description": "GPU worker power: state | start | stop (this one instance only; never terminates). "
                       "start waits until SSM is Online (typically 2-4 min). Stopping erases the instance-store "
                       "NVMe; Isaac Sim/workspace survive only if persist_isaac has been run. Starting bills GPU time.",
        "inputSchema": {"type": "object", "properties": {"action": {"type": "string", "enum": ["state", "start", "stop"]}},
                        "required": ["action"]},
    },
    {
        "name": "adp24_cost",
        "description": "Cost control. action=report: worker uptime + estimated session spend, EBS/S3 size, recent "
                       "auto-stops, month-to-date actual cost if Cost Explorer is permitted (read-only; ~0.01 USD per call). "
                       "action=install_autostop: verify the worker STOPS (not terminates) on shutdown, then install the "
                       "idle auto-stop (params IDLE_MIN=30, MAX_UPTIME_H=24). action=keepalive: pause auto-stop for a long "
                       "job (params HOURS=N, 0 clears).",
        "inputSchema": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["report", "install_autostop", "keepalive"]},
            "params": {"type": "array", "items": {"type": "string", "pattern": "^[A-Z][A-Z0-9_]*=[A-Za-z0-9_./:,+-]*$"}}},
            "required": ["action"]},
    },
    {
        "name": "adp24_task_status",
        "description": "Fetch the S3 task log for a run id and report RUNNING / FINISHED with its final status.",
        "inputSchema": {"type": "object", "properties": {"run_id": {"type": "string"}}, "required": ["run_id"]},
    },
    {
        "name": "aws_artifacts",
        "description": "List recent AD-P24 S3 artifacts under a prefix (read-only).",
        "inputSchema": {"type": "object", "properties": {"prefix": {"type": "string", "default": "reports/"}}},
    },
]


def _text(x):
    return {"content": [{"type": "text", "text": json.dumps(x, indent=2, default=str)}]}


def _dispatch(name, args):
    if name == "aerora_status":
        return adp24ctl.preflight()
    if name == "adp24_run_task":
        detach = args.get("detach")
        if detach is None:
            detach = True      # F26: always detach over MCP so this call returns in seconds, not up to an hour;
                                # poll adp24_task_status for the result. The local CLI keeps each task's own default.
        return adp24ctl.run_task(args["task"], args.get("params", []), bool(args.get("smoke", False)), detach)
    if name == "adp24_worker":
        return adp24ctl.worker(args["action"])
    if name == "adp24_cost":
        act, prm = args["action"], args.get("params", [])
        if act == "report":
            return adp24ctl.cost_report()
        if act == "install_autostop":
            return adp24ctl.autostop(prm)
        if act == "keepalive":
            return adp24ctl.run_task("keepalive", prm)
        raise adp24ctl.CtlError("unknown cost action %r" % act)
    if name == "adp24_task_status":
        return adp24ctl.status(args["run_id"])
    if name == "aws_artifacts":
        prefix = args.get("prefix", "reports/")
        out = adp24ctl.aws("s3api", "list-objects-v2", "--bucket", CFG.bucket, "--prefix", prefix,
                           "--max-keys", "50", "--output", "json", parse_json=True)
        return {"objects": out.get("Contents", [])}
    raise ValueError(f"Unknown tool: {name}")


def handle(line: str):
    req = None
    try:
        req = json.loads(line)
        method = req.get("method")
        rid = req.get("id")
        if method == "initialize":
            result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": {"name": "aerora-mcp", "version": "0.3.1"}}
        elif method == "notifications/initialized":
            return None
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            params = req.get("params", {})
            try:
                result = _text(_dispatch(params["name"], params.get("arguments", {})))
            except adp24ctl.CtlError as e:
                result = {"content": [{"type": "text", "text": json.dumps({"error": str(e)})}], "isError": True}
        elif method == "ping":
            result = {}
        else:
            return None
        return {"jsonrpc": "2.0", "id": rid, "result": result} if rid is not None else None
    except Exception as e:
        rid = req.get("id") if isinstance(req, dict) else None
        if rid is None:
            return None
        return {"jsonrpc": "2.0", "id": rid,
                "error": {"code": -32000, "message": str(e), "data": traceback.format_exc()}}


_STDOUT_LOCK = threading.Lock()


def _handle_and_reply(line: str) -> None:
    resp = handle(line)
    if resp is not None:
        with _STDOUT_LOCK:                  # concurrent threads must not interleave partial writes
            print(json.dumps(resp), flush=True)


def main():
    # F26: one thread per request. The previous version called handle(line) inline here, so a
    # single slow request (a non-detached task polling SSM for up to an hour) blocked this loop
    # from ever reading the next line - every other call, however fast or read-only, queued behind
    # it until it finished and was reported by the client as timed out. Each request now runs on
    # its own thread so this loop is always free to keep reading and dispatching from stdin. The
    # normal MCP client (Claude Code) keeps this process alive for the whole session, so stdin EOF
    # here only happens on shutdown - the explicit join makes sure a request already in flight at
    # that point still gets to finish and reply instead of being cut off mid-response.
    threads = []
    for line in sys.stdin:
        if not line.strip():
            continue
        t = threading.Thread(target=_handle_and_reply, args=(line,), daemon=True)
        t.start()
        threads.append(t)
    for t in threads:
        t.join()


if __name__ == "__main__":
    main()
