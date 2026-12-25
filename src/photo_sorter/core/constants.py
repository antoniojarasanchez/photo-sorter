"""Global constants for Photo Sorter."""

from __future__ import annotations

import re

MONTHS_IN_ENGLISH: dict[int, str] = {
    1: "01 - January",
    2: "02 - February",
    3: "03 - March",
    4: "04 - April",
    5: "05 - May",
    6: "06 - June",
    7: "07 - July",
    8: "08 - August",
    9: "09 - September",
    10: "10 - October",
    11: "11 - November",
    12: "12 - December",
}

DEFAULT_MIN_VALID_YEAR = 1970
UNKNOWN_FOLDER_NAME = "Unknown"

SUPPORTED_IMAGE_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".jpg",
        ".jpeg",
        ".png",
        ".heic",
        ".heif",
        ".webp",
        ".tiff",
        ".tif",
        ".bmp",
        ".gif",
        ".cr2",
        ".cr3",
        ".nef",
        ".arw",
        ".dng",
        ".raf",
        ".orf",
    }
)

SUPPORTED_VIDEO_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".mp4",
        ".mov",
        ".avi",
        ".mkv",
        ".flv",
        ".wmv",
        ".asf",
        ".mts",
        ".m2ts",
        ".m4v",
        ".3gp",
        ".webm",
        ".mpg",
        ".mpeg",
        ".mod",
        ".vob",
    }
)

ISO_BMFF_VIDEO_EXTENSIONS: frozenset[str] = frozenset({".mp4", ".mov", ".m4v", ".3gp"})
RIFF_AVI_EXTENSIONS: frozenset[str] = frozenset({".avi"})
ASF_VIDEO_EXTENSIONS: frozenset[str] = frozenset({".wmv", ".asf"})
MATROSKA_VIDEO_EXTENSIONS: frozenset[str] = frozenset({".mkv", ".webm"})

SUPPORTED_EXTENSIONS: frozenset[str] = SUPPORTED_IMAGE_EXTENSIONS | SUPPORTED_VIDEO_EXTENSIONS

# Ordered from most specific (date + time) to least specific (date only).
# All patterns use digit boundaries to avoid false matches inside numeric IDs.
FILENAME_DATE_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Photo Sorter output format: 2025_02_21_000000_FNOM.jpg
    re.compile(r"(?<!\d)((?:19|20)\d{2})_(\d{2})_(\d{2})_(\d{2})(\d{2})(\d{2})(?!\d)"),
    # WhatsApp with appended time: IMG-20250525-WA0011_053759.jpg
    re.compile(r"(?<!\d)((?:19|20)\d{2})(\d{2})(\d{2})-WA\d+_(\d{2})(\d{2})(\d{2})(?!\d)"),
    # Compact YYYYMMDD[_-]HHMMSS (also handles Pixel/Android milliseconds: PXL_20251205_023043314)
    re.compile(r"(?<!\d)((?:19|20)\d{2})(\d{2})(\d{2})[_-](\d{2})(\d{2})(\d{2})(?:\d{3})?(?!\d)"),
    # Separated date + separated time: Screenshot_2025-11-27-00-15-53-181, 2025.11.27 00.15.53
    re.compile(
        r"(?<!\d)((?:19|20)\d{2})[-_. ](\d{2})[-_. ](\d{2})[-_ T](\d{2})[-.:_](\d{2})[-.:_](\d{2})(?!\d)"
    ),
    # Separated date + compact time: 2025-11-27-001553
    re.compile(r"(?<!\d)((?:19|20)\d{2})[-_.](\d{2})[-_.](\d{2})[-_ T](\d{2})(\d{2})(\d{2})(?!\d)"),
    # WhatsApp date-only variants
    re.compile(r"WA((?:19|20)\d{2})(\d{2})(\d{2})(?!\d)"),
    re.compile(r"(?<!\d)((?:19|20)\d{2})(\d{2})(\d{2})-WA"),
    # Separated or spaced date-only: 2025 - 12 - 08 - Event.png, 2025-12-08.jpg, 2007.07.14.jpg
    re.compile(r"(?<!\d)((?:19|20)\d{2})\s*[-_.]\s*(\d{2})\s*[-_.]\s*(\d{2})(?!\d)"),
)
