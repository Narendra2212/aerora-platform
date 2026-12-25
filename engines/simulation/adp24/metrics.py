"""Numpy evaluation metrics for AD-P24 perception (shared by training validation and evaluation)."""
from __future__ import annotations

from typing import Dict

import numpy as np

from .classes import CLASS_IDS, CLASS_NAMES, NUM_CLASSES


class MetricAccumulator:
    def __init__(self, depth_cap: float = 30.0):
        self.cm = np.zeros((NUM_CLASSES, NUM_CLASSES), np.int64)
        self.depth_cap = depth_cap
        self.d_absrel = []
        self.d_rmse_sq = []
        self.d_delta = []
        self.ang = []
        self.paint = np.zeros(3, np.int64)   # tp, fp, fn
        self.coat = np.zeros(3, np.int64)
        self.stand_err = []
        self.inc_err = []

    def update(self, y: Dict[str, np.ndarray], p: Dict[str, np.ndarray]) -> Dict[str, float]:
        """y/p batched numpy dicts. Returns per-sample error summaries (for failure mining)."""
        per = []
        B = y["semantic"].shape[0]
        pred_sem = p["semantic"].argmax(-1) if p["semantic"].ndim == 4 else p["semantic"]
        for b in range(B):
            gt, pr = y["semantic"][b].ravel(), pred_sem[b].ravel()
            cm = np.bincount(gt * NUM_CLASSES + pr, minlength=NUM_CLASSES ** 2).reshape(NUM_CLASSES, NUM_CLASSES)
            self.cm += cm
            v = (y["valid"][b] > 0) & (y["depth"][b] <= self.depth_cap)
            s = {}
            if v.any():
                gd, pd = y["depth"][b][v], np.maximum(p["depth"][b][v], 1e-3)
                ar = np.abs(pd - gd) / gd
                self.d_absrel.append(ar)
                self.d_rmse_sq.append((pd - gd) ** 2)
                self.d_delta.append(np.maximum(pd / gd, gd / pd) < 1.25)
                n_g, n_p = y["normals"][b][v], p["normals"][b][v]
                a = np.degrees(np.arccos(np.clip((n_g * n_p).sum(-1) / np.maximum(np.linalg.norm(n_p, axis=-1), 1e-6), -1, 1)))
                self.ang.append(a)
                s.update(depth_abs_rel=float(ar.mean()), normals_deg=float(a.mean()))
            for key, acc in (("paintable", self.paint), ("coated", self.coat)):
                g = y[key][b] > 0.5
                pp = (p[key][b] > 0.0) if p[key].dtype != np.bool_ else p[key][b]
                acc += [int((g & pp).sum()), int((~g & pp).sum()), int((g & ~pp).sum())]
            se = abs(float(p["standoff"][b]) - float(y["standoff"][b]))
            ie = abs(float(p["incidence"][b]) - float(y["incidence"][b]))
            self.stand_err.append(se)
            self.inc_err.append(ie)
            inter = np.diag(cm)
            union = cm.sum(0) + cm.sum(1) - inter
            present = cm.sum(1) > 0
            s.update(miou=float((inter[present] / np.maximum(union[present], 1)).mean()) if present.any() else 0.0,
                     standoff_err_m=se, incidence_err_deg=ie)
            pc = CLASS_IDS["person"]
            if cm[pc].sum() > 0:
                s["person_recall"] = float(cm[pc, pc] / cm[pc].sum())
            per.append(s)
        return per

    def result(self) -> Dict:
        cm = self.cm
        inter = np.diag(cm).astype(float)
        union = cm.sum(0) + cm.sum(1) - inter
        present = cm.sum(1) > 0
        iou = {CLASS_NAMES[i]: float(inter[i] / union[i]) for i in range(NUM_CLASSES) if present[i]}
        miou = float(np.mean([v for k, v in iou.items() if k != "void"])) if iou else 0.0
        pc, oc = CLASS_IDS["person"], CLASS_IDS["obstacle"]
        out = {"semantic_miou": miou, "semantic_iou": iou,
               "pixel_accuracy": float(inter.sum() / max(1, cm.sum())),
               "person_recall": float(cm[pc, pc] / cm[pc].sum()) if cm[pc].sum() else None,
               "obstacle_recall": float(cm[oc, oc] / cm[oc].sum()) if cm[oc].sum() else None}
        if self.d_absrel:
            ar = np.concatenate(self.d_absrel)
            out.update(depth_abs_rel=float(ar.mean()), depth_rmse_m=float(np.sqrt(np.concatenate(self.d_rmse_sq).mean())),
                       depth_delta1=float(np.concatenate(self.d_delta).mean()))
            a = np.concatenate(self.ang)
            out.update(normals_mean_angle_deg=float(a.mean()), normals_within_11_25=float((a < 11.25).mean()))
        for key, acc in (("paintable", self.paint), ("coated", self.coat)):
            tp, fp, fn = acc
            out[key + "_iou"] = float(tp / max(1, tp + fp + fn))
        out["standoff_mae_m"] = float(np.mean(self.stand_err)) if self.stand_err else None
        out["incidence_mae_deg"] = float(np.mean(self.inc_err)) if self.inc_err else None
        return out
