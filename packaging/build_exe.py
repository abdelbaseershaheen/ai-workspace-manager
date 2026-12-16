"""Build ``dist/AIWorkspaceManager.exe``: one file, no console window.

If an ``ai-agent-starter-kit`` folder exists at the repo root it is bundled too (the kit is
not part of the public repository; without it the "Apply golden rules" action reports it missing).
Pass ``--no-kit`` to leave it out even when present (use this for public release builds).

Run from the repo root with the project venv:  .venv\\Scripts\\python.exe packaging\\build_exe.py
Requires PyInstaller (``pip install pyinstaller``). Output is written to ``dist/``.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "AIWorkspaceManager"
KIT = "ai-agent-starter-kit"
MIGRATIONS = Path("src") / "aiwm" / "persistence" / "migrations"


def build_command(include_kit: bool = True) -> list[str]:
    """The PyInstaller command line; the kit is bundled only if ``include_kit`` and it exists. Separator for --add-data is ';' on Windows, ':' elsewhere."""
    sep = ";" if os.name == "nt" else ":"
    return [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed",
        "--name", NAME,
        "--paths", str(ROOT / "src"),
        "--collect-submodules", "aiwm",
        *(["--add-data", f"{ROOT / KIT}{sep}{KIT}"] if include_kit and (ROOT / KIT / "CLAUDE.md").is_file() else []),
        "--add-data", f"{ROOT / MIGRATIONS}{sep}aiwm/persistence/migrations",  # SQL schema files read at runtime
        str(ROOT / "packaging" / "aiwm_launcher.py"),
    ]


def main(argv: list[str] | None = None) -> int:
    include_kit = "--no-kit" not in (sys.argv[1:] if argv is None else argv)
    if include_kit and not (ROOT / KIT / "CLAUDE.md").is_file():
        print(f"note: no starter kit at {ROOT / KIT}; building without it", file=sys.stderr)
    return subprocess.run(build_command(include_kit), cwd=ROOT, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
