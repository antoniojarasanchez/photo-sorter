"""Core engine for scanning, metadata extraction, planning, and execution."""

from photo_sorter.core.constants import (
    DEFAULT_MIN_VALID_YEAR,
    MONTHS_IN_ENGLISH,
    SUPPORTED_EXTENSIONS,
    SUPPORTED_IMAGE_EXTENSIONS,
    SUPPORTED_VIDEO_EXTENSIONS,
)
from photo_sorter.core.executor import execute_operations
from photo_sorter.core.hashing import DuplicateCache, get_file_hash
from photo_sorter.core.metadata import (
    analyze_metadata,
    extract_date_from_filename,
    extract_exif_date,
    extract_iptc_date,
    extract_sidecar_date,
    extract_video_date,
    extract_xmp_date,
    is_valid_year,
)
from photo_sorter.core.models import (
    DateSource,
    DepthOption,
    ExecutionResult,
    FileOperation,
    MetadataResult,
    OperationError,
    OperationMode,
    OperationStatus,
    ScanOptions,
)
from photo_sorter.core.planner import plan_operations, validate_directories

__all__ = [
    "DEFAULT_MIN_VALID_YEAR",
    "MONTHS_IN_ENGLISH",
    "SUPPORTED_EXTENSIONS",
    "SUPPORTED_IMAGE_EXTENSIONS",
    "SUPPORTED_VIDEO_EXTENSIONS",
    "DateSource",
    "DepthOption",
    "DuplicateCache",
    "ExecutionResult",
    "FileOperation",
    "MetadataResult",
    "OperationError",
    "OperationMode",
    "OperationStatus",
    "ScanOptions",
    "analyze_metadata",
    "execute_operations",
    "extract_date_from_filename",
    "extract_exif_date",
    "extract_iptc_date",
    "extract_sidecar_date",
    "extract_video_date",
    "extract_xmp_date",
    "get_file_hash",
    "is_valid_year",
    "plan_operations",
    "validate_directories",
]
