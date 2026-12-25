"""Standalone launcher for running Photo Sorter directly via `python photosorter.py`."""

from __future__ import annotations

import sys
from pathlib import Path

_SRC_DIR = Path(__file__).resolve().parent / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from photo_sorter.ui.app import launch_gui  # noqa: E402

if __name__ == "__main__":
    launch_gui()
