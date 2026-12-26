#!/usr/bin/env python3
"""Aerora AD-P24 local control plane: Claude Code / MCP / PowerShell -> AWS CLI -> SSM -> GPU worker.

    python tools/adp24ctl.py preflight
    python tools/adp24ctl.py release
    python tools/adp24ctl.py run <task> [KEY=VALUE ...] [--smoke] [--detach] [--release <id>]
    python tools/adp24ctl.py status <run_id>
    python tools/adp24ctl.py gate
    python tools/adp24ctl.py worker state|start|stop      (start waits until SSM is Online)
    python tools/adp24ctl.py cost                         (uptime, estimated spend, storage, budget hints)
    python tools/adp24ctl.py autostop [IDLE_MIN=30 MAX_UPTIME_H=24]   (install the worker idle auto-stop)
    python tools/adp24ctl.py keepalive HOURS=N            (pause auto-stop for a long job; HOURS=0 clears)

Tasks (executed by remote/adp24_task.sh on the worker):
    worker_inventory  backup_worker  restore_isaac  persist_isaac  step1  step2  pipeline  setup_training_env
    train  evaluate  export  gazebo_planning

Guarantees enforced here (in addition to the worker-side gates):
  * account must be 273709947018; the aws-admin profile is refused
  * code is shipped as an immutable release tarball (s3://.../automation/releases/<id>.tar.gz) and
    extracted to its own directory on the worker - it never overwrites the worker's working
    scripts (inventory finding F3)
  * Base64 bash payload -> SSM AWS-RunShellScript -> real CommandId -> GetCommandInvocation;
    SSM "Success" is never treated as task success: the final ADP24_TASK_STATUS line in the
    task log (pulled from S3, because SSM stdout truncates at 24k chars) decides.
Stdlib only (runs in the existing .venv\\aerora-mcp on Windows).
"""
from __future__ import annotations

import argparse
import base64
import datetime as _dt
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ACCOUNT = os.environ.get("AERORA_ACCOUNT_ID", "273709947018")
PROFILE = os.environ.get("AERORA_AWS_PROFILE", "aerora-adp24")
REGION = os.environ.get("AERORA_AWS_REGION", "us-east-1")
BUCKET = os.environ.get("AERORA_S3_BUCKET", "aerora-adp24-273709947018-us-east-1")
INSTANCE = os.environ.get("AERORA_WORKER_INSTANCE", "i-049bfc8c905599866")
WORKER_BASE = os.environ.get("ADP24_WORKER_BASE", "/opt/dlami/nvme/adp24")
PHASE1_PREFIX = "simulation/phase1/adp24_phase1_20260930_095714/"

TASKS = {
    # task: (default timeout s, detach by default)
    "worker_inventory": (600, False),
    "backup_worker": (7200, False),
    "restore_isaac": (7200, False),
    "persist_isaac": (7200, False),
    "step1": (3600, False),
    "install_autostop": (600, False),
    "keepalive": (300, False),
    "step2": (3600, False),
    "pipeline": (6 * 3600, True),
    "setup_training_env": (3600, False),
    "train": (24 * 3600, True),
    "evaluate": (3 * 3600, True),
    "export": (3600, False),
    "gazebo_planning": (3600, False),
}
RELEASE_PATHS = ["adp24", "configs", "simulation", "training", "evaluation", "deployment", "ros2", "remote",
                 "registry", "tools/adp24ctl.py", "tools/phase2/validate_phase2_step1.py"]
EXCLUDE_DIRS = {"__pycache__", ".pytest_cache", ".venv", "output", "generated"}
KV_RE = re.compile(r"^[A-Z][A-Z0-9_]*=[A-Za-z0-9_./:,+-]*$")


class CtlError(RuntimeError):
    pass


def _utc_stamp() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%d_%H%M%S")


def aws(*args, parse_json=False, allow_fail=False):
    cmd = ["aws", "--profile", PROFILE, "--region", REGION, *args]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 and not allow_fail:
        raise CtlError("aws %s failed (%d): %s" % (" ".join(args[:2]), r.returncode, (r.stderr or r.stdout).strip()[:600]))
    if parse_json:
        return json.loads(r.stdout) if r.stdout.strip() else {}
    return r if allow_fail else r.stdout


# ----------------------------------------------------------------------------------------- checks

def check_identity() -> dict:
    if PROFILE == "aws-admin":
        raise CtlError("Refusing to run with the aws-admin profile. Use the least-privilege aerora-adp24 profile.")
    ident = aws("sts", "get-caller-identity", "--output", "json", parse_json=True)
    if ident.get("Account") != ACCOUNT:
        raise CtlError("AWS account %s != expected %s" % (ident.get("Account"), ACCOUNT))
    return ident


def worker_ping() -> str:
    info = aws("ssm", "describe-instance-information", "--filters", "Key=InstanceIds,Values=%s" % INSTANCE,
               "--output", "json", parse_json=True)
    lst = info.get("InstanceInformationList", [])
    return lst[0].get("PingStatus", "Unknown") if lst else "NotRegistered"


# Cost assumptions (ESTIMATES for awareness only; the AWS bill is authoritative). Override via env.
HOURLY_USD = float(os.environ.get("AERORA_WORKER_HOURLY_USD", "2.52"))   # g7.2xlarge on-demand us-east-1 (3rd-party list, 2026-10)
S3_USD_GB_MONTH = float(os.environ.get("AERORA_S3_USD_GB_MONTH", "0.023"))
EBS_USD_GB_MONTH = float(os.environ.get("AERORA_EBS_USD_GB_MONTH", "0.08"))


def instance_info() -> dict:
    d = aws("ec2", "describe-instances", "--instance-ids", INSTANCE, "--output", "json", parse_json=True)
    i = d["Reservations"][0]["Instances"][0]
    vols = [b.get("Ebs", {}).get("VolumeId") for b in i.get("BlockDeviceMappings", []) if b.get("Ebs")]
    return {"state": i["State"]["Name"], "type": i.get("InstanceType"), "launch_time": i.get("LaunchTime"),
            "volumes": vols}


def instance_state() -> str:
    return instance_info()["state"]


def _uptime_h(info: dict):
    if info.get("state") != "running" or not info.get("launch_time"):
        return None
    t = _dt.datetime.fromisoformat(str(info["launch_time"]).replace("Z", "+00:00"))
    return round((_dt.datetime.now(_dt.timezone.utc) - t).total_seconds() / 3600.0, 2)


def worker_cost_now() -> dict:
    info = instance_info()
    up = _uptime_h(info)
    out = {"state": info["state"], "instance_type": info["type"]}
    if up is not None:
        out.update(uptime_h=up, est_session_usd=round(up * HOURLY_USD, 2),
                   note="estimate at %.2f USD/h on-demand; stop the worker when done" % HOURLY_USD)
    return out


def cost_report() -> dict:
    """Read-only cost view. Cost Explorer is queried once per call (AWS charges ~0.01 USD per CE request)."""
    check_identity()
    out = {"worker": worker_cost_now(), "assumptions": {
        "worker_usd_per_hour": HOURLY_USD, "s3_usd_per_gb_month": S3_USD_GB_MONTH, "ebs_usd_per_gb_month": EBS_USD_GB_MONTH,
        "status": "ESTIMATES (list prices, verify on the AWS bill)"}}
    info = instance_info()
    if info["volumes"]:
        r = aws("ec2", "describe-volumes", "--volume-ids", *info["volumes"], "--output", "json", parse_json=False,
                allow_fail=True)
        try:
            vols = json.loads(r.stdout)["Volumes"]
            gb = sum(v["Size"] for v in vols)
            out["ebs"] = {"provisioned_gb": gb, "est_usd_month": round(gb * EBS_USD_GB_MONTH, 2),
                          "note": "billed even while the worker is stopped"}
        except (ValueError, KeyError):
            out["ebs"] = {"note": "ec2:DescribeVolumes not permitted (see infra/cost/README.md)"}
    r = aws("s3", "ls", "s3://%s/" % BUCKET, "--recursive", allow_fail=True)
    by = {}
    for line in (r.stdout or "").splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4 and parts[2].isdigit():
            top = "/".join(parts[3].split("/")[:2])
            by[top] = by.get(top, 0) + int(parts[2])
    tot = sum(by.values())
    out["s3"] = {"total_gb": round(tot / 1e9, 2), "est_usd_month": round(tot / 1e9 * S3_USD_GB_MONTH, 2),
                 "largest_prefixes_gb": {k: round(v / 1e9, 2) for k, v in sorted(by.items(), key=lambda x: -x[1])[:8]}}
    r = aws("s3", "ls", "s3://%s/reports/worker/autostop/" % BUCKET, allow_fail=True)
    out["recent_autostops"] = [l.split()[-1] for l in (r.stdout or "").splitlines() if l.strip()][-5:]
    today = _dt.date.today()
    start = today.replace(day=1)
    end = today + _dt.timedelta(days=1)
    r = aws("ce", "get-cost-and-usage", "--time-period", "Start=%s,End=%s" % (start, end), "--granularity", "MONTHLY",
            "--metrics", "UnblendedCost", "--group-by", "Type=DIMENSION,Key=SERVICE", "--output", "json", allow_fail=True)
    try:
        groups = json.loads(r.stdout)["ResultsByTime"][0]["Groups"]
        svc = {g["Keys"][0]: round(float(g["Metrics"]["UnblendedCost"]["Amount"]), 2) for g in groups}
        out["month_to_date_usd"] = {"total": round(sum(svc.values()), 2),
                                    "by_service": dict(sorted(svc.items(), key=lambda x: -x[1])[:8]),
                                    "source": "AWS Cost Explorer (actual, ~24 h delay)"}
    except (ValueError, KeyError, IndexError):
        out["month_to_date_usd"] = {"note": "ce:GetCostAndUsage not permitted for this profile (see infra/cost/README.md)"}
    return out


def autostop(kvs) -> dict:
    """Verify the worker STOPS (not terminates) on OS shutdown, then install the idle auto-stop."""
    check_identity()
    r = aws("ec2", "describe-instance-attribute", "--instance-id", INSTANCE, "--attribute",
            "instanceInitiatedShutdownBehavior", "--output", "json", allow_fail=True)
    try:
        beh = json.loads(r.stdout)["InstanceInitiatedShutdownBehavior"]["Value"]
    except (ValueError, KeyError):
        raise CtlError("cannot read instanceInitiatedShutdownBehavior (ec2:DescribeInstanceAttribute not permitted?). "
                       "Grant it (infra/cost/AeroraADP24CostReadOnly.json) - auto-stop is never installed unverified.")
    if beh != "stop":
        raise CtlError("instanceInitiatedShutdownBehavior is %r: an OS shutdown would TERMINATE the worker. "
                       "Not installing auto-stop. Changing it is an infrastructure change (human approval)." % beh)
    res = run_task("install_autostop", list(kvs) + ["CONFIRMED_STOP_BEHAVIOR=stop"], _internal=True)
    res["verified_shutdown_behavior"] = beh
    return res


def worker(action: str, wait_s: int = 900) -> dict:
    """state | start | stop the GPU worker (only this instance; needs ec2:Start/StopInstances on it).

    start waits for EC2 'running' and then for SSM PingStatus Online, so a task can follow immediately.
    stop never terminates; the instance-store NVMe is erased (state persisted by persist_isaac survives)."""
    check_identity()
    poll = float(os.environ.get("ADP24_POLL_S", "10"))
    out = {"instance": INSTANCE, "action": action}
    if action == "state":
        out.update(state=instance_state(), worker_ping=worker_ping())
        return out
    if action not in ("start", "stop"):
        raise CtlError("worker action must be state|start|stop")
    before = instance_state()
    out["state_before"] = before
    want = "running" if action == "start" else "stopped"
    if before != want:
        if action == "start" and before not in ("stopped",):
            raise CtlError("instance is %s; wait until it is stopped before starting" % before)
        aws("ec2", "%s-instances" % action, "--instance-ids", INSTANCE, "--output", "json")
    t0 = time.time()
    st = before
    while time.time() - t0 < wait_s:
        st = instance_state()
        if st == want:
            break
        time.sleep(poll)
    out["state"] = st
    if st != want:
        raise CtlError("instance still %s after %d s" % (st, wait_s))
    if action == "start":
        ping = worker_ping()
        while ping != "Online" and time.time() - t0 < wait_s:
            time.sleep(poll)
            ping = worker_ping()
        out["worker_ping"] = ping
        out["ready"] = ping == "Online"
        out["seconds"] = round(time.time() - t0)
        if not out["ready"]:
            raise CtlError("instance running but SSM PingStatus is %s after %d s" % (ping, wait_s))
    else:
        out["seconds"] = round(time.time() - t0)
    return out


def step1_gate() -> dict:
    """A marker counts only if validation/validation_report.json in the same run prefix says PASS
    (a failed run once published a marker - see inventory F21)."""
    r = aws("s3", "ls", "s3://%s/simulation/phase2/step1/" % BUCKET, "--recursive", allow_fail=True)
    keys = [l.split()[-1] for l in (r.stdout or "").splitlines() if l.endswith("/_VALIDATED.json")]
    good, rejected = [], []
    for k in keys:
        if "quarantine" in k:
            continue
        pre = k[: -len("/_VALIDATED.json")].split("simulation/phase2/step1/", 1)[-1]
        rr = aws("s3", "cp", "s3://%s/simulation/phase2/step1/%s/validation/validation_report.json" % (BUCKET, pre), "-",
                 allow_fail=True)
        try:
            ok = rr.returncode == 0 and json.loads(rr.stdout).get("status") == "PASS"
        except ValueError:
            ok = False
        (good if ok else rejected).append(pre)
    return {"validated": bool(good), "markers": good, "rejected_markers": rejected}


def preflight() -> dict:
    out = {"profile": PROFILE, "region": REGION, "bucket": BUCKET, "instance": INSTANCE}
    out["identity"] = check_identity()
    out["worker_ping"] = worker_ping()
    try:
        out["worker_cost"] = worker_cost_now()
    except CtlError as e:
        out["worker_cost"] = {"note": str(e)[:200]}
    r = aws("s3", "ls", "s3://%s/%s" % (BUCKET, PHASE1_PREFIX), allow_fail=True)
    names = [l.split()[-1].rsplit("/", 1)[-1] for l in (r.stdout or "").splitlines() if l.strip()]
    out["phase1_checkpoint"] = {"objects": names,
                                "present": "adp24_phase1.usda" in names and "manifest.json" in names}
    out["step1_gate"] = step1_gate()
    out["ok"] = out["worker_ping"] == "Online" and out["phase1_checkpoint"]["present"]
    return out


# ----------------------------------------------------------------------------------------- release

def _git_short() -> str:
    try:
        r = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
        if r.returncode == 0:
            d = subprocess.run(["git", "-C", str(REPO), "status", "--porcelain"], capture_output=True, text=True)
            return r.stdout.strip() + ("d" if d.stdout.strip() else "")
    except OSError:
        pass
    return "nogit"


def _iter_release_files():
    for rel in RELEASE_PATHS:
        p = REPO / rel
        if p.is_file():
            yield p
        elif p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file() and not (set(f.relative_to(REPO).parts) & EXCLUDE_DIRS) and f.suffix not in (".pyc",):
                    yield f


def build_release(out_dir=None) -> dict:
    rid = "%s_%s" % (_git_short(), _utc_stamp())
    files, manifest = [], []
    for f in _iter_release_files():
        rel = f.relative_to(REPO).as_posix()
        data = f.read_bytes()
        if f.suffix in (".sh", ".py", ".yaml", ".yml", ".sdf", ".xml", ".json", ".cfg", ".txt", ".md", ".launch.py", ".usda"):
            data = data.replace(b"\r\n", b"\n")       # worker scripts must have LF endings
        files.append((rel, data))
        manifest.append({"path": rel, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)})
        if f.suffix in (".yaml", ".yml"):               # JSON mirror for runtimes without pyyaml
            try:
                import yaml  # type: ignore
                mirror = json.dumps(yaml.safe_load(data.decode("utf-8-sig")) or {}, indent=1).encode()
                files.append((rel + ".json", mirror))
            except ImportError:
                pass
    files.append(("RELEASE_ID", (rid + "\n").encode()))
    files.append(("release_manifest.json", json.dumps({"release_id": rid, "files": manifest}, indent=1).encode()))
    out_dir = Path(out_dir or (REPO / "reports" / "releases"))
    out_dir.mkdir(parents=True, exist_ok=True)
    tgz = out_dir / ("%s.tar.gz" % rid)
    with tarfile.open(tgz, "w:gz") as tf:
        for rel, data in files:
            ti = tarfile.TarInfo(rel)
            ti.size = len(data)
            ti.mtime = 0
            ti.mode = 0o755 if rel.endswith(".sh") else 0o644
            tf.addfile(ti, io.BytesIO(data))
    return {"release_id": rid, "tarball": str(tgz), "files": len(manifest)}


def upload_release(rel: dict) -> str:
    key = "automation/releases/%s.tar.gz" % rel["release_id"]
    r = aws("s3api", "head-object", "--bucket", BUCKET, "--key", key, allow_fail=True)
    if r.returncode == 0:
        raise CtlError("release %s already exists in S3 (immutable)" % key)
    aws("s3", "cp", rel["tarball"], "s3://%s/%s" % (BUCKET, key), "--only-show-errors")
    return "s3://%s/%s" % (BUCKET, key)


# ----------------------------------------------------------------------------------------- SSM

def ssm_run(bash: str, timeout_s: int, comment: str) -> dict:
    b64 = base64.b64encode(bash.encode("utf-8")).decode("ascii")
    payload = {"InstanceIds": [INSTANCE], "DocumentName": "AWS-RunShellScript", "Comment": comment[:100],
               "Parameters": {"commands": ["echo %s | base64 -d | bash" % b64],
                              "executionTimeout": [str(int(timeout_s))]},
               "TimeoutSeconds": 600}
    fd, path = tempfile.mkstemp(prefix="adp24_ssm_", suffix=".json")
    os.close(fd)
    try:
        Path(path).write_text(json.dumps(payload), encoding="utf-8")
        cid = aws("ssm", "send-command", "--cli-input-json", "file://%s" % path, "--query", "Command.CommandId",
                  "--output", "text").strip()
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    if not re.match(r"^[0-9a-f-]{36}$", cid):
        raise CtlError("unexpected CommandId %r" % cid)
    deadline = time.time() + timeout_s + 120
    last = {}
    while time.time() < deadline:
        r = aws("ssm", "get-command-invocation", "--command-id", cid, "--instance-id", INSTANCE, "--output", "json",
                allow_fail=True)
        if r.returncode == 0 and r.stdout.strip():
            last = json.loads(r.stdout)
            if last.get("Status") in ("Success", "Failed", "Cancelled", "TimedOut", "Undeliverable", "Terminated"):
                break
        time.sleep(float(os.environ.get("ADP24_POLL_S", "5")))
    last["CommandId"] = cid
    return last


def _remote_bash(release_id: str, task: str, run_id: str, kvs, detach: bool) -> str:
    rel = "%s/releases/%s" % (WORKER_BASE, release_id)
    args = " ".join([task, run_id] + list(kvs))
    run = ("nohup setsid bash remote/adp24_task.sh %s >/dev/null 2>&1 < /dev/null &\necho DETACHED_RUN_ID=%s" % (args, run_id)
           if detach else "bash remote/adp24_task.sh %s" % args)
    return f"""set -uo pipefail
export HOME="${{HOME:-/root}}"
export ADP24_BUCKET={BUCKET}
REL="{rel}"
if [ ! -f "$REL/RELEASE_ID" ]; then
    mkdir -p "$REL.partial" || exit 10
    aws s3 cp "s3://{BUCKET}/automation/releases/{release_id}.tar.gz" "$REL.partial.tgz" --only-show-errors || exit 11
    tar -xzf "$REL.partial.tgz" -C "$REL.partial" || exit 12
    rm -f "$REL.partial.tgz"
    mv "$REL.partial" "$REL" || exit 13
fi
cd "$REL" || exit 14
{run}
"""


def fetch_task_log(run_id: str) -> str:
    dest = REPO / "reports" / "tasks" / run_id
    dest.mkdir(parents=True, exist_ok=True)
    r = aws("s3", "cp", "s3://%s/automation/tasks/%s/task.log" % (BUCKET, run_id), str(dest / "task.log"),
            "--only-show-errors", allow_fail=True)
    if r.returncode != 0 or not (dest / "task.log").is_file():
        return ""
    return (dest / "task.log").read_text(encoding="utf-8", errors="replace")


KEYS = ("ADP24_TASK_STATUS", "S3_RESULT_PREFIX", "S3_MANIFEST_PREFIX", "DATASET_ID", "PIPELINE_SUMMARY_STATUS",
        "NVME_PERSISTENCE", "TARGETED_OVERRIDE_S3", "MISSION_STATUS", "BACKUP_PREFIX", "GATE")


def parse_log(text: str) -> dict:
    out = {}
    for line in text.splitlines():
        m = re.match(r"^([A-Z0-9_]+)=(.*)$", line.strip())
        if m and m.group(1) in KEYS:
            out[m.group(1)] = m.group(2)
    out["state"] = "FINISHED" if "ADP24_TASK_STATUS" in out else ("RUNNING" if text else "NO_LOG")
    return out


def run_task(task: str, kvs, smoke=False, detach=None, release_id=None, timeout_s=None, _internal=False) -> dict:
    if task not in TASKS:
        raise CtlError("unknown task %r (allowed: %s)" % (task, ", ".join(sorted(TASKS))))
    if task == "install_autostop" and not _internal:
        # F27: calling this task directly (CLI `run install_autostop`, or MCP adp24_run_task) skips the
        # instanceInitiatedShutdownBehavior check entirely - it only failed safe before because the
        # worker-side script independently refuses without CONFIRMED_STOP_BEHAVIOR=stop, which only
        # autostop() ever sets. Fail fast and locally instead of wasting a round trip to the worker.
        raise CtlError("install_autostop must be run via `adp24ctl autostop` (CLI) or the adp24_cost MCP "
                       "tool's install_autostop action - both verify the instance's shutdown behaviour "
                       "first. Never run the install_autostop task directly.")
    kvs = list(kvs or [])
    for kv in kvs:
        if not KV_RE.match(kv):
            raise CtlError("bad parameter %r (KEY=VALUE, value chars [A-Za-z0-9_./:,+-])" % kv)
        if kv.startswith("CONFIRMED_STOP_BEHAVIOR=") and not _internal:
            raise CtlError("CONFIRMED_STOP_BEHAVIOR is set by `adp24ctl autostop` after it verifies the instance")
        if kv.startswith("ADP24_"):
            raise CtlError("bad parameter %r (ADP24_* keys are reserved for the worker environment)" % kv)
    if smoke:
        kvs.append("SMOKE=1")
    check_identity()
    ping = worker_ping()
    if ping != "Online":
        raise CtlError("worker %s SSM PingStatus is %s; start the worker first" % (INSTANCE, ping))
    if not release_id:
        rel = build_release()
        upload_release(rel)
        release_id = rel["release_id"]
    default_timeout, default_detach = TASKS[task]
    detach = default_detach if detach is None else detach
    run_id = "adp24_%s_%s" % (task, _utc_stamp())
    bash = _remote_bash(release_id, task, run_id, kvs, detach)
    res = ssm_run(bash, timeout_s or (600 if detach else default_timeout), "adp24 %s %s" % (task, run_id))
    summary = {"task": task, "run_id": run_id, "release_id": release_id, "detached": detach,
               "ssm_command_id": res.get("CommandId"), "ssm_status": res.get("Status"),
               "ssm_response_code": res.get("ResponseCode"),
               "ssm_stdout_tail": (res.get("StandardOutputContent") or "")[-3000:],
               "ssm_stderr_tail": (res.get("StandardErrorContent") or "")[-2000:]}
    if not detach:
        summary.update(parse_log(fetch_task_log(run_id)))
    else:
        summary["state"] = "DETACHED" if "DETACHED_RUN_ID=%s" % run_id in summary["ssm_stdout_tail"] else "LAUNCH_FAILED"
    rec = REPO / "reports" / "tasks" / run_id
    rec.mkdir(parents=True, exist_ok=True)
    (rec / "ctl_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def status(run_id: str) -> dict:
    text = fetch_task_log(run_id)
    s = parse_log(text)
    s["run_id"] = run_id
    s["log_tail"] = "\n".join(text.splitlines()[-40:])
    return s


# ----------------------------------------------------------------------------------------- CLI

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("preflight")
    sub.add_parser("gate")
    p = sub.add_parser("release")
    p.add_argument("--no-upload", action="store_true")
    p = sub.add_parser("run")
    p.add_argument("task")
    p.add_argument("params", nargs="*")
    p.add_argument("--smoke", action="store_true", help="results go to experiments/smoke/ (never training data)")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--detach", dest="detach", action="store_true", default=None)
    g.add_argument("--attach", dest="detach", action="store_false")
    p.add_argument("--release", default=None)
    p.add_argument("--timeout", type=int, default=None)
    p = sub.add_parser("status")
    p.add_argument("run_id")
    sub.add_parser("cost")
    p = sub.add_parser("autostop")
    p.add_argument("params", nargs="*")
    p = sub.add_parser("keepalive")
    p.add_argument("params", nargs="*")
    p = sub.add_parser("worker")
    p.add_argument("action", choices=("state", "start", "stop"))
    p.add_argument("--wait", type=int, default=900)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "preflight":
            r = preflight()
        elif a.cmd == "gate":
            check_identity()
            r = step1_gate()
        elif a.cmd == "release":
            r = build_release()
            if not a.no_upload:
                check_identity()
                r["s3"] = upload_release(r)
        elif a.cmd == "run":
            r = run_task(a.task, a.params, a.smoke, a.detach, a.release, a.timeout)
        elif a.cmd == "worker":
            r = worker(a.action, a.wait)
        elif a.cmd == "cost":
            r = cost_report()
        elif a.cmd == "autostop":
            r = autostop(a.params)
        elif a.cmd == "keepalive":
            r = run_task("keepalive", a.params)
        else:
            r = status(a.run_id)
    except CtlError as e:
        print(json.dumps({"error": str(e)}, indent=2))
        return 2
    print(json.dumps(r, indent=2, default=str))
    if a.cmd in ("run", "autostop", "keepalive"):
        st = r.get("ADP24_TASK_STATUS") or r.get("state")
        return 0 if st in ("PASS", "DETACHED") else 1
    if a.cmd == "preflight":
        return 0 if r.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
