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
