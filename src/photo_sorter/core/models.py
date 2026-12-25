"""Typed data models and enums for Photo Sorter."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum


class DepthOption(str, Enum):
    """Folder organization hierarchy depth."""

    YEAR = "year"
    YEAR_MONTH = "year_month"
    YEAR_MONTH_DAY = "year_month_day"
    ONLY_RENAME = "only_rename"


class OperationMode(str, Enum):
    """Whether files are moved or copied to their destination."""

    MOVE = "move"
    COPY = "copy"


class DateSource(str, Enum):
    """Source used to determine a media file's timestamp."""

    EXIF = "exif"
    XMP = "xmp"
    IPTC = "iptc"
    PNG_META = "png_meta"
    GPS = "gps"
    VIDEO_META = "video_meta"
    SIDECAR = "sidecar"
    FILENAME = "filename"
    MODIFIED = "modified"
    CREATED = "created"
    UNKNOWN = "unknown"

    @property
    def filename_suffix(self) -> str:
        """Suffix appended to the renamed filename to preserve provenance."""
        suffix_map = {
            DateSource.EXIF: "",
            DateSource.XMP: "",
            DateSource.IPTC: "",
            DateSource.PNG_META: "",
            DateSource.GPS: "_GPS",
            DateSource.VIDEO_META: "",
            DateSource.SIDECAR: "",
            DateSource.FILENAME: "_FNOM",
            DateSource.MODIFIED: "_FMOD",
            DateSource.CREATED: "_FCRE",
            DateSource.UNKNOWN: "",
        }
        return suffix_map[self]

    @property
    def label(self) -> str:
        """Human-readable label for UI/CLI reporting."""
        label_map = {
            DateSource.EXIF: "EXIF",
            DateSource.XMP: "XMP",
            DateSource.IPTC: "IPTC",
            DateSource.PNG_META: "PNG",
            DateSource.GPS: "GPS",
            DateSource.VIDEO_META: "VIDEO",
            DateSource.SIDECAR: "SIDECAR",
            DateSource.FILENAME: "FILENAME",
            DateSource.MODIFIED: "MODIFIED",
            DateSource.CREATED: "CREATED",
            DateSource.UNKNOWN: "UNKNOWN",
        }
        return label_map[self]


class OperationStatus(str, Enum):
    """Planned status for a scanned file."""

    READY = "ready"
    DUPLICATE = "duplicate"
    ALREADY_ORGANIZED = "already_organized"


@dataclass(frozen=True)
class MetadataResult:
    """Extracted timestamp, provenance, and optional reliability warning for a file."""

    dt: datetime | None
    source: DateSource
    warning: str | None = None

    @property
    def suffix(self) -> str:
        return self.source.filename_suffix

    @property
    def has_warning(self) -> bool:
        return self.warning is not None


@dataclass(frozen=True)
class ScanOptions:
    """Configuration for scanning and planning file operations."""

    source_dir: str
    target_dir: str | None = None
    depth: DepthOption = DepthOption.YEAR_MONTH_DAY
    mode: OperationMode = OperationMode.MOVE
    min_valid_year: int = 1970
    max_valid_year: int | None = None


@dataclass
class FileOperation:
    """A single planned file reorganization operation."""

    original_path: str
    proposed_full_path: str
    display_folder_rel: str
    display_filename: str
    status: OperationStatus
    date_source: DateSource
    extracted_date: datetime | None = None
    duplicate_of: str | None = None
    warning: str | None = None

    @property
    def is_duplicate(self) -> bool:
        return self.status == OperationStatus.DUPLICATE

    @property
    def is_already_organized(self) -> bool:
        return self.status == OperationStatus.ALREADY_ORGANIZED

    @property
    def has_warning(self) -> bool:
        return self.warning is not None

    @property
    def selected_by_default(self) -> bool:
        return self.status == OperationStatus.READY


@dataclass(frozen=True)
class OperationError:
    """Structured error captured during execution."""

    source_path: str
    target_path: str
    message: str


@dataclass
class ExecutionResult:
    """Summary of an execution batch."""

    total_requested: int
    succeeded: int
    skipped: int
    errors: list[OperationError] = field(default_factory=list)
    removed_empty_dirs: int = 0
    cancelled: bool = False
