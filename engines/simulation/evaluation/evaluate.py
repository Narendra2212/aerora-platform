"""Evaluate an AD-P24 perception model on a dataset split + failure mining.

    python -m evaluation.evaluate --model <model dir> --dataset <manifest dir> [--data-root R] \
        --split test --out <dir> --run-id <id>

Outputs (<out>):
  evaluation_report.json/.md   metrics, per-class IoU, person instance recall, promotion-gate check
  per_sample.jsonl             per-sample errors (sorted worst first)
  failure_cases.json           worst-K samples + attribute lifts (which conditions fail most)
  targeted_env_override.yaml   environment.yaml override that up-weights failing conditions
                               (feed to: adp24ctl run pipeline ENV_OVERRIDE_S3=<key>)
A passing gate check means 'eligible for human review', never 'approved'.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from adp24.classes import CLASS_IDS  # noqa: E402
from adp24.config import git_commit, load_config, utc_iso, write_json  # noqa: E402
from adp24.metrics import MetricAccumulator  # noqa: E402

ATTRS = ("lighting", "wall_condition", "wall_type")


def _components(mask: np.ndarray):
    try:
        from scipy import ndimage
        lab, n = ndimage.label(mask)
        return lab, n
    except ImportError:   # small BFS fallback
        lab = np.zeros(mask.shape, np.int32)
        n = 0
        H, W = mask.shape
        for y0, x0 in zip(*np.nonzero(mask)):
            if lab[y0, x0]:
                continue
            n += 1
            stack = [(y0, x0)]
            lab[y0, x0] = n
            while stack:
                y, x = stack.pop()
                for yy, xx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
                    if 0 <= yy < H and 0 <= xx < W and mask[yy, xx] and not lab[yy, xx]:
                        lab[yy, xx] = n
                        stack.append((yy, xx))
        return lab, n


def person_instance_recall(gt_sem: np.ndarray, pred_sem: np.ndarray, min_pixels=20, cover=0.5):
    pc = CLASS_IDS["person"]
    lab, n = _components(gt_sem == pc)
    found = total = 0
    for i in range(1, n + 1):
        m = lab == i
        if m.sum() < min_pixels:
            continue
        total += 1
        found += int((pred_sem[m] == pc).mean() >= cover)
    return found, total


def mine_failures(per, metas, top_frac=0.1, min_k=5):
    def score(s):
        return (s.get("depth_abs_rel", 0) / 0.15 + (1 - s.get("miou", 0)) / 0.4 + s.get("normals_deg", 0) / 15.0
                + s.get("standoff_err_m", 0) / 0.15 + (1 - s.get("person_recall", 1.0)) * 3.0)
    ranked = sorted(zip(per, metas), key=lambda t: -score(t[0]))
    k = max(min_k, int(len(ranked) * top_frac))
    worst = ranked[:k]
    lifts = {}
    for attr in ATTRS:
        allc = Counter(m["scene_params"].get(attr) for _, m in ranked)
        wc = Counter(m["scene_params"].get(attr) for _, m in worst)
        lifts[attr] = {v: round((wc[v] / max(1, len(worst))) / (allc[v] / len(ranked)), 3) for v in allc}
    persons_all = np.mean([m["scene_params"].get("n_persons", 0) > 0 for _, m in ranked])
    persons_worst = np.mean([m["scene_params"].get("n_persons", 0) > 0 for _, m in worst])
    lifts["has_person"] = {"true": round(float(persons_worst / max(persons_all, 1e-6)), 3) if persons_all else 0.0}
    cases = [{"sample_id": m["sample_id"], "score": round(score(s), 3), "errors": s,
              "scene_params": {k2: m["scene_params"].get(k2) for k2 in ATTRS + ("n_persons", "n_obstacles", "seed")}}
             for s, m in worst]
    return cases, lifts


def targeted_override(env_cfg: dict, lifts: dict) -> dict:
    """Up-weight conditions over-represented among failures (lift > 1), capped at 3x."""
    def reweight(weights: dict, lift: dict) -> dict:
        out = {k: float(v) * float(min(3.0, max(1.0, lift.get(k, 1.0)))) for k, v in weights.items()}
        s = sum(out.values()) or 1.0
        return {k: round(v / s, 4) for k, v in out.items()}
    ov = {"wall": {"conditions": reweight(env_cfg["wall"]["conditions"], lifts.get("wall_condition", {})),
                   "types": reweight(env_cfg["wall"]["types"], lifts.get("wall_type", {}))},
          "lighting": {"presets": reweight(env_cfg["lighting"]["presets"], lifts.get("lighting", {}))}}
    pl = lifts.get("has_person", {}).get("true", 1.0)
    if pl > 1.0:
        ov["clutter"] = {"person_probability": round(min(0.9, env_cfg["clutter"]["person_probability"] * min(3.0, pl)), 3)}
    return ov


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True)
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--data-root", default=None)
    ap.add_argument("--split", default="test")
    ap.add_argument("--out", required=True)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--batch-size", type=int, default=4)
    a = ap.parse_args(argv)
    import tensorflow as tf
    from PIL import Image
    from training.adp24_perception.data import make_dataset, read_split
    from training.adp24_perception.model import CUSTOM_OBJECTS

    mdir = Path(a.model)
    meta = json.loads((mdir / "model_meta.json").read_text())
    cfg = meta["training_config"]
    model = tf.keras.models.load_model(mdir / "model.keras", custom_objects=CUSTOM_OBJECTS)
    size = (cfg["input"]["height"], cfg["input"]["width"])
    paths = read_split(a.dataset, a.split, a.data_root)
    if not paths:
        print("EVAL_STATUS=FAIL_EMPTY_SPLIT split=%s" % a.split)
        return 2
    ds = make_dataset(paths, size, a.batch_size, False)
    acc = MetricAccumulator(cfg["eval"]["depth_cap_m"])
    per, found, total = [], 0, 0
    i = 0
    for x, y in ds:
        p = {k: v.numpy() for k, v in model(x, training=False).items()}
        yn = {k: v.numpy() for k, v in y.items()}
        per += acc.update(yn, p)
        pred = p["semantic"].argmax(-1)
        for b in range(pred.shape[0]):
            f, t = person_instance_recall(yn["semantic"][b], pred[b])
            found += f
            total += t
        i += pred.shape[0]
    metrics = acc.result()
    metrics["person_instance_recall"] = (found / total) if total else None
    metrics["person_instances"] = total
    metas = [json.loads((Path(pp) / "meta.json").read_text()) for pp in paths]
    for s, m in zip(per, metas):
        s["sample_id"] = m["sample_id"]
    gates = cfg.get("promotion_gates", {})
    checks = {}
    for k, thr in gates.items():
        v = metrics.get(k)
        if v is None:
            checks[k] = {"value": None, "threshold": thr, "pass": False, "note": "not measurable on this split"}
            continue
        higher_better = k in ("semantic_miou", "person_recall")
        checks[k] = {"value": v, "threshold": thr, "pass": bool(v >= thr if higher_better else v <= thr)}
    eligible = bool(checks) and all(c["pass"] for c in checks.values())
    cases, lifts = mine_failures(per, metas)
    env_cfg = load_config(REPO / "configs/phase2/environment.yaml")
    ov = targeted_override(env_cfg, lifts)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    report = {"run_id": a.run_id, "created_utc": utc_iso(), "git_commit": git_commit(), "model_id": meta["model_id"],
              "dataset": json.loads((Path(a.dataset) / "dataset_manifest.json").read_text())["dataset_id"],
              "split": a.split, "samples": len(paths), "metrics": metrics, "promotion_gates": checks,
              "eligible_for_candidate_review": eligible, "approved": False,
              "note": "Synthetic-data evaluation only. Eligibility requires recorded human approval to promote."}
    write_json(out / "evaluation_report.json", report)
    with open(out / "per_sample.jsonl", "w") as fh:
        for s in sorted(per, key=lambda s: -s.get("depth_abs_rel", 0)):
            fh.write(json.dumps(s) + "\n")
    write_json(out / "failure_cases.json", {"worst": cases, "attribute_lift": lifts})
    try:
        import yaml
        (out / "targeted_env_override.yaml").write_text(
            "# Generated by evaluation.evaluate (%s) from failure mining of %s.\n" % (a.run_id, meta["model_id"])
            + yaml.safe_dump(ov, sort_keys=True), encoding="utf-8")
    except ImportError:
        write_json(out / "targeted_env_override.json", ov)
    md = ["# Evaluation: %s on %s/%s" % (meta["model_id"], report["dataset"], a.split), "",
          "| Metric | Value |", "|---|---|"]
    md += ["| %s | %s |" % (k, ("%.4f" % v) if isinstance(v, float) else v) for k, v in sorted(metrics.items())
           if not isinstance(v, dict)]
    md += ["", "## Promotion gates", ""] + ["- %s: %s (threshold %s) -> %s" % (k, c["value"], c["threshold"],
                                                                             "PASS" if c["pass"] else "FAIL")
                                             for k, c in checks.items()]
    md += ["", "Eligible for candidate review: **%s** (approval NOT implied)." % eligible]
    (out / "evaluation_report.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("EVAL_STATUS=PASS ELIGIBLE=%s MIOU=%.4f" % (eligible, metrics["semantic_miou"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
