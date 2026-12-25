#!/usr/bin/env python3
"""
TEST DOUBLE for the AWS CLI (get-command-invocation fields mirror the real API: no RequestedDateTime) (adp24 platform tests; extends tools/phase2/tests/mock/fake_aws.py
with s3 sync and s3api list-objects-v2). Never on PATH outside tests.

Supports exactly what tools/phase2 uses:
  sts get-caller-identity
  ssm describe-instance-information | send-command --cli-input-json file://... | get-command-invocation
  s3 ls URI [--recursive] | s3 cp SRC DST [--recursive] [--exclude P] [--include P]
  s3api head-object --bucket B --key K | s3api get-bucket-versioning --bucket B

send-command executes the payload's shell commands synchronously with bash in the
current environment (the mock worker) and stores the result for get-command-invocation.
StandardOutputContent is truncated at 24000 characters like real SSM.

Env: MOCK_S3_ROOT (dir), MOCK_SSM_STATE (dir), MOCK_ACCOUNT (default 273709947018),
     MOCK_PING (default Online)
"""
import datetime
import fnmatch
import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

S3 = Path(os.environ["MOCK_S3_ROOT"])
STATE = Path(os.environ.get("MOCK_SSM_STATE", "/tmp/mock_ssm_state"))
STATE.mkdir(parents=True, exist_ok=True)


def strip_globals(argv):
    out, i = [], 0
    while i < len(argv):
        if argv[i] in ("--profile", "--region"):
            i += 2
            continue
        out.append(argv[i])
        i += 1
    return out


def opt(args, name, default=None):
    return args[args.index(name) + 1] if name in args else default


def s3path(uri):
    assert uri.startswith("s3://"), uri
    return S3 / uri[5:]


def keep(rel, filters):
    ok = True
    for kind, pat in filters:
        if fnmatch.fnmatch(rel, pat):
            ok = kind == "--include"
    return ok


def s3_ls(args):
    base = s3path(args[2])
    root = base if base.is_dir() else base.parent
    files = []
    if root.exists():
        files = [p for p in root.rglob("*") if p.is_file() and str(p).startswith(str(base))]
    if "--recursive" not in args:
        files = [p for p in files if p.parent == root]
    for p in sorted(files):
        print("2026-10-07 00:00:00 %10d %s" % (p.stat().st_size, str(p.relative_to(S3)).split("/", 1)[1]))
    return 0 if files else 1


def s3_cp(args):
    # positional args are src, dst (filter patterns follow their flags)
    flags_with_val = {"--exclude", "--include"}
    clean, i = [], 2
    while i < len(args):
        if args[i] in flags_with_val or args[i] == "--expected-size":
            i += 2
            continue
        if args[i].startswith("--"):
            i += 1
            continue
        clean.append(args[i])
        i += 1
    src, dst = clean[0], clean[1]
    if src == "-":                                   # stream stdin -> object
        t = s3path(dst)
        t.parent.mkdir(parents=True, exist_ok=True)
        t.write_bytes(sys.stdin.buffer.read())
        return 0
    if dst == "-":                                   # stream object -> stdout
        sp = s3path(src)
        if not sp.is_file():
            print("fatal error: 404", file=sys.stderr)
            return 1
        sys.stdout.buffer.write(sp.read_bytes())
        return 0
    filters = [(args[j], args[j + 1]) for j in range(len(args)) if args[j] in flags_with_val]
    s = s3path(src) if src.startswith("s3://") else Path(src)
    d = s3path(dst) if dst.startswith("s3://") else Path(dst)
    if "--recursive" in args:
        if not s.is_dir():
            return 1
        for p in s.rglob("*"):
            if p.is_file():
                rel = str(p.relative_to(s)).replace(os.sep, "/")
                if keep(rel, filters):
                    t = d / rel
                    t.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(p, t)
        return 0
    if not s.is_file():
        print("fatal error: An error occurred (404) when calling the HeadObject operation: Not Found", file=sys.stderr)
        return 1
    t = d / s.name if (dst.endswith("/") or d.is_dir()) else d
    t.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(s, t)
    return 0


def main():
    a = strip_globals(sys.argv[1:])
    if a[:2] == ["sts", "get-caller-identity"]:
        acct = os.environ.get("MOCK_ACCOUNT", "273709947018")
        print(json.dumps({"UserId": "AIDAMOCK", "Account": acct,
                          "Arn": "arn:aws:iam::%s:user/aerora-adp24-mock" % acct}))
        return 0
    if a[:2] == ["ssm", "describe-instance-information"]:
        f = STATE / "ec2_state"
        if f.exists() and f.read_text() != "running":
            print(json.dumps({"InstanceInformationList": []}))      # stopped -> NotRegistered
            return 0
        print(json.dumps({"InstanceInformationList": [{
            "InstanceId": "i-049bfc8c905599866", "PingStatus": os.environ.get("MOCK_PING", "Online"),
            "PlatformName": "Ubuntu", "PlatformVersion": "22.04", "AgentVersion": "mock"}]}))
        return 0
    if a[0] == "ec2":                                # instance power state, persisted in MOCK_SSM_STATE
        f = STATE / "ec2_state"
        cur = f.read_text() if f.exists() else os.environ.get("MOCK_EC2_STATE", "running")
        lt = STATE / "ec2_launch"
        if a[1] == "describe-instances":
            launch = lt.read_text() if lt.exists() else (
                datetime.datetime.utcnow() - datetime.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S+00:00")
            print(json.dumps({"Reservations": [{"Instances": [{
                "InstanceId": opt(a, "--instance-ids"), "InstanceType": "g7.2xlarge", "State": {"Name": cur},
                "LaunchTime": launch, "BlockDeviceMappings": [{"DeviceName": "/dev/sda1", "Ebs": {"VolumeId": "vol-mock"}}]}]}]}))
            return 0
        if a[1] == "describe-instance-attribute":
            beh = os.environ.get("MOCK_SHUTDOWN_BEHAVIOR", "stop")
            if beh == "denied":
                print("An error occurred (UnauthorizedOperation)", file=sys.stderr)
                return 254
            print(json.dumps({"InstanceId": opt(a, "--instance-id"), "InstanceInitiatedShutdownBehavior": {"Value": beh}}))
            return 0
        if a[1] == "describe-volumes":
            print(json.dumps({"Volumes": [{"VolumeId": "vol-mock", "Size": 146, "VolumeType": "gp3"}]}))
            return 0
        if a[1] in ("start-instances", "stop-instances"):
            new = "running" if a[1] == "start-instances" else "stopped"
            f.write_text(new)
            if new == "running":
                lt.write_text(datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S+00:00"))
            key = "StartingInstances" if new == "running" else "StoppingInstances"
            print(json.dumps({key: [{"InstanceId": opt(a, "--instance-ids"), "CurrentState": {"Name": new},
                                     "PreviousState": {"Name": cur}}]}))
            return 0
    if a[:2] == ["ce", "get-cost-and-usage"]:
        if os.environ.get("MOCK_CE", "denied") == "denied":
            print("An error occurred (AccessDeniedException)", file=sys.stderr)
            return 254
        print(json.dumps({"ResultsByTime": [{"Groups": [
            {"Keys": ["Amazon Elastic Compute Cloud - Compute"], "Metrics": {"UnblendedCost": {"Amount": "12.5"}}},
            {"Keys": ["Amazon Simple Storage Service"], "Metrics": {"UnblendedCost": {"Amount": "0.7"}}}]}]}))
        return 0
    if a[:2] == ["ssm", "send-command"]:
        path = opt(a, "--cli-input-json")[len("file://"):]
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        cid = str(uuid.uuid4())
        req = datetime.datetime.utcnow().isoformat()
        script = "\n".join(payload["Parameters"]["commands"])
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                           timeout=int(payload["Parameters"]["executionTimeout"][0]))
        (STATE / (cid + ".json")).write_text(json.dumps({
            "CommandId": cid, "Status": "Success" if r.returncode == 0 else "Failed",
            "ResponseCode": r.returncode, "StandardOutputContent": r.stdout[:24000],
            "StandardErrorContent": r.stderr[:8000], "ExecutionStartDateTime": req,
            "ExecutionEndDateTime": datetime.datetime.utcnow().isoformat(),
            "Comment": payload.get("Comment")}))
        print(cid)
        return 0
    if a[:2] == ["ssm", "get-command-invocation"]:
        p = STATE / (opt(a, "--command-id") + ".json")
        if not p.exists():
            print("An error occurred (InvocationDoesNotExist)", file=sys.stderr)
            return 254
        print(p.read_text())
        return 0
    if a[:2] == ["s3", "ls"]:
        return s3_ls(a)
    if a[:2] == ["s3", "cp"]:
        return s3_cp(a)
    if a[:2] == ["s3", "sync"]:
        return s3_cp(["s3", "cp"] + a[2:] + ["--recursive"])
    if a[:2] == ["s3api", "list-objects-v2"]:
        root = S3 / opt(a, "--bucket")
        pre = opt(a, "--prefix", "")
        items = [{"Key": str(p.relative_to(root)), "Size": p.stat().st_size} for p in sorted(root.rglob("*"))
                 if p.is_file() and str(p.relative_to(root)).startswith(pre)]
        print(json.dumps({"Contents": items[:int(opt(a, "--max-keys", "1000"))]}))
        return 0
    if a[:2] == ["s3api", "head-object"]:
        p = S3 / opt(a, "--bucket") / opt(a, "--key")
        if not p.is_file():
            print("An error occurred (404) when calling the HeadObject operation: Not Found", file=sys.stderr)
            return 254
        print(json.dumps({"ContentLength": p.stat().st_size, "ETag": '"mock"',
                          "LastModified": "2026-09-30T09:57:14+00:00"}))
        return 0
    if a[:2] == ["s3api", "get-bucket-versioning"]:
        return 0  # never-enabled bucket returns empty output
    print("fake aws: unsupported %s" % a, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
