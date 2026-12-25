import importlib.util
from pathlib import Path

ROOT = Path(__file__).parents[1]


def test_importer_leaves_secrets_and_junk(tmp_path):
    spec = importlib.util.spec_from_file_location("imp", ROOT / "tools" / "import_workspace.py")
    imp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(imp)
    fake_key = "AK" + "IA" + "A" * 16
    files = {"cad/arm.step": "ISO-10303 test arm", "cad/arm copy.step": "ISO-10303 test arm", "notes.txt": "hello", "x credentials.txt": "k", ".env": "A=1",
             "ai/run.py": f"KEY='{fake_key}'", "ai/cfg.json": '{"client_secret": "abcdefghijklmnop"}', "tool.exe": "MZ", "venv/lib/a.py": "x",
             "odd/pyvenv.cfg": "", "odd/b.py": "y", "pyproject.toml": (ROOT / "pyproject.toml").read_text()}
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    got = {p.as_posix(): w for p, w in imp.plan(tmp_path)}
    assert [k for k, v in got.items() if v == "copy"] == ["cad/arm copy.step"]
    assert got["cad/arm.step"] == got["pyproject.toml"] == "already in the repository"
    assert {k for k, v in got.items() if v == "may hold a secret"} == {"x credentials.txt", ".env", "ai/run.py", "ai/cfg.json"}
    assert got["notes.txt"] == "review by hand" and not any(k.startswith(("venv", "odd")) and k.endswith("b.py") for k in got)
