# Photo Sorter

A Python desktop application to chronologically organize, rename, and deduplicate personal photo and video libraries.

> [!NOTE]
> **First public release:** This initial release has already been tested in practice on a personal library of **6,257 files across 157 folders (~61 GB)**. There is still room to improve UI/UX, performance, and additional features, but the core scanning, metadata extraction, and preview workflow works reliably for everyday use. For maximum safety—or whenever trying it on an important archive—running in **Copy** mode first is recommended.

## Key Features

- **Pure-Python timestamp extraction (no external binaries):**
  - **Images:** EXIF (`DateTimeOriginal` → `DateTimeDigitized` → `DateTime`) → XMP / IPTC / PNG text → EXIF GPS.
  - **Videos:** container metadata (QuickTime `creationdate`/`©day`, MP4/MOV `mvhd`, AVI `IDIT`/`ICRD`, WMV/ASF, MKV/WebM) → XMP / IPTC.
  - **Fallbacks:** sidecars (`.thm`, `.xmp`, Google Takeout `.json`) → filename patterns → filesystem timestamps (`mtime`/`ctime`) → `Unknown/`.
- **Suspicious-date alerts:** flags zeroed EXIF clocks (`0000:00:00`), common reset dates (`1970/1980/2000-01-01`, `Jan 1 00:xx`), and future dates, with one-click exclusion (`Skip Warnings`).
- **Fast duplicate detection:** indexes by exact byte size first and computes `MD5` only on size matches; duplicates appear in their real target folder unchecked by default.
- **Safe & idempotent operations:** supports **Move** and **Copy** modes, skips already-organized files, prevents overwrites on collisions, and optionally cleans empty source subdirectories without touching the root folder.
- **Interactive preview & live inspector:** tri-state folder/file tree paired with an async image preview pane (EXIF-oriented thumbnails, metadata readout, `↑`/`↓` navigation, and *Open file* / *Open folder* shortcuts).

## Installation & Usage

Requires **Python 3.10+**.

```bash
git clone https://github.com/antoniojarasanchez/photo-sorter.git
cd photo-sorter
pip install -r requirements.txt
python photosorter.py
```

Or install into a virtual environment as a package:

```bash
python -m venv .venv
# Windows: .\.venv\Scripts\Activate.ps1  |  Linux/macOS: source .venv/bin/activate
pip install -e .
photo-sorter
```

## Output Naming & Provenance Suffixes

```text
<target>/
└── 2025/
    └── 11 - November/
        └── 06/
            ├── 2025_11_06_110024.cr2
            ├── 2025_11_06_110707_FNOM.webp
            └── 2025_11_06_112905.jpg
```

| Suffix | Meaning |
| --- | --- |
| *(none)* | Embedded metadata (EXIF, video container, XMP, IPTC, PNG) or sidecar (`.thm`/`.xmp`/`.json`) |
| `_GPS` | Timestamp derived from EXIF GPS tags |
| `_FNOM` | Timestamp parsed from the original filename |
| `_FMOD` | Filesystem modification time (`mtime`) |
| `_FCRE` | Filesystem creation time (`ctime`) |

## Planned Improvements

- **Undo support:** revert completed runs safely.
- **Custom filename prefixes & suffixes:** configurable naming templates alongside chronological dates.
- **Multi-language support:** UI language selector.
- **UI/UX and performance refinements:** faster scanning and preview handling on very large libraries.