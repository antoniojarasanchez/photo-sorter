"""Multi-layered pure-Python timestamp extraction and suspicious-date alerts for photos and videos."""

from __future__ import annotations

import json
import logging
import os
import re
import struct
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from PIL import ExifTags, Image

from photo_sorter.core.constants import (
    ASF_VIDEO_EXTENSIONS,
    DEFAULT_MIN_VALID_YEAR,
    FILENAME_DATE_PATTERNS,
    ISO_BMFF_VIDEO_EXTENSIONS,
    MATROSKA_VIDEO_EXTENSIONS,
    RIFF_AVI_EXTENSIONS,
    SUPPORTED_VIDEO_EXTENSIONS,
)
from photo_sorter.core.models import DateSource, MetadataResult

logger = logging.getLogger(__name__)

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except ImportError:  # pragma: no cover - optional dependency
    pass

_QUICKTIME_EPOCH = datetime(1904, 1, 1, tzinfo=timezone.utc)
_FILETIME_EPOCH = datetime(1601, 1, 1, tzinfo=timezone.utc)
_MATROSKA_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)

_ASF_HEADER_GUID = b"\x30\x26\xb2\x75\x8e\x66\xcf\x11\xa6\xd9\x00\xaa\x00\x62\xce\x6c"
_ASF_FILE_PROPS_GUID = b"\xa1\xdc\xab\x8c\x47\xa9\xcf\x11\x8e\xe4\x00\xc0\x0c\x20\x53\x65"

_EXIF_DATE_FORMATS = ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S")
_AVI_DATE_FORMATS = (
    "%a %b %d %H:%M:%S %Y",
    "%Y:%m:%d %H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y/%m/%d %H:%M:%S",
    "%Y-%m-%d",
    "%Y:%m:%d",
    "%Y/%m/%d",
)

_TAG_DATETIME_ORIGINAL = int(ExifTags.Base.DateTimeOriginal)
_TAG_DATETIME_DIGITIZED = int(ExifTags.Base.DateTimeDigitized)
_TAG_DATETIME = int(ExifTags.Base.DateTime)
_GPS_TAG_TIMESTAMP = 7
_GPS_TAG_DATESTAMP = 29

_SELF_PROVENANCE_PATTERN = re.compile(
    r"(?<!\d)((?:19|20)\d{2})_(\d{2})_(\d{2})_(\d{2})(\d{2})(\d{2})_(FMOD|FCRE)(?:_\d+)?$"
)

# Priority order for XMP date fields
_XMP_TAG_PATTERNS: tuple[re.Pattern[bytes], ...] = tuple(
    re.compile(
        rb'(?:' + tag + rb'\s*=\s*"([^"]+)"|<' + tag + rb'[^>]*>([^<]+)</' + tag + rb'>)'
    )
    for tag in (
        rb"exif:DateTimeOriginal",
        rb"photoshop:DateCreated",
        rb"xmp:CreateDate",
        rb"exif:DateTimeDigitized",
        rb"tiff:DateTime",
        rb"xmp:ModifyDate",
    )
)

_ISO_DATETIME_RE = re.compile(
    r"((?:19|20)\d{2})[-:](\d{2})[-:](\d{2})"
    r"(?:[T ](\d{2}):(\d{2}):(\d{2})(?:\.\d+)?(Z|[+-]\d{2}:?\d{2})?)?"
)

_QT_CREATION_ISO_RE = re.compile(
    rb"((?:19|20)\d{2}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2}))"
)

_ZERO_EXIF_RE = re.compile(r"^(?:0000[:\- ]00[:\- ]00|\s+[:\- ]\s+[:\- ]\s+)")


def is_valid_year(
    year: int,
    min_year: int = DEFAULT_MIN_VALID_YEAR,
    max_year: int | None = None,
) -> bool:
    """Return True if year falls within the accepted chronological range."""
    upper = max_year if max_year is not None else datetime.now().year
    return min_year <= year <= upper


def _parse_iso_datetime(
    raw_text: str,
    min_year: int,
    max_year: int | None,
) -> datetime | None:
    """Parse ISO-8601 date/datetime preserving camera wall-clock time on explicit offsets."""
    cleaned = raw_text.replace("\x00", "").strip()
    match = _ISO_DATETIME_RE.search(cleaned)
    if not match:
        return None
    try:
        year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
        hour = int(match.group(4)) if match.group(4) is not None else 0
        minute = int(match.group(5)) if match.group(5) is not None else 0
        second = int(match.group(6)) if match.group(6) is not None else 0
        tz_part = match.group(7)
        dt = datetime(year, month, day, hour, minute, second)
    except ValueError:
        return None

    if tz_part == "Z":
        dt = dt.replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)

    return dt if is_valid_year(dt.year, min_year, max_year) else None


def _parse_exif_datetime(raw_value: object, min_year: int, max_year: int | None) -> datetime | None:
    if isinstance(raw_value, bytes):
        raw_value = raw_value.decode("utf-8", errors="ignore")
    if not isinstance(raw_value, str):
        return None

    cleaned = raw_value.replace("\x00", "").strip()
    if len(cleaned) < 19:
        return None
    cleaned = cleaned[:19]

    for fmt in _EXIF_DATE_FORMATS:
        try:
            dt = datetime.strptime(cleaned, fmt)
            if is_valid_year(dt.year, min_year, max_year):
                return dt
        except ValueError:
            continue
    return None


def _is_zero_exif_value(raw_value: object) -> bool:
    if isinstance(raw_value, bytes):
        raw_value = raw_value.decode("utf-8", errors="ignore")
    if not isinstance(raw_value, str):
        return False
    cleaned = raw_value.replace("\x00", "").strip()
    return bool(cleaned and _ZERO_EXIF_RE.match(cleaned))


def _parse_gps_datetime(
    gps_ifd: dict,
    min_year: int,
    max_year: int | None,
) -> datetime | None:
    raw_date = gps_ifd.get(_GPS_TAG_DATESTAMP)
    if isinstance(raw_date, bytes):
        raw_date = raw_date.decode("utf-8", errors="ignore")
    if not isinstance(raw_date, str):
        return None

    cleaned_date = raw_date.replace("\x00", "").strip().replace("-", ":")
    try:
        base_date = datetime.strptime(cleaned_date[:10], "%Y:%m:%d")
    except ValueError:
        return None

    hour, minute, second = 0, 0, 0
    raw_time = gps_ifd.get(_GPS_TAG_TIMESTAMP)
    if isinstance(raw_time, (tuple, list)) and len(raw_time) == 3:
        try:
            hour = int(float(raw_time[0]))
            minute = int(float(raw_time[1]))
            second = int(float(raw_time[2]))
            if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
                hour, minute, second = 0, 0, 0
        except (TypeError, ValueError, ZeroDivisionError):
            hour, minute, second = 0, 0, 0

    utc_dt = datetime(
        base_date.year, base_date.month, base_date.day, hour, minute, second, tzinfo=timezone.utc
    )
    local_dt = utc_dt.astimezone().replace(tzinfo=None)
    return local_dt if is_valid_year(local_dt.year, min_year, max_year) else None


def _parse_png_info_datetime(
    img_info: dict,
    min_year: int,
    max_year: int | None,
) -> datetime | None:
    for key in ("Creation Time", "date:create", "date:modify", "XML:com.adobe.xmp"):
        val = img_info.get(key)
        if not val:
            continue
        if isinstance(val, bytes):
            val = val.decode("utf-8", errors="ignore")
        if not isinstance(val, str):
            continue

        if key == "XML:com.adobe.xmp":
            dt = _extract_xmp_from_bytes(val.encode("utf-8", errors="ignore"), min_year, max_year)
            if dt is not None:
                return dt
            continue

        dt = _parse_iso_datetime(val, min_year, max_year)
        if dt is not None:
            return dt

        dt = _parse_exif_datetime(val, min_year, max_year)
        if dt is not None:
            return dt

        try:
            parsed = parsedate_to_datetime(val.strip())
            if parsed.tzinfo is not None:
                parsed = parsed.astimezone().replace(tzinfo=None)
            if is_valid_year(parsed.year, min_year, max_year):
                return parsed
        except (TypeError, ValueError):
            continue
    return None


def _inspect_image_with_pillow(
    file_path: str,
    min_year: int,
    max_year: int | None,
) -> tuple[datetime | None, datetime | None, datetime | None, bool]:
    """Single-open Pillow inspection returning (exif_dt, png_dt, gps_dt, has_zero_exif)."""
    exif_dt: datetime | None = None
    png_dt: datetime | None = None
    gps_dt: datetime | None = None
    has_zero_exif = False

    try:
        with Image.open(file_path) as img:
            exif = img.getexif()
            if exif:
                exif_sub_ifd = {}
                try:
                    exif_sub_ifd = exif.get_ifd(ExifTags.IFD.Exif)
                except Exception:
                    exif_sub_ifd = {}

                candidate_values = (
                    exif_sub_ifd.get(_TAG_DATETIME_ORIGINAL),
                    exif.get(_TAG_DATETIME_ORIGINAL),
                    exif_sub_ifd.get(_TAG_DATETIME_DIGITIZED),
                    exif.get(_TAG_DATETIME_DIGITIZED),
                    exif.get(_TAG_DATETIME),
                    exif_sub_ifd.get(_TAG_DATETIME),
                )
                for raw_value in candidate_values:
                    if raw_value is None:
                        continue
                    if _is_zero_exif_value(raw_value):
                        has_zero_exif = True
                        continue
                    dt = _parse_exif_datetime(raw_value, min_year, max_year)
                    if dt is not None:
                        exif_dt = dt
                        break

                if exif_dt is None:
                    try:
                        gps_ifd = exif.get_ifd(ExifTags.IFD.GPSInfo)
                        if gps_ifd:
                            gps_dt = _parse_gps_datetime(gps_ifd, min_year, max_year)
                    except Exception:
                        gps_dt = None

            if exif_dt is None and img.info:
                png_dt = _parse_png_info_datetime(img.info, min_year, max_year)
    except Exception as exc:
        logger.debug("Pillow could not read metadata from %s: %s", file_path, exc)

    return exif_dt, png_dt, gps_dt, has_zero_exif


def extract_exif_date(
    file_path: str,
    min_year: int = DEFAULT_MIN_VALID_YEAR,
    max_year: int | None = None,
) -> datetime | None:
    """Extract image capture timestamp from EXIF with strict tag priority.

    Priority: DateTimeOriginal > DateTimeDigitized > DateTime.
    """
    exif_dt, _png_dt, _gps_dt, _zero = _inspect_image_with_pillow(file_path, min_year, max_year)
    return exif_dt


def _read_head_and_tail(file_path: str, window_bytes: int = 262144) -> bytes:
    size = os.path.getsize(file_path)
    with open(file_path, "rb") as handle:
        head = handle.read(window_bytes)
        if size <= window_bytes:
            return head
        handle.seek(max(window_bytes, size - window_bytes))
        tail = handle.read(window_bytes)
        return head + b"\n" + tail


def _extract_xmp_from_bytes(
    blob: bytes,
    min_year: int,
    max_year: int | None,
) -> datetime | None:
    for pattern in _XMP_TAG_PATTERNS:
        match = pattern.search(blob)
        if not match:
            continue
        raw = match.group(1) or match.group(2)
        if not raw:
            continue
        text = raw.decode("utf-8", errors="ignore").strip()
        dt = _parse_iso_datetime(text, min_year, max_year)
        if dt is not None:
            return dt
    return None


def extract_xmp_date(
    file_path: str,
    min_year: int = DEFAULT_MIN_VALID_YEAR,
    max_year: int | None = None,
    *,
    blob: bytes | None = None,
) -> datetime | None:
    """Extract capture timestamp from an embedded XMP packet."""
    try:
        data = blob if blob is not None else _read_head_and_tail(file_path)
        return _extract_xmp_from_bytes(data, min_year, max_year)
    except OSError as exc:
        logger.debug("Failed reading XMP from %s: %s", file_path, exc)
        return None


def extract_iptc_date(
    file_path: str,
    min_year: int = DEFAULT_MIN_VALID_YEAR,
    max_year: int | None = None,
    *,
    blob: bytes | None = None,
) -> datetime | None:
    """Extract capture date/time from embedded IPTC IIM records 2:55 (Date Created) and 2:60."""
    try:
        data = blob if blob is not None else _read_head_and_tail(file_path)
    except OSError as exc:
        logger.debug("Failed reading IPTC from %s: %s", file_path, exc)
        return None

    # Record 2, Dataset 55 (0x37): marker 0x1C 0x02 0x37 + uint16 length (8) + YYYYMMDD
    idx = data.find(b"\x1c\x02\x37\x00\x08")
    if idx == -1 or idx + 13 > len(data):
        return None

    raw_date = data[idx + 5 : idx + 13].decode("ascii", errors="ignore")
    if not raw_date.isdigit():
        return None

    try:
        year, month, day = int(raw_date[0:4]), int(raw_date[4:6]), int(raw_date[6:8])
    except ValueError:
        return None

    hour, minute, second = 0, 0, 0
    # Optional Record 2, Dataset 60 (0x3C): Time Created (HHMMSS or HHMMSS±HHMM)
    t_idx = data.find(b"\x1c\x02\x3c")
    if t_idx != -1 and t_idx + 5 <= len(data):
        t_len = struct.unpack(">H", data[t_idx + 3 : t_idx + 5])[0]
        if 6 <= t_len <= 16 and t_idx + 5 + t_len <= len(data):
            raw_time = data[t_idx + 5 : t_idx + 11].decode("ascii", errors="ignore")
            if raw_time.isdigit():
                h, m, s = int(raw_time[0:2]), int(raw_time[2:4]), int(raw_time[4:6])
                if 0 <= h <= 23 and 0 <= m <= 59 and 0 <= s <= 59:
                    hour, minute, second = h, m, s

    try:
        dt = datetime(year, month, day, hour, minute, second)
    except ValueError:
        return None
    return dt if is_valid_year(dt.year, min_year, max_year) else None


def _extract_iso_bmff_date(
    file_path: str,
    min_year: int,
    max_year: int | None,
) -> datetime | None:
    """Extract QuickTime creationdate (timezone-aware) or mvhd creation_time from MP4/MOV/M4V/3GP."""
    file_size = os.path.getsize(file_path)
    with open(file_path, "rb") as handle:
        qt_iso, mvhd_utc = _scan_mp4_boxes(handle, 0, file_size, depth=0)

    if qt_iso is not None:
        dt = _parse_iso_datetime(qt_iso, min_year, max_year)
        if dt is not None:
            return dt

    if mvhd_utc is not None:
        local_dt = mvhd_utc.astimezone().replace(tzinfo=None)
        if is_valid_year(local_dt.year, min_year, max_year):
            return local_dt
    return None


def _scan_mp4_boxes(
    handle,
    start: int,
    end: int,
    depth: int,
) -> tuple[str | None, datetime | None]:
    if depth > 5:
        return None, None

    found_iso: str | None = None
    found_mvhd: datetime | None = None
    pos = start

    while pos + 8 <= end:
        handle.seek(pos)
        header = handle.read(8)
        if len(header) < 8:
            break
        box_size, box_type = struct.unpack(">I4s", header)
        header_len = 8

        if box_size == 1:
            ext_size_raw = handle.read(8)
            if len(ext_size_raw) < 8:
                break
            box_size = struct.unpack(">Q", ext_size_raw)[0]
            header_len = 16
        elif box_size == 0:
            box_size = end - pos

        if box_size < header_len:
            break

        box_end = min(pos + box_size, end)

        if box_type == b"moov":
            sub_iso, sub_mvhd = _scan_mp4_boxes(handle, pos + header_len, box_end, depth + 1)
            found_iso = found_iso or sub_iso
            found_mvhd = found_mvhd or sub_mvhd
        elif box_type in (b"udta", b"meta") and found_iso is None:
            payload_len = min(box_end - (pos + header_len), 131072)
            if payload_len > 0:
                chunk = handle.read(payload_len)
                if b"creationdate" in chunk or b"\xa9day" in chunk:
                    m = _QT_CREATION_ISO_RE.search(chunk)
                    if m:
                        found_iso = m.group(1).decode("ascii", errors="ignore")
        elif box_type == b"mvhd" and found_mvhd is None:
            version_flags = handle.read(4)
            if len(version_flags) == 4:
                version = version_flags[0]
                seconds = 0
                if version == 0:
                    raw_time = handle.read(4)
                    if len(raw_time) == 4:
                        seconds = struct.unpack(">I", raw_time)[0]
                elif version == 1:
                    raw_time = handle.read(8)
                    if len(raw_time) == 8:
                        seconds = struct.unpack(">Q", raw_time)[0]
                if seconds > 0:
                    try:
                        found_mvhd = _QUICKTIME_EPOCH + timedelta(seconds=seconds)
                    except OverflowError:
                        found_mvhd = None

        if found_iso is not None and found_mvhd is not None:
            break
        pos += box_size

    return found_iso, found_mvhd


def _extract_avi_date(
    file_path: str,
    min_year: int,
    max_year: int | None,
) -> datetime | None:
    """Extract creation date from RIFF/AVI IDIT or LIST/INFO ICRD chunks."""
    with open(file_path, "rb") as handle:
        head = handle.read(262144)

    if len(head) < 12 or head[0:4] != b"RIFF" or head[8:12] != b"AVI ":
        return None

    for tag in (b"IDIT", b"ICRD"):
        pos = head.find(tag)
        if pos == -1 or pos + 8 > len(head):
            continue
        chunk_len = struct.unpack("<I", head[pos + 4 : pos + 8])[0]
        if chunk_len == 0 or chunk_len > 128:
            continue
        raw = head[pos + 8 : pos + 8 + chunk_len].decode("ascii", errors="ignore").strip("\x00 \r\n")
        if not raw:
            continue
        for fmt in _AVI_DATE_FORMATS:
            try:
                dt = datetime.strptime(raw, fmt)
                if is_valid_year(dt.year, min_year, max_year):
                    return dt
            except ValueError:
                continue
        dt_iso = _parse_iso_datetime(raw, min_year, max_year)
        if dt_iso is not None:
            return dt_iso
    return None


def _extract_asf_date(
    file_path: str,
    min_year: int,
    max_year: int | None,
) -> datetime | None:
    """Extract Creation Date (Windows FILETIME) from ASF/WMV File Properties Object."""
    with open(file_path, "rb") as handle:
        header_prefix = handle.read(30)
        if len(header_prefix) < 30 or header_prefix[:16] != _ASF_HEADER_GUID:
            return None
        header_size = struct.unpack("<Q", header_prefix[16:24])[0]
        obj_count = struct.unpack("<I", header_prefix[24:28])[0]
        pos = 30
        end = min(header_size, os.path.getsize(file_path))

        for _ in range(min(obj_count, 256)):
            if pos + 24 > end:
                break
            handle.seek(pos)
            sub_hdr = handle.read(24)
            if len(sub_hdr) < 24:
                break
            guid = sub_hdr[:16]
            obj_size = struct.unpack("<Q", sub_hdr[16:24])[0]
            if obj_size < 24:
                break
            if guid == _ASF_FILE_PROPS_GUID and obj_size >= 56:
                # Skip File ID (16) + File Size (8) -> Creation Date (uint64 FILETIME)
                handle.seek(pos + 48)
                raw_ft = handle.read(8)
                if len(raw_ft) == 8:
                    ticks = struct.unpack("<Q", raw_ft)[0]
                    if ticks > 0:
                        utc_dt = _FILETIME_EPOCH + timedelta(microseconds=ticks / 10)
                        local_dt = utc_dt.astimezone().replace(tzinfo=None)
                        if is_valid_year(local_dt.year, min_year, max_year):
                            return local_dt
                return None
            pos += obj_size
    return None


def _read_ebml_vint(data: bytes, offset: int, *, keep_marker: bool) -> tuple[int, int] | None:
    if offset >= len(data):
        return None
    first = data[offset]
    if first == 0:
        return None
    length = 1
    mask = 0x80
    while length <= 8 and not (first & mask):
        mask >>= 1
        length += 1
    if length > 8 or offset + length > len(data):
        return None
    value = first if keep_marker else (first & ~mask)
    for i in range(1, length):
        value = (value << 8) | data[offset + i]
    return value, offset + length


def _extract_matroska_date(
    file_path: str,
    min_year: int,
    max_year: int | None,
) -> datetime | None:
    """Extract DateUTC (int64 ns since 2001-01-01 UTC) from MKV/WebM Segment -> Info."""
    with open(file_path, "rb") as handle:
        data = handle.read(262144)

    if len(data) < 4 or data[:4] != b"\x1a\x45\xdf\xa3":
        return None

    def scan_ebml(start: int, end: int, depth: int) -> datetime | None:
        if depth > 3:
            return None
        pos = start
        while pos < end:
            id_res = _read_ebml_vint(data, pos, keep_marker=True)
            if id_res is None:
                break
            elem_id, after_id = id_res
            size_res = _read_ebml_vint(data, after_id, keep_marker=False)
            if size_res is None:
                break
            elem_size, data_start = size_res
            # Handle unknown-size master elements (all 1s in VINT)
            data_end = end if elem_size > (end - data_start) else data_start + elem_size

            if elem_id in (0x18538067, 0x1549A966):  # Segment or Info
                res = scan_ebml(data_start, data_end, depth + 1)
                if res is not None:
                    return res
            elif elem_id == 0x4461 and elem_size == 8 and data_start + 8 <= end:  # DateUTC
                ns = struct.unpack(">q", data[data_start : data_start + 8])[0]
                try:
                    utc_dt = _MATROSKA_EPOCH + timedelta(microseconds=ns / 1000)
                    local_dt = utc_dt.astimezone().replace(tzinfo=None)
                    if is_valid_year(local_dt.year, min_year, max_year):
                        return local_dt
                except OverflowError:
                    return None

            if data_end <= pos:
                break
            pos = data_end
        return None

    return scan_ebml(0, len(data), 0)


def extract_video_date(
    file_path: str,
    min_year: int = DEFAULT_MIN_VALID_YEAR,
    max_year: int | None = None,
) -> datetime | None:
    """Extract embedded creation timestamp from MP4/MOV/M4V/3GP, AVI, WMV/ASF, or MKV/WebM."""
    ext = os.path.splitext(file_path)[1].lower()
    try:
        if ext in ISO_BMFF_VIDEO_EXTENSIONS:
            return _extract_iso_bmff_date(file_path, min_year, max_year)
        if ext in RIFF_AVI_EXTENSIONS:
            return _extract_avi_date(file_path, min_year, max_year)
        if ext in ASF_VIDEO_EXTENSIONS:
            return _extract_asf_date(file_path, min_year, max_year)
        if ext in MATROSKA_VIDEO_EXTENSIONS:
            return _extract_matroska_date(file_path, min_year, max_year)
    except (OSError, OverflowError, ValueError, struct.error) as exc:
        logger.debug("Failed reading video metadata from %s: %s", file_path, exc)
    return None


def extract_sidecar_date(
    file_path: str,
    min_year: int = DEFAULT_MIN_VALID_YEAR,
    max_year: int | None = None,
) -> datetime | None:
    """Extract capture timestamp from sibling sidecar files (.thm, .xmp, Google Takeout .json)."""
    stem, _ext = os.path.splitext(file_path)

    # 1. Camera video thumbnail sidecar (.thm / .THM) containing full JPEG EXIF
    for thm_ext in (".thm", ".THM"):
        thm_path = stem + thm_ext
        if os.path.isfile(thm_path):
            dt = extract_exif_date(thm_path, min_year=min_year, max_year=max_year)
            if dt is not None:
                return dt

    # 2. XMP sidecar (photo.jpg.xmp or photo.xmp)
    for xmp_path in (f"{file_path}.xmp", f"{file_path}.XMP", f"{stem}.xmp", f"{stem}.XMP"):
        if os.path.isfile(xmp_path):
            dt = extract_xmp_date(xmp_path, min_year=min_year, max_year=max_year)
            if dt is not None:
                return dt

    # 3. Google Takeout JSON sidecar
    for json_path in (
        f"{file_path}.json",
        f"{file_path}.supplemental-metadata.json",
        f"{stem}.json",
    ):
        if os.path.isfile(json_path):
            dt = _parse_takeout_json(json_path, min_year, max_year)
            if dt is not None:
                return dt

    return None


def _parse_takeout_json(
    json_path: str,
    min_year: int,
    max_year: int | None,
) -> datetime | None:
    try:
        with open(json_path, encoding="utf-8") as handle:
            payload = json.load(handle)
        if not isinstance(payload, dict):
            return None
        for key in ("photoTakenTime", "creationTime"):
            entry = payload.get(key)
            if not isinstance(entry, dict):
                continue
            ts_raw = entry.get("timestamp")
            if ts_raw is None:
                continue
            ts = int(str(ts_raw))
            if ts <= 0:
                continue
            dt = datetime.fromtimestamp(ts)
            if is_valid_year(dt.year, min_year, max_year):
                return dt
    except (OSError, ValueError, TypeError, OverflowError) as exc:
        logger.debug("Failed reading JSON sidecar %s: %s", json_path, exc)
    return None


def extract_date_from_filename(
    filename: str,
    min_year: int = DEFAULT_MIN_VALID_YEAR,
    max_year: int | None = None,
) -> datetime | None:
    """Extract a valid datetime from common camera, phone, screenshot, and chat filenames."""
    stem = os.path.splitext(os.path.basename(filename))[0]
    for pattern in FILENAME_DATE_PATTERNS:
        match = pattern.search(stem)
        if not match:
            continue
        groups = match.groups()
        try:
            year, month, day = int(groups[0]), int(groups[1]), int(groups[2])
            hour, minute, second = 0, 0, 0
            if len(groups) == 6:
                hour, minute, second = int(groups[3]), int(groups[4]), int(groups[5])
            dt = datetime(year, month, day, hour, minute, second)
            if is_valid_year(dt.year, min_year, max_year):
                return dt
        except ValueError:
            continue
    return None


def _extract_self_provenance(
    filename: str,
    min_year: int,
    max_year: int | None,
) -> MetadataResult | None:
    """Preserve _FMOD / _FCRE provenance when re-scanning files already named by Photo Sorter."""
    stem = os.path.splitext(os.path.basename(filename))[0]
    match = _SELF_PROVENANCE_PATTERN.search(stem)
    if not match:
        return None
    try:
        dt = datetime(
            int(match.group(1)),
            int(match.group(2)),
            int(match.group(3)),
            int(match.group(4)),
            int(match.group(5)),
            int(match.group(6)),
        )
    except ValueError:
        return None
    if not is_valid_year(dt.year, min_year, max_year):
        return None
    source = DateSource.MODIFIED if match.group(7) == "FMOD" else DateSource.CREATED
    return MetadataResult(dt=dt, source=source)


def extract_filesystem_date(
    file_path: str,
    min_year: int = DEFAULT_MIN_VALID_YEAR,
    max_year: int | None = None,
) -> MetadataResult:
    """Return the earliest valid timestamp between mtime and ctime."""
    dt_mtime: datetime | None = None
    dt_ctime: datetime | None = None

    try:
        candidate = datetime.fromtimestamp(os.path.getmtime(file_path))
        if is_valid_year(candidate.year, min_year, max_year):
            dt_mtime = candidate
    except OSError as exc:
        logger.debug("Failed reading mtime for %s: %s", file_path, exc)

    try:
        candidate = datetime.fromtimestamp(os.path.getctime(file_path))
        if is_valid_year(candidate.year, min_year, max_year):
            dt_ctime = candidate
    except OSError as exc:
        logger.debug("Failed reading ctime for %s: %s", file_path, exc)

    if dt_mtime and dt_ctime:
        if dt_mtime <= dt_ctime:
            return MetadataResult(dt=dt_mtime, source=DateSource.MODIFIED)
        return MetadataResult(dt=dt_ctime, source=DateSource.CREATED)
    if dt_mtime:
        return MetadataResult(dt=dt_mtime, source=DateSource.MODIFIED)
    if dt_ctime:
        return MetadataResult(dt=dt_ctime, source=DateSource.CREATED)
    return MetadataResult(dt=None, source=DateSource.UNKNOWN)


def _detect_suspicious_date(
    dt: datetime | None,
    source: DateSource,
    has_zero_exif: bool,
) -> str | None:
    """Detect unreliable timestamps (zeroed camera EXIF, reset clocks, or future dates)."""
    if has_zero_exif and source in (
        DateSource.FILENAME,
        DateSource.MODIFIED,
        DateSource.CREATED,
        DateSource.UNKNOWN,
    ):
        return "Zeroed EXIF date (camera clock not set)"

    if dt is None:
        return "No valid date detected"

    if dt > datetime.now() + timedelta(days=1):
        return "Date is in the future relative to system clock"

    if source in (DateSource.MODIFIED, DateSource.CREATED):
        if (dt.year, dt.month, dt.day) in ((1970, 1, 1), (1980, 1, 1), (2000, 1, 1)):
            return f"Typical camera reset date ({dt.strftime('%Y-%m-%d')})"
        if dt.month == 1 and dt.day == 1 and dt.hour == 0 and dt.minute < 30:
            return "Possible reset camera clock (Jan 1 00:xx)"

    return None


def analyze_metadata(
    file_path: str,
    min_year: int = DEFAULT_MIN_VALID_YEAR,
    max_year: int | None = None,
) -> MetadataResult:
    """Determine a media file's timestamp using full pure-Python metadata layers.

    Order:
        1. Image EXIF (DateTimeOriginal > DateTimeDigitized > DateTime)
        2. Video container metadata (QuickTime ISO / mvhd, RIFF/AVI IDIT/ICRD, ASF/WMV, MKV/WebM)
        3. Embedded XMP packet
        4. Embedded IPTC (2:55 Date Created + 2:60 Time Created)
        5. PNG text chunks (Creation Time / date:create)
        6. EXIF GPS timestamp (GPSDateStamp + GPSTimeStamp)
        7. Sibling sidecar files (.thm, .xmp, Google Takeout .json)
        8. Photo Sorter self-provenance (_FMOD/_FCRE) & filename regex patterns (_FNOM)
        9. Earliest valid OS timestamp (_FMOD / _FCRE)
       10. Unknown
    """
    ext = os.path.splitext(file_path)[1].lower()
    has_zero_exif = False
    png_dt: datetime | None = None
    gps_dt: datetime | None = None

    # Layer 1 & 2: Primary native metadata
    if ext in SUPPORTED_VIDEO_EXTENSIONS:
        dt_video = extract_video_date(file_path, min_year=min_year, max_year=max_year)
        if dt_video is not None:
            return MetadataResult(
                dt=dt_video,
                source=DateSource.VIDEO_META,
                warning=_detect_suspicious_date(dt_video, DateSource.VIDEO_META, False),
            )
    else:
        exif_dt, png_dt, gps_dt, has_zero_exif = _inspect_image_with_pillow(
            file_path, min_year, max_year
        )
        if exif_dt is not None:
            return MetadataResult(
                dt=exif_dt,
                source=DateSource.EXIF,
                warning=_detect_suspicious_date(exif_dt, DateSource.EXIF, False),
            )

    # Layers 3 & 4: Embedded XMP and IPTC (single bounded head+tail read)
    blob: bytes | None = None
    try:
        blob = _read_head_and_tail(file_path)
    except OSError:
        blob = None

    if blob is not None:
        dt_xmp = extract_xmp_date(file_path, min_year=min_year, max_year=max_year, blob=blob)
        if dt_xmp is not None:
            return MetadataResult(
                dt=dt_xmp,
                source=DateSource.XMP,
                warning=_detect_suspicious_date(dt_xmp, DateSource.XMP, False),
            )

        dt_iptc = extract_iptc_date(file_path, min_year=min_year, max_year=max_year, blob=blob)
        if dt_iptc is not None:
            return MetadataResult(
                dt=dt_iptc,
                source=DateSource.IPTC,
                warning=_detect_suspicious_date(dt_iptc, DateSource.IPTC, False),
            )

    # Layer 5: PNG text metadata
    if png_dt is not None:
        return MetadataResult(
            dt=png_dt,
            source=DateSource.PNG_META,
            warning=_detect_suspicious_date(png_dt, DateSource.PNG_META, False),
        )

    # Layer 6: EXIF GPS timestamp
    if gps_dt is not None:
        return MetadataResult(
            dt=gps_dt,
            source=DateSource.GPS,
            warning=_detect_suspicious_date(gps_dt, DateSource.GPS, False),
        )

    # Layer 7: Sidecar files (.thm, .xmp, Google Takeout .json)
    dt_sidecar = extract_sidecar_date(file_path, min_year=min_year, max_year=max_year)
    if dt_sidecar is not None:
        return MetadataResult(
            dt=dt_sidecar,
            source=DateSource.SIDECAR,
            warning=_detect_suspicious_date(dt_sidecar, DateSource.SIDECAR, False),
        )

    # Layer 8: Filename provenance & patterns
    basename = os.path.basename(file_path)
    self_provenance = _extract_self_provenance(basename, min_year=min_year, max_year=max_year)
    if self_provenance is not None:
        return MetadataResult(
            dt=self_provenance.dt,
            source=self_provenance.source,
            warning=_detect_suspicious_date(
                self_provenance.dt, self_provenance.source, has_zero_exif
            ),
        )

    dt_name = extract_date_from_filename(basename, min_year=min_year, max_year=max_year)
    if dt_name is not None:
        return MetadataResult(
            dt=dt_name,
            source=DateSource.FILENAME,
            warning=_detect_suspicious_date(dt_name, DateSource.FILENAME, has_zero_exif),
        )

    # Layer 9 & 10: Filesystem timestamps or Unknown
    fs_res = extract_filesystem_date(file_path, min_year=min_year, max_year=max_year)
    return MetadataResult(
        dt=fs_res.dt,
        source=fs_res.source,
        warning=_detect_suspicious_date(fs_res.dt, fs_res.source, has_zero_exif),
    )
