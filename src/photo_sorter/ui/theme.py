"""AMOLED visual theme and cross-platform typography."""

from __future__ import annotations

import platform

BG_COLOR = "#050505"
FRAME_COLOR = "#101010"
ELEVATED_COLOR = "#1a1a1a"
ACCENT_COLOR = "#1f538d"
TEXT_COLOR = "#ffffff"
MUTED_TEXT_COLOR = "#9a9a9a"
ERROR_COLOR = "#ff4d4d"
WARNING_COLOR = "#ffcc00"
SUCCESS_COLOR = "#5cd65c"


def _resolve_font_family() -> str:
    system = platform.system()
    if system == "Windows":
        return "Segoe UI"
    if system == "Darwin":
        return "Helvetica Neue"
    return "DejaVu Sans"


FONT_FAMILY = _resolve_font_family()
FONT_TITLE = (FONT_FAMILY, 13, "bold")
FONT_NORMAL = (FONT_FAMILY, 12)
FONT_SMALL = (FONT_FAMILY, 10)
