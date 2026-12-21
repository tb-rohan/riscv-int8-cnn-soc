"""Thin wrapper delegating to root `run_all.py` (Single Source of Truth)."""

from __future__ import annotations

import runpy
from pathlib import Path

if __name__ == "__main__":
    runpy.run_path(str(Path(__file__).resolve().parent.parent / "run_all.py"), run_name="__main__")
