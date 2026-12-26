"""Reads measurement tables: a CSV with a header row, with column names that differ between test stands."""
from __future__ import annotations

import csv
import math
from pathlib import Path

from .store import RuleError

LIMIT = 100 * 2**20


def read(path: Path, columns: dict) -> dict[str, list[float | None]]:
    """`columns` maps our name to {their name: factor}. Returns only the columns that are in the file."""
    if path.suffix.lower() != ".csv" or not path.is_file() or path.stat().st_size > LIMIT:
        raise RuleError("Give a .csv file of at most 100 MB inside the workspace")
    with path.open(encoding="utf-8-sig", newline="", errors="replace") as f:
        reader = csv.reader(f)
        head = [h.strip().lower() for h in next(reader, [])]
        found = {ours: next(((head.index(n), k) for n, k in theirs.items() if n in head), None) for ours, theirs in columns.items()}
        found = {k: v for k, v in found.items() if v}
        out = {k: [] for k in found}
        for row in reader:
            for name, (i, factor) in found.items():
                try:
                    value = float(row[i]) * factor
                except (ValueError, IndexError):
                    value = None
                out[name].append(value if value is not None and math.isfinite(value) else None)
    if not out or not any(out.values()):
        raise RuleError("The file has none of these columns: " + ", ".join(sorted({n for c in columns.values() for n in c})))
    return out
