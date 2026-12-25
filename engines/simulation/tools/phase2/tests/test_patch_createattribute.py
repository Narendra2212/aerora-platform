"""
Tests for tools/phase2/patch_createattribute.py.

Run with any Python that has usd-core 25.11 (matches pxr inside Isaac Sim 6.1.0):
    python -m pytest tools/phase2/tests -q
Behavioral tests are skipped automatically when pxr is not importable.
"""
import importlib.util
import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
TOOL = HERE.parent / "patch_createattribute.py"

spec = importlib.util.spec_from_file_location("patch_createattribute", TOOL)
pc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pc)

try:
    from pxr import Sdf, Usd  # noqa: F401
    HAVE_PXR = True
except Exception:  # pragma: no cover
    HAVE_PXR = False


def patch_src(src: str, include_related=False):
    out, sites, shim = pc.analyze_and_patch(src.encode("utf-8"), "t.py", include_related)
    return out.decode("utf-8"), sites, shim


# ---------------------------------------------------------------- transformation

def test_wraps_literal_variable_keyword_and_fstring():
    src = textwrap.dedent('''\
        """doc"""
        def f(prim, key, value, t):
            prim.CreateAttribute("aerora:a", "string").Set("x")
            prim.CreateAttribute(f"aerora:{key}", t, True)
            prim.CreateAttribute("aerora:k", typeName="float", custom=True)
            prim.CreateAttribute("aerora:f", f"{t}[]")
        ''')
    out, sites, shim = patch_src(src)
    assert shim
    assert 'prim.CreateAttribute("aerora:a", _adp24_sdf_type("string")).Set("x")' in out
    assert 'prim.CreateAttribute(f"aerora:{key}", _adp24_sdf_type(t), True)' in out
    assert 'prim.CreateAttribute("aerora:k", typeName=_adp24_sdf_type("float"), custom=True)' in out
    assert 'prim.CreateAttribute("aerora:f", _adp24_sdf_type(f"{t}[]"))' in out
    assert [s["action"] for s in sites] == ["wrapped"] * 4
    # Shim lands after the docstring, before the first statement.
    assert out.index('"""doc"""') < out.index(pc.SHIM_BEGIN) < out.index("def f(")


def test_already_typed_calls_untouched_and_no_shim_when_nothing_to_do():
    src = 'from pxr import Sdf\ndef f(p):\n    p.CreateAttribute("a", Sdf.ValueTypeNames.String)\n'
    out, sites, shim = patch_src(src)
    assert out == src and not shim
    assert sites[0]["classification"] == "sdf_typed"
    assert sites[0]["action"] == "unchanged_already_typed"


def test_idempotent():
    src = 'def f(p, t):\n    p.CreateAttribute("a", t)\n'
    once, _, _ = patch_src(src)
    twice, sites, shim = patch_src(once)
    assert once == twice and not shim
    assert sites[0]["classification"] == "already_shimmed"
    assert once.count(pc.SHIM_BEGIN) == 1


def test_indeterminate_sites_reported_not_patched():
    src = 'def f(p, a, k):\n    p.CreateAttribute(*a)\n    p.CreateAttribute("x", **k)\n'
    out, sites, shim = patch_src(src)
    assert out == src
    assert {s["arg_form"] for s in sites} == {"starred_args", "double_star_kwargs"}
    assert all(s["classification"] == "indeterminate" for s in sites)


def test_related_reported_by_default_patched_on_request():
    src = 'def f(api):\n    api.CreatePrimvar("x", "float")\n'
    out, sites, _ = patch_src(src)
    assert out == src and sites[0]["action"] == "reported_not_patched_related"
    out2, sites2, _ = patch_src(src, include_related=True)
    assert '_adp24_sdf_type("float")' in out2 and sites2[0]["action"] == "wrapped"


def test_preserves_bom_crlf_and_non_ascii_offsets():
    src = '\ufeff"""AD-P24 — ünïcode doc"""\r\nX = "é"; p.CreateAttribute("π", "string")\r\n'
    raw = src.encode("utf-8")
    out, sites, shim = pc.analyze_and_patch(raw, "t.py", False)
    assert out.startswith(b"\xef\xbb\xbf")
    text = out.decode("utf-8-sig")
    assert 'p.CreateAttribute("π", _adp24_sdf_type("string"))' in text
    assert "\r\n" in text and "\n" not in text.replace("\r\n", "")  # CRLF kept everywhere
    compile(text, "t.py", "exec")


def test_lone_cr_refused():
    with pytest.raises(pc.PatchError):
        pc.analyze_and_patch(b'x = 1\rp.CreateAttribute("a", "b")\n', "t.py", False)


def test_cli_check_never_writes_and_apply_backs_up(tmp_path):
    f = tmp_path / "s.py"
    f.write_text('def g(p):\n    p.CreateAttribute("a", "string")\n', encoding="utf-8")
    before = f.read_bytes()
    r = subprocess.run([sys.executable, str(TOOL), "--check", "--file", str(f),
                        "--report", str(tmp_path / "r.json")], capture_output=True, text=True)
    assert r.returncode == 0 and f.read_bytes() == before
    assert "PATCH_STATUS=CHECK_WOULD_PATCH" in r.stdout
    r = subprocess.run([sys.executable, str(TOOL), "--apply", "--file", str(f),
                        "--report", str(tmp_path / "r2.json"), "--diff", str(tmp_path / "d.diff"),
                        "--backup-suffix", ".bak_test"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "s.py.bak_test").read_bytes() == before
    rep = json.loads((tmp_path / "r2.json").read_text())
    assert rep["status"] == "PATCHED" and rep["changed"] and rep["backup"].endswith(".bak_test")
    assert "+" + "    p.CreateAttribute(\"a\", _adp24_sdf_type(\"string\"))" in (tmp_path / "d.diff").read_text()
    # Second apply is a no-op and refuses to clobber an existing backup only if it would write.
    r = subprocess.run([sys.executable, str(TOOL), "--apply", "--file", str(f),
                        "--backup-suffix", ".bak_test"], capture_output=True, text=True)
    assert r.returncode == 0 and "PATCH_STATUS=NO_CHANGE_NEEDED" in r.stdout


# ---------------------------------------------------------------- behavioral (real pxr)

HELPER_SCRIPT = textwrap.dedent('''\
    """Mimics the Phase 2 Step 1 metadata helper as described in the v2 handoff."""
    import sys
    from pxr import Usd, UsdGeom

    def _usd_type_for(value):
        if isinstance(value, bool):
            return "bool"
        if isinstance(value, int):
            return "int"
        if isinstance(value, float):
            return "double"
        if isinstance(value, (tuple, list)) and len(value) == 3:
            return "double3"
        return "string"

    def set_metadata(prim, key, value):
        # Two positional args: matches the field signature Prim.CreateAttribute(Prim, str, str).
        attr = prim.CreateAttribute("aerora:" + key, _usd_type_for(value))
        attr.Set(value)
        return attr

    stage = Usd.Stage.CreateNew(sys.argv[1])
    root = UsdGeom.Xform.Define(stage, "/World/AD_P24").GetPrim()
    set_metadata(root, "aircraft_id", "AD-P24")
    set_metadata(root, "rotor_count", 6)
    set_metadata(root, "mtow_kg_target", 24.0)
    set_metadata(root, "physical_validation", False)
    set_metadata(root, "position_m", (0.0, -2.0, 3.0))
    set_metadata(root, "standoff_target_m", 2.0)
    stage.SetDefaultPrim(root)
    stage.GetRootLayer().Save()
    print("METADATA_OK")
    ''')


@pytest.mark.skipif(not HAVE_PXR, reason="pxr not available")
def test_behavior_before_and_after_patch(tmp_path):
    script = tmp_path / "helper.py"
    script.write_text(HELPER_SCRIPT, encoding="utf-8")
    usd = tmp_path / "out.usda"

    r = subprocess.run([sys.executable, str(script), str(usd)], capture_output=True, text=True)
    assert r.returncode != 0
    # Exact field signature (two positional args) reproduced on pxr 0.25.11.
    assert "Boost.Python.ArgumentError" in r.stderr
    assert "Prim.CreateAttribute(Prim, str, str)" in r.stderr

    r = subprocess.run([sys.executable, str(TOOL), "--apply", "--file", str(script),
                        "--backup-suffix", ".orig"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout
    assert "CREATEATTRIBUTE_SITES_WRAPPED=1" in r.stdout

    r = subprocess.run([sys.executable, str(script), str(usd)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "METADATA_OK" in r.stdout

    from pxr import Usd, Gf
    stage = Usd.Stage.Open(str(usd))
    p = stage.GetPrimAtPath("/World/AD_P24")
    got = {a.GetName(): (str(a.GetTypeName()), a.Get()) for a in p.GetAttributes() if a.IsCustom()}
    assert got["aerora:aircraft_id"] == ("string", "AD-P24")
    assert got["aerora:rotor_count"] == ("int", 6)
    assert got["aerora:mtow_kg_target"] == ("double", 24.0)
    assert got["aerora:physical_validation"] == ("bool", False)
    assert got["aerora:position_m"] == ("double3", Gf.Vec3d(0.0, -2.0, 3.0))
    assert str(stage.GetDefaultPrim().GetPath()) == "/World/AD_P24"


@pytest.mark.skipif(not HAVE_PXR, reason="pxr not available")
def test_shim_rejects_unknown_type_with_named_error(tmp_path):
    ns = {}
    exec(pc.SHIM_TEMPLATE.format(begin=pc.SHIM_BEGIN, end=pc.SHIM_END,
                                 func=pc.SHIM_FUNC, ver="t"), ns)
    shim = ns[pc.SHIM_FUNC]
    from pxr import Sdf
    assert shim("str") == Sdf.ValueTypeNames.String  # alias
    assert shim(Sdf.ValueTypeNames.Float3) == Sdf.ValueTypeNames.Float3  # pass-through
    with pytest.raises(ValueError, match="ADP24_USD_TYPE_UNRESOLVED: 'vec3'"):
        shim("vec3")
    with pytest.raises(TypeError, match="got int"):
        shim(3)
