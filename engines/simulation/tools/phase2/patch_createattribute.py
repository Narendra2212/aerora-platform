#!/usr/bin/env python3
"""
Aerora AD-P24 - Phase 2 Step 1 minimal repair: USD attribute type resolution.

DEFECT (reproduced on pxr 0.25.11, the USD build inside Isaac Sim 6.1.0):

    Boost.Python.ArgumentError: Prim.CreateAttribute(Prim, str, str)

pxr's Python binding for Usd.Prim.CreateAttribute(name, typeName, ...) requires
typeName to be an Sdf.ValueTypeName. A Python str (e.g. "string", "float") has
no implicit conversion and raises ArgumentError before any USD is authored.

REPAIR (minimum required change):

1. Insert one small shim function, _adp24_sdf_type(), after the module docstring.
   It passes Sdf.ValueTypeName through unchanged, resolves str via
   Sdf.ValueTypeNames.Find(), and raises a ValueError naming the exact bad type
   for unknown names (an unresolved name otherwise produces an opaque
   Tf.ErrorException from SdfAttributeSpec::New). pxr is imported lazily inside
   the shim, so defining it before SimulationApp starts is safe.
2. Wrap ONLY the typeName argument of each `<expr>.CreateAttribute(...)` call
   in _adp24_sdf_type(...). Calls whose type argument is already an
   `...ValueTypeNames.X` expression are left byte-for-byte unchanged.

Nothing else in the file is modified: sensor constructors, camera, depth, LiDAR,
paths, and output logic are untouched. Edits are spliced at exact AST byte
offsets, so formatting, comments, UTF-8 BOM and line endings are preserved.

Related calls with the same defect class (CreatePrimvar, UsdShade CreateInput /
CreateOutput) are REPORTED by default and only patched with --include-related.

USAGE
    # Report only (no write):
    python.sh patch_createattribute.py --check  --file phase2_step1_sensorized.py --report scan.json
    # Apply (timestamped backup is written first, never overwritten):
    python.sh patch_createattribute.py --apply  --file phase2_step1_sensorized.py \
        --report patch_report.json --diff patch.diff

EXIT CODES
    0  check completed / patch applied / nothing to change
    2  error (parse failure, unsupported file, compile failure after patch, ...)
    4  --apply refused: indeterminate call sites present (see report); use
       --allow-indeterminate to patch the determinate sites anyway

Runs on Python >= 3.8 (stdlib only). Run it with the Isaac launcher (Python 3.12)
so the target script's syntax is parsed by the same interpreter that runs it.
"""
from __future__ import annotations

import argparse
import ast
import datetime as _dt
import difflib
import hashlib
import json
import os
import sys
from pathlib import Path

TOOL_VERSION = "1.0.0"

SHIM_FUNC = "_adp24_sdf_type"
SHIM_BEGIN = "# >>> ADP24_SDF_TYPE_SHIM"
SHIM_END = "# <<< ADP24_SDF_TYPE_SHIM"

SHIM_TEMPLATE = '''{begin} (inserted by tools/phase2/patch_createattribute.py v{ver}; do not hand-edit)
_ADP24_SDF_TYPE_ALIASES = {{"str": "string", "boolean": "bool", "integer": "int"}}


def {func}(type_spec):
    """Resolve a USD attribute type for pxr typeName arguments.

    pxr 0.25.11 (Isaac Sim 6.1) requires Sdf.ValueTypeName; a Python str raises
    Boost.Python.ArgumentError. Sdf.ValueTypeName passes through unchanged; str
    resolves via Sdf.ValueTypeNames.Find(); unknown names raise ValueError naming
    the offending type. pxr is imported lazily (safe before SimulationApp starts).
    """
    from pxr import Sdf

    if isinstance(type_spec, Sdf.ValueTypeName):
        if not type_spec:
            raise ValueError("ADP24_USD_TYPE_UNRESOLVED: empty Sdf.ValueTypeName")
        return type_spec
    if isinstance(type_spec, str):
        name = type_spec.strip()
        name = _ADP24_SDF_TYPE_ALIASES.get(name, name)
        resolved = Sdf.ValueTypeNames.Find(name)
        if not resolved:
            raise ValueError(
                "ADP24_USD_TYPE_UNRESOLVED: %r is not a valid Sdf value type name" % (type_spec,)
            )
        return resolved
    raise TypeError(
        "ADP24_USD_TYPE_UNRESOLVED: expected str or Sdf.ValueTypeName, got %s"
        % type(type_spec).__name__
    )
{end}


'''

# method name -> (positional index of typeName, keyword name)
PRIMARY_TARGETS = {"CreateAttribute": (1, "typeName")}
RELATED_TARGETS = {
    "CreatePrimvar": (1, "typeName"),  # UsdGeom.PrimvarsAPI - same Boost signature defect
    "CreateInput": (1, "typeName"),  # UsdShade.Shader / NodeGraph
    "CreateOutput": (1, "typeName"),  # UsdShade.Shader / NodeGraph
}


class PatchError(Exception):
    pass


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _line_starts(data: bytes):
    starts = [0]
    for i, b in enumerate(data):
        if b == 0x0A:
            starts.append(i + 1)
    return starts


def _abs_offset(starts, lineno: int, col_bytes: int) -> int:
    return starts[lineno - 1] + col_bytes


def _dotted(node) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def _classify(type_node) -> str:
    if isinstance(type_node, ast.Call) and isinstance(type_node.func, ast.Name) \
            and type_node.func.id == SHIM_FUNC:
        return "already_shimmed"
    if isinstance(type_node, ast.Attribute) and "ValueTypeNames" in _dotted(type_node).split("."):
        return "sdf_typed"
    if isinstance(type_node, ast.Constant) and isinstance(type_node.value, str):
        return "str_literal"
    if isinstance(type_node, ast.JoinedStr):
        return "str_fstring"
    return "dynamic"


def _find_type_arg(call: ast.Call, pos_index: int, kw_name: str):
    """Return (node, how) for the typeName argument, or (None, reason)."""
    for i, a in enumerate(call.args):
        if isinstance(a, ast.Starred) and i <= pos_index:
            return None, "starred_args"
    if len(call.args) > pos_index:
        return call.args[pos_index], "positional"
    for kw in call.keywords:
        if kw.arg == kw_name:
            return kw.value, "keyword"
        if kw.arg is None:  # **kwargs could carry typeName
            return None, "double_star_kwargs"
    return None, "missing"


def _shim_insert_offset(tree: ast.Module, starts) -> int:
    body = list(tree.body)
    idx = 0
    if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) \
            and isinstance(body[0].value.value, str):
        idx = 1
    while idx < len(body) and isinstance(body[idx], ast.ImportFrom) and body[idx].module == "__future__":
        idx += 1
    if idx < len(body):
        return starts[body[idx].lineno - 1]
    # File is only a docstring / future imports: append at end.
    return None


def analyze_and_patch(source_bytes: bytes, filename: str, include_related: bool):
    bom = source_bytes.startswith(b"\xef\xbb\xbf")
    body = source_bytes[3:] if bom else source_bytes

    # Lone CR line endings would desynchronise AST line numbers from byte offsets.
    stripped = body.replace(b"\r\n", b"")
    if b"\r" in stripped:
        raise PatchError("file contains lone CR line endings; refusing to splice")

    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError as e:
        raise PatchError("file is not valid UTF-8: %s" % e)
    try:
        tree = ast.parse(text, filename=filename)
    except SyntaxError as e:
        raise PatchError("target does not parse with Python %s: %s" % (sys.version.split()[0], e))

    starts = _line_starts(body)
    lines = text.split("\n")
    targets = dict(PRIMARY_TARGETS)
    targets.update(RELATED_TARGETS)

    sites = []
    edits = []  # (start, end) byte offsets of type-arg nodes to wrap
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        method = node.func.attr
        if method not in targets:
            continue
        is_primary = method in PRIMARY_TARGETS
        pos_index, kw_name = targets[method]
        type_node, how = _find_type_arg(node, pos_index, kw_name)
        site = {
            "method": method,
            "line": node.lineno,
            "col": node.col_offset,
            "receiver": _dotted(node.func.value) or type(node.func.value).__name__,
            "source_line": lines[node.lineno - 1].strip()[:240],
            "scope": "primary" if is_primary else "related",
        }
        if type_node is None:
            site.update(classification="indeterminate", arg_form=how, action="skipped_indeterminate")
            sites.append(site)
            continue
        cls = _classify(type_node)
        site.update(classification=cls, arg_form=how,
                    type_arg_source=ast.get_source_segment(text, type_node))
        if cls in ("already_shimmed", "sdf_typed"):
            site["action"] = "unchanged_already_typed"
        elif not is_primary and not include_related:
            site["action"] = "reported_not_patched_related"
        else:
            site["action"] = "wrapped"
            s = _abs_offset(starts, type_node.lineno, type_node.col_offset)
            e = _abs_offset(starts, type_node.end_lineno, type_node.end_col_offset)
            edits.append((s, e))
        sites.append(site)

    sites.sort(key=lambda x: (x["line"], x["col"]))

    new_body = body
    for s, e in sorted(edits, reverse=True):
        new_body = new_body[:s] + (SHIM_FUNC + "(").encode() + new_body[s:e] + b")" + new_body[e:]

    shim_inserted = False
    if edits and SHIM_BEGIN.encode() not in body:
        shim = SHIM_TEMPLATE.format(begin=SHIM_BEGIN, end=SHIM_END, func=SHIM_FUNC, ver=TOOL_VERSION)
        newline = "\r\n" if b"\r\n" in body else "\n"
        shim_b = shim.replace("\n", newline).encode("utf-8")
        # Recompute insertion point on the edited text (edits only lengthen lines
        # after the insertion point, never before the first statement's line start,
        # unless the first statement itself is edited - which is still after its start).
        new_tree = ast.parse(new_body.decode("utf-8"), filename=filename)
        off = _shim_insert_offset(new_tree, _line_starts(new_body))
        if off is None:
            new_body = new_body + (newline.encode() if not new_body.endswith(b"\n") else b"") + shim_b
        else:
            new_body = new_body[:off] + shim_b + new_body[off:]
        shim_inserted = True

    new_bytes = (b"\xef\xbb\xbf" if bom else b"") + new_body
    if new_bytes != source_bytes:
        try:
            compile(new_body.decode("utf-8"), filename, "exec")
        except SyntaxError as e:
            raise PatchError("patched source failed to compile: %s" % e)

    return new_bytes, sites, shim_inserted


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="report call sites only; never write")
    mode.add_argument("--apply", action="store_true", help="write patched file (after timestamped backup)")
    ap.add_argument("--file", required=True)
    ap.add_argument("--report", help="write JSON report here")
    ap.add_argument("--diff", help="write unified diff here")
    ap.add_argument("--include-related", action="store_true",
                    help="also patch CreatePrimvar / CreateInput / CreateOutput type arguments")
    ap.add_argument("--allow-indeterminate", action="store_true")
    ap.add_argument("--backup-suffix", default=None,
                    help="backup suffix (default: .before_createattr_fix_<UTC timestamp>)")
    args = ap.parse_args(argv)

    path = Path(args.file)
    report = {
        "tool": "tools/phase2/patch_createattribute.py",
        "tool_version": TOOL_VERSION,
        "python": sys.version.split()[0],
        "mode": "check" if args.check else "apply",
        "file": str(path),
        "include_related": bool(args.include_related),
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
    }

    def emit(status: str, rc: int) -> int:
        report["status"] = status
        if args.report:
            Path(args.report).write_text(json.dumps(report, indent=2), encoding="utf-8")
        sites = report.get("sites", [])
        primary = [s for s in sites if s["scope"] == "primary"]
        print("PATCH_STATUS=%s" % status)
        print("CREATEATTRIBUTE_SITES_TOTAL=%d" % len(primary))
        print("CREATEATTRIBUTE_SITES_WRAPPED=%d" % sum(s["action"] == "wrapped" for s in primary))
        print("CREATEATTRIBUTE_SITES_WOULD_WRAP=%d" % sum(s["action"] == "would_wrap" for s in primary))
        print("CREATEATTRIBUTE_SITES_ALREADY_TYPED=%d" % sum(s["action"] == "unchanged_already_typed" for s in primary))
        print("RELATED_SITES_UNPATCHED=%d" % sum(s["action"] == "reported_not_patched_related"
                                                and s["classification"] not in ("sdf_typed",) for s in sites))
        print("INDETERMINATE_SITES=%d" % sum(s["classification"] == "indeterminate" for s in sites))
        for s in sites:
            print("SITE line=%-5d %-16s %-26s %-24s %s" % (
                s["line"], s["method"], s["classification"], s["action"], s["source_line"][:120]))
        if "error" in report:
            print("PATCH_ERROR=%s" % report["error"])
        return rc

    if not path.is_file():
        report["error"] = "file not found"
        return emit("ERROR", 2)

    original = path.read_bytes()
    report["sha256_before"] = _sha256(original)
    try:
        patched, sites, shim_inserted = analyze_and_patch(original, str(path), args.include_related)
    except PatchError as e:
        report["error"] = str(e)
        return emit("ERROR", 2)

    report["sites"] = sites
    report["shim_inserted"] = shim_inserted
    report["shim_already_present"] = SHIM_BEGIN.encode() in original
    report["sha256_after"] = _sha256(patched)
    changed = patched != original
    report["changed"] = changed

    diff_text = "".join(difflib.unified_diff(
        original.decode("utf-8-sig").splitlines(True),
        patched.decode("utf-8-sig").splitlines(True),
        fromfile="a/" + path.name, tofile="b/" + path.name))
    if args.diff:
        Path(args.diff).write_text(diff_text, encoding="utf-8")

    indeterminate = [s for s in sites if s["classification"] == "indeterminate"]

    if args.check:
        # Make it unambiguous in check reports that nothing was written.
        for s in sites:
            if s["action"] == "wrapped":
                s["action"] = "would_wrap"
        report["would_change"] = changed
        return emit("CHECK_WOULD_PATCH" if changed else "CHECK_NO_CHANGE_NEEDED", 0)

    if indeterminate and not args.allow_indeterminate:
        report["error"] = "indeterminate call sites present; refusing to write (see sites)"
        return emit("REFUSED_INDETERMINATE", 4)

    if not changed:
        return emit("NO_CHANGE_NEEDED", 0)

    suffix = args.backup_suffix or ".before_createattr_fix_" + _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%d_%H%M%S")
    backup = path.with_name(path.name + suffix)
    if backup.exists():
        report["error"] = "backup already exists: %s" % backup
        return emit("ERROR", 2)
    backup.write_bytes(original)
    try:
        os.chmod(backup, os.stat(path).st_mode)
    except OSError:
        pass
    report["backup"] = str(backup)

    tmp = path.with_name(path.name + ".adp24_tmp")
    tmp.write_bytes(patched)
    try:
        os.chmod(tmp, os.stat(path).st_mode)
    except OSError:
        pass
    os.replace(tmp, path)
    if _sha256(path.read_bytes()) != report["sha256_after"]:
        report["error"] = "post-write verification failed"
        return emit("ERROR", 2)
    return emit("PATCHED", 0)


if __name__ == "__main__":
    sys.exit(main())
