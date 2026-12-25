"""Keeps issues in step with automatic checks. It opens, updates and marks issues as fixed; only a person closes one."""
from pathlib import Path

from .store import Store


def sync(store: Store, actor: str, scope: str, area: str, found: dict[str, tuple[str, str, str]], evidence: str | None = None, source="") -> dict:
    """`found` maps a stable key to (title, severity, latest result). Anything no longer found is marked fixed."""
    out = {"new": [], "back": [], "fixed": [], "still_open": []}
    with store.tx():
        known = {i["data"]["auto_key"]: i for i in store.items("issue")
                 if i["data"].get("auto_key", "").startswith(scope + "|") and i["status"] != "closed"}
        for key, (title, severity, result) in found.items():
            item = known.pop(f"{scope}|{key}", None)
            if item is None:
                ref = store.create(actor, "issue", title, data={"area": area, "severity": severity, "source": source,
                                   "latest_result": result, "auto_key": f"{scope}|{key}"}, links=[evidence] if evidence else [])["ref"]
                out["new"].append(ref)
                continue
            ref = item["ref"]
            if item["data"].get("latest_result") != result:
                store.update(actor, ref, data={"latest_result": result})
            if item["status"] == "fixed":
                store.set_status(actor, ref, "open", "Found again by the automatic check")
                out["back"].append(ref)
            else:
                out["still_open"].append(ref)
            if evidence and ref in out["back"]:
                store.link(actor, ref, evidence)
        for item in known.values():
            if item["status"] != "fixed":
                store.update(actor, item["ref"], data={"latest_result": "Not found in the latest check"})
                store.set_status(actor, item["ref"], "fixed", "Not found in the latest check. Confirm it, then close it")
                if evidence:
                    store.link(actor, item["ref"], evidence)
                out["fixed"].append(item["ref"])
    return out


def from_check(store: Store, actor: str, name: str, area: str, result: dict) -> dict:
    found = {}
    for group, label in (("error_types", "design rule"), ("erc_types", "schematic")):
        for kind, n in result[group].items():
            found[f"{group}:{kind}"] = (f"{name}: {kind.replace('_', ' ')} ({label})", "high", f"{n} errors in check {result['checked_at']}")
    for key, label in (("unconnected", "unconnected items"), ("parity", "board differs from the schematic")):
        if result[key]:
            found[key] = (f"{name}: {label}", "high", f"{result[key]} in check {result['checked_at']}")
    return sync(store, actor, f"pcb:{name}", area, found, result.get("evidence"), "Automatic KiCad check")


def area_of(rel) -> str:
    folder = Path(rel).parent.name
    return {"dcdc": "power"}.get(folder, folder if folder in ("esc", "flight-controller") else "pcb")


def check_design(store: Store, boards, actor: str, rel: str) -> dict:
    """Check a KiCad design and bring its issues up to date."""
    result = boards.check(actor, rel)
    return result | {"issues": from_check(store, "system:checks", Path(rel).stem, area_of(rel), result)}
