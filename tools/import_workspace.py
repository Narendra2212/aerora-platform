r"""Brings the remaining engineering files from the old folder into this repository.

    python tools/import_workspace.py C:\Aerora            shows what would happen
    python tools/import_workspace.py C:\Aerora --apply    copies the files

Files go to imports/, keeping their folder structure. Nothing in the old folder
changes. Files that may hold passwords or keys are never copied, only listed.
"""
import argparse
import hashlib
import os
import re
import shutil
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".git", ".venv", "venv", "env", "node_modules", "__pycache__", ".pytest_cache", "slprj", "site-packages",
             "dist", "build", ".idea", ".vs", ".aws", ".ssh", "$recycle.bin", "fp-info-cache"}
KEEP = set(""".kicad_pcb .kicad_sch .kicad_pro .kicad_sym .kicad_mod .kicad_dru .kicad_wks .step .stp .iges .igs .f3d .f3z .stl .3mf .dxf
 .slx .mdl .m .mlx .sldd .c .h .cpp .hpp .ld .ioc .s .py .js .ts .cs .qml .cmake .ps1 .sh .bat .cmd .yaml .yml .toml .json .jsonl .xml .urdf .sdf .usd .usda .usdc
 .md .rst .csv .pdf .docx .xlsx .pptx .tflite .onnx .svg""".split())
NAMED = {"requirements.txt", "cmakelists.txt"}
SECRET_NAME = re.compile(r"cred|secret|passw|token|\.env|id_rsa|\.pem$|\.pfx$|\.key$|service.?account", re.I)
SECRET_TEXT = re.compile(rb"(?:AKIA|ASIA)[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY|gh[pousr]_[A-Za-z0-9]{36}|sk-[A-Za-z0-9_-]{24,}|re_[A-Za-z0-9]{8,}_[A-Za-z0-9]{12,}|AIza[0-9A-Za-z_-]{35}"
                         rb"|(?i:(?:secret|password|passwd|api_?key|access_?key|client_secret|token)[\"']?\s*[:=]\s*[\"'][^\"'\s]{12,}[\"'])")
MAX = 95 * 1024 * 1024  # GitHub refuses files over 100 MB outside Git LFS


def digest(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def plan(source: Path):
    """Yields (relative path, decision). The decision is 'copy' or the reason to leave the file."""
    have = {digest(p) for p in REPO.rglob("*") if p.is_file() and ".git" not in p.relative_to(REPO).parts}
    for folder, dirs, files in os.walk(source):
        dirs[:] = sorted(d for d in dirs if d.lower() not in SKIP_DIRS and not (Path(folder) / d).is_symlink()
                         and (Path(folder) / d).resolve() != REPO and not (Path(folder) / d / "pyvenv.cfg").exists())
        for name in sorted(files):
            path = Path(folder) / name
            rel = path.relative_to(source)
            try:
                if path.is_symlink():
                    yield rel, "link"
                elif SECRET_NAME.search(name):
                    yield rel, "may hold a secret"
                elif path.suffix.lower() not in KEEP and name.lower() not in NAMED:
                    yield rel, "review by hand" if path.suffix.lower() == ".txt" else "not an engineering file type"
                elif path.stat().st_size > MAX:
                    yield rel, "larger than 95 MB"
                elif SECRET_TEXT.search(path.read_bytes()):
                    yield rel, "may hold a secret"
                elif (d := digest(path)) in have:
                    yield rel, "already in the repository"
                else:
                    have.add(d)
                    yield rel, "copy"
            except OSError as e:
                yield rel, f"could not be read: {e.strerror}"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("source", type=Path)
    p.add_argument("--apply", action="store_true")
    args = p.parse_args()
    source = args.source.resolve()
    if not source.is_dir():
        sys.exit(f"Folder not found: {source}")
    rows = list(plan(source))
    for rel, what in rows:
        target = REPO / "imports" / rel
        if what == "copy" and args.apply:
            if target.exists():
                print(f"{'kept, differs':28} {rel}")
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / rel, target)
        if what not in ("not an engineering file type", "already in the repository"):
            print(f"{what:28} {rel}")
    print("\nSummary")
    for what, n in Counter(w for _, w in rows).most_common():
        print(f"  {n:6} {what}")
    print("\nCopied to imports/. Check the files before you commit them." if args.apply else "\nNothing was copied. Add --apply to copy.")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
