import json
import subprocess
import tempfile
import time
from pathlib import Path

from .config import CFG


def _aws(args):
    cmd = [
        "aws",
        "--profile", CFG.profile,
        "--region", CFG.region,
        *args
    ]

    p = subprocess.run(
        cmd,
        text=True,
        capture_output=True
    )

    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout).strip())

    return p.stdout.strip()


def identity():
    return json.loads(
        _aws([
            "sts",
            "get-caller-identity",
            "--output",
            "json"
        ])
    )


def s3_check():
    _aws([
        "s3api",
        "head-bucket",
        "--bucket",
        CFG.bucket
    ])
    return True


def ssm_send(commands, timeout=300):
    payload = {
        "InstanceIds": [
            CFG.instance_id
        ],
        "DocumentName": "AWS-RunShellScript",
        "Parameters": {
            "commands": commands
        },
        "TimeoutSeconds": timeout
    }

    fd, path = tempfile.mkstemp(
        prefix="adp24_ssm_",
        suffix=".json"
    )

    try:
        Path(path).write_text(
            json.dumps(payload),
            encoding="utf-8"
        )

        p = subprocess.run(
            [
                "aws",
                "--profile",
                CFG.profile,
                "--region",
                CFG.region,
                "ssm",
                "send-command",
                "--cli-input-json",
                f"file://{path}",
                "--query",
                "Command.CommandId",
                "--output",
                "text"
            ],
            text=True,
            capture_output=True
        )

        if p.returncode:
            raise RuntimeError(
                (p.stderr or p.stdout).strip()
            )

        return p.stdout.strip()

    finally:
        try:
            Path(path).unlink()
        except OSError:
            pass


def ssm_wait(command_id, timeout=900, poll=3):
    end = time.time() + timeout
    last = None

    while time.time() < end:
        out = json.loads(
            _aws([
                "ssm",
                "get-command-invocation",
                "--command-id",
                command_id,
                "--instance-id",
                CFG.instance_id,
                "--output",
                "json"
            ])
        )

        last = out

        if out.get("Status") in {
            "Success",
            "Failed",
            "Cancelled",
            "TimedOut",
            "Undeliverable",
            "Terminated"
        }:
            return out

        time.sleep(poll)

    raise TimeoutError(
        f"SSM command {command_id} did not finish: {last}"
    )


def run_remote(commands, timeout=900):
    command_id = ssm_send(
        commands,
        timeout=min(timeout, 3600)
    )

    return ssm_wait(
        command_id,
        timeout=timeout
    )
