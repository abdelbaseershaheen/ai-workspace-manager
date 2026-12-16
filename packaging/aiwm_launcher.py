"""PyInstaller entry script. Kept outside the package so the package's relative imports work when frozen."""
import sys

from aiwm.launcher import main

if __name__ == "__main__":
    raise SystemExit(main())
