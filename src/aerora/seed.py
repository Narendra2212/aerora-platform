"""Loads the starting records (config/seed.json) into an empty database."""
import json

from .dgca import GROUPS
from .store import Store


def seed_if_empty(store: Store):
    if store.rows("SELECT ref FROM items LIMIT 1"):
        return
    with store.tx():
        for group, name in GROUPS.items():
            store.create("system:seed", "document", name, data={"group": group, "area": "certification"})
        for rec in json.loads((store.workspace / "config" / "seed.json").read_text(encoding="utf-8")):
            store.create("system:seed", rec["kind"], rec["title"], rec.get("body", ""), rec.get("data"))
