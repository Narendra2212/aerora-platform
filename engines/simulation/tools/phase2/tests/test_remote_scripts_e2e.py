"""
End-to-end test of remote_capture.sh and remote_fix.sh on a MOCK worker:
  * fake `aws` CLI backed by a local directory (s3 cp / s3 ls, filter order semantics)
  * fake Isaac `python.sh` that accepts --no-ros-env and runs a pxr-enabled Python
  * test-double Step 1 script with the field CreateAttribute defect and Kit-like exit 0
This proves the orchestration logic, guards and evidence handling. It does NOT
prove anything about Isaac Sim itself; only the real worker run can do that.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

# These scripts run on the Linux GPU worker. On Windows, `bash` resolves to WSL, which cannot take
# Windows paths, so the mock-worker tests are meaningless there (they pass on Linux CI / the worker).
pytestmark = pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None,
                                reason="worker shell scripts: run on Linux (bash + POSIX paths)")

pytest.importorskip("pxr")
if shutil.which("bash") is None:  # pragma: no cover
    pytest.skip("bash required", allow_module_level=True)

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent
FIXTURE = HERE / "fixtures" / "fake_phase2_step1_sensorized.py"
BUCKET = "aerora-adp24-273709947018-us-east-1"

FAKE_AWS = textwrap.dedent('''\
    #!%(py)s
    import fnmatch, os, shutil, sys, time
    from pathlib import Path
    ROOT = Path(os.environ["MOCK_S3_ROOT"])
    a = [x for x in sys.argv[1:]]
    # drop global flags
    i = 0; args = []
    while i < len(a):
        if a[i] in ("--profile", "--region", "--output"):
            i += 2; continue
        args.append(a[i]); i += 1
    def loc(u):
        assert u.startswith("s3://"), u
        return ROOT / u[5:]
    def keep(rel, filters):
        ok = True
        for kind, pat in filters:
            if fnmatch.fnmatch(rel, pat):
                ok = (kind == "--include")
        return ok
    if args[:2] == ["s3", "ls"]:
        base = loc(args[2]); rec = "--recursive" in args
        root = base if base.is_dir() else base.parent
        files = [p for p in root.rglob("*") if p.is_file() and str(p).startswith(str(base))] if root.exists() else []
        for p in sorted(files):
            print("2026-10-07 00:00:00 %%10d %%s" %% (p.stat().st_size, str(p.relative_to(ROOT)).split("/", 1)[1]))
        sys.exit(0 if files else 1)
    if args[:2] == ["s3", "cp"]:
        src, dst = args[2], args[3]; rec = "--recursive" in args
        filters = [(args[j], args[j + 1]) for j in range(len(args)) if args[j] in ("--exclude", "--include")]
        s = loc(src) if src.startswith("s3://") else Path(src)
        d = loc(dst) if dst.startswith("s3://") else Path(dst)
        if rec:
            if not s.is_dir():
                sys.exit(1)
            for p in s.rglob("*"):
                if p.is_file():
                    rel = str(p.relative_to(s))
                    if keep(rel, filters):
                        t = d / rel; t.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(p, t)
        else:
            if not s.is_file():
                print("fatal error: not found: %%s" %% src, file=sys.stderr); sys.exit(1)
            t = d / s.name if (dst.endswith("/") or d.is_dir()) else d
            t.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(s, t)
        sys.exit(0)
    print("fake aws: unsupported %%s" %% args, file=sys.stderr); sys.exit(2)
    ''') % {"py": sys.executable}

FAKE_PYTHON_SH = textwrap.dedent('''\
    #!/usr/bin/env bash
    # fake Isaac launcher; real one is /opt/dlami/nvme/adp24/isaac-sim/python.sh
    if [ "${1:-}" = "--no-ros-env" ]; then shift; fi
    exec %(py)s "$@"
    ''') % {"py": sys.executable}


@pytest.fixture()
def worker(tmp_path):
    w = {
        "bin": tmp_path / "bin", "s3": tmp_path / "s3", "isaac": tmp_path / "isaac",
        "root": tmp_path / "root", "cache": tmp_path / "cache", "ev": tmp_path / "evidence",
    }
    for p in w.values():
        p.mkdir(parents=True)
    (w["bin"] / "aws").write_text(FAKE_AWS); (w["bin"] / "aws").chmod(0o755)
    (w["isaac"] / "python.sh").write_text(FAKE_PYTHON_SH); (w["isaac"] / "python.sh").chmod(0o755)
    (w["isaac"] / "VERSION").write_text("6.1.0-mock\n")
    scripts = w["root"] / "simulation" / "isaac" / "scripts"
    scripts.mkdir(parents=True)
    shutil.copy(FIXTURE, scripts / "phase2_step1_sensorized.py")
    (scripts / "phase2_step1_sensorized.py.before_camera_fix").write_text("# historical backup\n")
    (w["root"] / "configs").mkdir()
    (w["root"] / "configs" / "project.yaml").write_text("project:\n  aircraft: AD-P24\n")
    rundir = w["cache"] / "runs" / "adp24_phase2_step1_sensorized"
    rundir.mkdir(parents=True)
    (rundir / "failure.json").write_text('{"error": "previous failure evidence"}')
    tools_prefix = w["s3"] / BUCKET / "automation" / "phase2_step1" / "tools" / "t1"
    tools_prefix.mkdir(parents=True)
    for f in ("patch_createattribute.py", "validate_phase2_step1.py"):
        shutil.copy(TOOLS / f, tools_prefix / f)
    w["tools_s3"] = "s3://%s/automation/phase2_step1/tools/t1/" % BUCKET
    w["step1"] = scripts / "phase2_step1_sensorized.py"
    w["rundir"] = rundir
    w["env"] = dict(os.environ, PATH="%s:%s" % (w["bin"], os.environ["PATH"]), MOCK_S3_ROOT=str(w["s3"]),
                    ADP24_ISAAC=str(w["isaac"]), ADP24_ROOT=str(w["root"]), ADP24_CACHE=str(w["cache"]),
                    ADP24_EVIDENCE_ROOT=str(w["ev"]))
    return w


def sh(script, args, env):
    r = subprocess.run(["bash", str(TOOLS / script), *args], capture_output=True, text=True, env=env, timeout=300)
    return r.returncode, r.stdout + r.stderr


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def s3(w, key):
    return w["s3"] / BUCKET / key


def test_capture_reproduces_without_modifying_source(worker):
    w = worker
    before = sha(w["step1"])
    rc, out = sh("remote_capture.sh", ["cap1", BUCKET, w["tools_s3"]], w["env"])
    assert "ADP24_CAPTURE_STATUS=COMPLETE" in out, out[-3000:]
    assert "REPRO_SIGNATURE=CREATEATTRIBUTE_STR_TYPE" in out
    assert "NOROS_FLAG_SUPPORTED=true" in out
    assert "PATCH_STATUS=CHECK_WOULD_PATCH" in out
    assert "RUNDIR_RESTORED=true" in out
    assert sha(w["step1"]) == before                                  # source untouched
    assert (w["rundir"] / "failure.json").is_file()                   # original evidence restored
    status = json.loads(s3(w, "automation/phase2_step1/capture/cap1/capture_status.json").read_text())
    assert status["step1_sha256"] == before and status["repro_rc"] == 0
    actions = [s["action"] for s in status["scan_sites"]]
    assert "wrapped" not in actions and actions.count("would_wrap") == 1  # check mode: nothing applied
    assert s3(w, "automation/phase2_step1/capture/cap1/pre_capture_rundir.tgz").is_file()
    assert s3(w, "automation/phase2_step1/capture/cap1/scripts/phase2_step1_sensorized.py.before_camera_fix").is_file()
    # second capture with same id is refused (prefix populated)
    rc, out = sh("remote_capture.sh", ["cap1", BUCKET, w["tools_s3"]], w["env"])
    assert "ADP24_CAPTURE_STATUS=ABORTED" in out


def test_fix_patches_validates_and_publishes_only_on_pass(worker):
    w = worker
    expect = sha(w["step1"])
    rid = "adp24_phase2_step1_20261007_120000"
    rc, out = sh("remote_fix.sh", [rid, BUCKET, w["tools_s3"], expect, "ca40dde", "0"], w["env"])
    assert "ADP24_FIX_STATUS=PASS" in out, out[-4000:]
    assert "VALIDATION_STATUS=PASS" in out
    base = "simulation/phase2/step1/%s/" % rid
    assert s3(w, base + "_VALIDATED.json").is_file()
    m = json.loads(s3(w, base + "manifest.json").read_text())
    assert m["run_id"] == rid and m["code"]["git_commit"] == "ca40dde"
    assert m["code"]["script_sha256"] == sha(w["step1"]) != expect
    assert s3(w, base + "artifact/phase2_step1_sensorized.usda").is_file()
    assert s3(w, base + "source/patch.diff").read_text().count("+    attr = prim.CreateAttribute") == 1
    assert not s3(w, "reports/phase2_step1/%s" % rid).exists()
    # previous run dir preserved, backup written
    assert (w["cache"] / "runs" / ("adp24_phase2_step1_sensorized.prev_" + rid) / "failure.json").is_file()
    assert (w["step1"].parent / ("phase2_step1_sensorized.py.before_createattr_fix_" + rid)).is_file()
    # immutability: same run id refused
    rc, out = sh("remote_fix.sh", [rid, BUCKET, w["tools_s3"], "SKIP", "x", "0"], w["env"])
    assert "S3 prefix already populated" in out and "ADP24_FIX_STATUS=ABORTED" in out


def test_fix_refuses_when_script_changed_since_capture(worker):
    w = worker
    rc, out = sh("remote_fix.sh", ["adp24_phase2_step1_20261007_120001", BUCKET, w["tools_s3"],
                                   "0" * 64, "x", "0"], w["env"])
    assert rc == 4 and "ADP24_FIX_STATUS=ABORTED_SHA_MISMATCH" in out
    assert not (w["step1"].parent / "phase2_step1_sensorized.py.before_createattr_fix_adp24_phase2_step1_20261007_120001").exists()


def test_validation_failure_goes_to_reports_not_simulation(worker):
    w = worker
    src = w["step1"].read_text()
    w["step1"].write_text(src.replace('np.save(frames / ("lidar_%04d.npy" % f), pts.astype(np.float32))', "pass"))
    rid = "adp24_phase2_step1_20261007_120002"
    rc, out = sh("remote_fix.sh", [rid, BUCKET, w["tools_s3"], "SKIP", "x", "0"], w["env"])
    assert "ADP24_FIX_STATUS=FAIL_VALIDATION" in out, out[-3000:]
    assert "V12" in out
    assert not s3(w, "simulation/phase2/step1/%s" % rid).exists()
    rep = json.loads(s3(w, "reports/phase2_step1/%s/validation/validation_report.json" % rid).read_text())
    assert rep["status"] == "FAIL" and "V12" in rep["blocking_failures"]
    log = s3(w, "automation/phase2_step1/runs/%s/remote_fix.log" % rid).read_text()
    assert "ADP24_FIX_STATUS=FAIL_VALIDATION" in log  # S3 log is authoritative (SSM stdout truncates)


def test_fix_fails_closed_when_s3_prefix_not_listable(worker):
    """An S3 list error (AccessDenied, network) must abort, not be read as 'prefix empty'."""
    w = worker
    deny = w["bin"].parent / "deny_bin"
    deny.mkdir()
    (deny / "aws").write_text(
        "#!/usr/bin/env bash\n"
        'for a in "$@"; do if [ "$a" = "ls" ]; then\n'
        '  echo "An error occurred (AccessDenied) when calling the ListObjectsV2 operation: Access Denied" >&2\n'
        "  exit 255\nfi; done\n"
        'exec "%s" "$@"\n' % (w["bin"] / "aws"))
    (deny / "aws").chmod(0o755)
    env = dict(w["env"], PATH="%s:%s" % (deny, w["env"]["PATH"]))
    rid = "adp24_phase2_step1_20261007_120003"
    before = sha(w["step1"])
    rc, out = sh("remote_fix.sh", [rid, BUCKET, w["tools_s3"], "SKIP", "x", "0"], env)
    assert rc == 3 and "ADP24_FIX_STATUS=ABORTED" in out, out[-2000:]
    assert "not listable" in out
    assert sha(w["step1"]) == before                     # nothing patched
    assert not s3(w, "simulation/phase2/step1/%s" % rid).exists()


def test_fix_does_not_publish_when_validator_exits_zero_on_fail(worker):
    """F21 regression: validator says FAIL but exits 0 (Kit close) -> must NOT publish to simulation/."""
    w = worker
    stub = s3(w, "automation/phase2_step1/tools/t1/validate_phase2_step1.py")
    stub.write_text(
        "import json, sys, pathlib\n"
        "a = sys.argv\n"
        "out = pathlib.Path(a[a.index('--out-dir') + 1]); out.mkdir(parents=True, exist_ok=True)\n"
        "(out / 'validation_report.json').write_text(json.dumps({'status': 'FAIL'}))\n"
        "(out / 'run_manifest.json').write_text('{}')\n"
        "print('VALIDATION_STATUS=FAIL')\n"
        "sys.exit(0)\n")
    rid = "adp24_phase2_step1_20261013_000001"
    rc, out = sh("remote_fix.sh", [rid, BUCKET, w["tools_s3"], "SKIP", "x", "0"], w["env"])
    assert "VALIDATION_RC=0" in out and "VALIDATION_EXIT_CODE_DISAGREES=1" in out, out[-3000:]
    assert "ADP24_FIX_STATUS=FAIL_VALIDATION" in out
    assert not s3(w, "simulation/phase2/step1/%s" % rid).exists()
