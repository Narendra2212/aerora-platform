"""AD-P24 model registry (JSON, version-controlled at registry/models.json).

    python registry/model_registry.py register --model-meta <model_meta.json> [--evaluation <evaluation_report.json>]
           [--export <export_report.json>] [--s3-prefix models/development/<run>/]
    python registry/model_registry.py promote  --model-id <id> --to evaluated|candidate \
           --approved-by "<full name>" --note "<why>"
    python registry/model_registry.py list

Lifecycle (CLAUDE.md): development -> evaluation -> candidate -> edge benchmark -> simulation -> HIL ->
controlled field test -> approved release. This tool can move a model at most to 'candidate', and only if:
  * its evaluation report says eligible_for_candidate_review (all promotion gates pass), AND
  * an export report exists (edge path proven to convert), AND
  * a named human approver and a note are recorded.
Stages beyond 'candidate' (edge benchmark, HIL, field test, release) require physical evidence and are
deliberately not automatable here. No stage implies flight approval.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from adp24.config import utc_iso, write_json  # noqa: E402

REGISTRY = REPO / "registry" / "models.json"
ORDER = ["development", "evaluated", "candidate"]
FORBIDDEN = {"edge_benchmark", "simulation", "hil", "field_test", "release", "production", "flight"}


def load(path=REGISTRY) -> dict:
    return json.loads(Path(path).read_text()) if Path(path).is_file() else {"schema": "1.0", "models": {}}


def register(meta_path, eval_path=None, export_path=None, s3_prefix=None, path=REGISTRY) -> dict:
    reg = load(path)
    m = json.loads(Path(meta_path).read_text())
    mid = m["model_id"]
    if mid in reg["models"]:
        entry = reg["models"][mid]
    else:
        entry = {"model_id": mid, "stage": "development", "created_utc": m["created_utc"], "history": []}
    entry.update(model_version=m.get("model_version"), git_commit=m.get("git_commit"), dataset_id=m.get("dataset_id"),
                 framework=m.get("framework"), seed=m.get("seed"), parameters=m.get("parameters"),
                 s3_prefix=s3_prefix or entry.get("s3_prefix"), flight_use_approved=False)
    if eval_path:
        ev = json.loads(Path(eval_path).read_text())
        entry["evaluation"] = {"run_id": ev["run_id"], "split": ev["split"], "dataset": ev["dataset"],
                               "metrics": {k: v for k, v in ev["metrics"].items() if not isinstance(v, dict)},
                               "eligible_for_candidate_review": ev["eligible_for_candidate_review"]}
    if export_path:
        ex = json.loads(Path(export_path).read_text())
        entry["export"] = {k: {kk: vv for kk, vv in v.items() if kk != "parity"} for k, v in ex["variants"].items()}
    entry["history"].append({"utc": utc_iso(), "action": "register"})
    reg["models"][mid] = entry
    write_json(path, reg)
    return entry


def promote(model_id, to, approved_by, note, path=REGISTRY) -> dict:
    if to in FORBIDDEN or to not in ORDER:
        raise SystemExit("REFUSED: stage %r cannot be set by software (requires physical evidence process)" % to)
    if not approved_by or len(approved_by.strip()) < 3 or not note:
        raise SystemExit("REFUSED: --approved-by <name> and --note are required")
    reg = load(path)
    e = reg["models"].get(model_id)
    if not e:
        raise SystemExit("REFUSED: unknown model %s" % model_id)
    if ORDER.index(to) <= ORDER.index(e["stage"]):
        raise SystemExit("REFUSED: %s is already at %s" % (model_id, e["stage"]))
    if to in ("evaluated", "candidate") and "evaluation" not in e:
        raise SystemExit("REFUSED: no evaluation registered")
    if to == "candidate":
        if not e["evaluation"].get("eligible_for_candidate_review"):
            raise SystemExit("REFUSED: evaluation gates not passed")
        if not any(v.get("status") == "OK" for v in e.get("export", {}).values()):
            raise SystemExit("REFUSED: no successful edge export registered")
    e["stage"] = to
    e["history"].append({"utc": utc_iso(), "action": "promote", "to": to, "approved_by": approved_by.strip(),
                         "note": note})
    e["flight_use_approved"] = False
    write_json(path, reg)
    return e


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("register")
    r.add_argument("--model-meta", required=True)
    r.add_argument("--evaluation")
    r.add_argument("--export")
    r.add_argument("--s3-prefix")
    p = sub.add_parser("promote")
    p.add_argument("--model-id", required=True)
    p.add_argument("--to", required=True)
    p.add_argument("--approved-by", required=True)
    p.add_argument("--note", required=True)
    sub.add_parser("list")
    for sp in (r, p):
        sp.add_argument("--registry", default=str(REGISTRY))
    a = ap.parse_args(argv)
    path = getattr(a, "registry", REGISTRY)
    if a.cmd == "register":
        print(json.dumps(register(a.model_meta, a.evaluation, a.export, a.s3_prefix, path), indent=2))
    elif a.cmd == "promote":
        print(json.dumps(promote(a.model_id, a.to, a.approved_by, a.note, path), indent=2))
    else:
        for mid, e in load().get("models", {}).items():
            print("%-60s %-12s %s" % (mid, e["stage"], e.get("dataset_id")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
