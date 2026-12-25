"""Semantic label set for AD-P24 synthetic data (label schema v1).

IDs are stable: never renumber. Add new classes only at the end and bump LABEL_SCHEMA_VERSION.
0 is reserved for "no hit" (sky / beyond max range).
"""
from __future__ import annotations

LABEL_SCHEMA_VERSION = "1.0"

CLASSES = [
    # id, name, paintable_default, safety_critical
    (0, "void", False, False),
    (1, "ground", False, False),
    (2, "wall_concrete", True, False),
    (3, "wall_painted", True, False),
    (4, "wall_metal", True, False),
    (5, "pipe", False, False),
    (6, "window", False, False),
    (7, "door", False, False),
    (8, "beam", True, False),
    (9, "obstacle", False, True),
    (10, "person", False, True),
    (11, "structure", False, False),
]

CLASS_NAMES = {i: n for i, n, _, _ in CLASSES}
CLASS_IDS = {n: i for i, n, _, _ in CLASSES}
NUM_CLASSES = len(CLASSES)
SAFETY_CRITICAL = {i for i, _, _, s in CLASSES if s}
PAINTABLE_DEFAULT = {i for i, _, p, _ in CLASSES if p}
WALL_CLASSES = {CLASS_IDS["wall_concrete"], CLASS_IDS["wall_painted"], CLASS_IDS["wall_metal"]}

# Surface condition catalogue (Step 2 requirement). Stored per instance in metadata.
SURFACE_CONDITIONS = [
    "clean", "dirty", "worn", "painted", "partially_painted", "reflective", "rough", "damaged",
]

# Fixed palette for colourised previews only (never used as labels).
PALETTE = [
    (0, 0, 0), (110, 90, 60), (160, 160, 160), (70, 130, 200), (120, 140, 150), (200, 120, 40),
    (90, 200, 230), (150, 80, 160), (230, 200, 60), (230, 40, 40), (255, 0, 200), (80, 80, 80),
]
