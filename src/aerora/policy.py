"""Decides how risky an MCP tool call is. The default for anything unknown is 'write'.

read      runs straight away
write     waits for a person to approve that exact call
critical  waits for a person, who must also type the tool's name
deny      never runs
"""
from fnmatch import fnmatchcase

LEVELS = ("deny", "critical", "read")  # first match wins; no match means "write"


def _matches(rule, tool, args) -> bool:
    if isinstance(rule, str):
        return fnmatchcase(tool, rule)
    return fnmatchcase(tool, rule["tool"]) and all(
        args.get(k) is not None and any(type(args[k]) is type(v) and args[k] == v for v in (want if isinstance(want, list) else [want]))
        for k, want in rule.get("args", {}).items())


def classify(rules: dict, tool: str, args: dict) -> str:
    for level in LEVELS:
        if any(_matches(r, tool, args) for r in rules.get(level, ())):
            return level
    return "write"


# No connector may do these, whatever its own rules say. Propulsion and flight are authorised outside Aerora.
NEVER = ("arm_motor*", "arm_vehicle*", "arm_aircraft*", "arm_drone*", "arm_propulsion*", "force_arm*", "*takeoff*", "*take_off*", "start_flight*", "start_mission*", "disable_failsafe*")


def effective(rules: dict, tool, args: dict, own=False) -> str:
    """The risk of calling a discovered tool. A wildcard cannot make a tool a read if the tool itself says that it changes things."""
    if not own and any(fnmatchcase(tool.name.lower(), n) for n in NEVER):
        return "deny"
    risk = classify(rules, tool.name, args)
    if risk == "read" and tool.name not in rules.get("read", ()):
        notes = getattr(tool, "annotations", None)
        by_pattern = not any(isinstance(r, dict) and r["tool"] == tool.name and _matches(r, tool.name, args) for r in rules.get("read", ()))
        says = lambda *names: next((v for n in names if (v := getattr(notes, n, None)) is not None), None)  # noqa: E731
        if notes and by_pattern and (says("read_only_hint", "readOnlyHint") is False or says("destructive_hint", "destructiveHint") is True and not says("read_only_hint", "readOnlyHint")):
            return "write"
    return risk
