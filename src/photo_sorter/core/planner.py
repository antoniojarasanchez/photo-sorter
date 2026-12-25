"""Directory validation, recursive media scanning, and safe operation planning."""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable

from photo_sorter.core.constants import (
    MONTHS_IN_ENGLISH,
    SUPPORTED_EXTENSIONS,
    UNKNOWN_FOLDER_NAME,
)
from photo_sorter.core.hashing import DuplicateCache, norm_path
from photo_sorter.core.metadata import analyze_metadata
from photo_sorter.core.models import (
    DepthOption,
    FileOperation,
    OperationStatus,
    ScanOptions,
)

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int, str], None]


def validate_directories(source_dir: str, target_dir: str | None) -> None:
    """Validate source and optional target directories.

    Raises:
        ValueError: If source does not exist, target equals source, or target is inside source.
    """
    if not source_dir or not os.path.isdir(source_dir):
        raise ValueError(f"Source directory does not exist or is invalid: {source_dir!r}")

    if target_dir is None:
        return

    if not target_dir.strip():
        raise ValueError("Custom target directory cannot be empty.")

    src_real = norm_path(os.path.realpath(source_dir))
    dst_real = norm_path(os.path.realpath(target_dir))

    if src_real == dst_real:
        raise ValueError(
            "Target directory cannot be identical to source directory in custom mode."
        )

    try:
        common = os.path.commonpath([src_real, dst_real])
    except ValueError:
        # Different drives on Windows; safe and non-overlapping.
        return

    if common == src_real:
        raise ValueError(
            "Target directory cannot be located inside source directory."
        )


def collect_supported_files(source_dir: str) -> list[str]:
    """Recursively collect supported media files in deterministic sorted order."""
    collected: list[str] = []
    for root, dirs, filenames in os.walk(source_dir):
        dirs.sort()
        for filename in sorted(filenames):
            ext = os.path.splitext(filename)[1].lower()
            if ext in SUPPORTED_EXTENSIONS:
                collected.append(os.path.join(root, filename))
    return collected


def _resolve_unique_path(
    target_folder: str,
    stem: str,
    extension: str,
    assigned_paths: set[str],
    source_norm: str,
) -> tuple[str, str]:
    """Return a destination path that does not collide with assigned paths or existing files."""
    filename = f"{stem}{extension}"
    candidate = os.path.join(target_folder, filename)
    collision_idx = 1

    while norm_path(candidate) in assigned_paths or (
        os.path.exists(candidate) and norm_path(candidate) != source_norm
    ):
        filename = f"{stem}_{collision_idx}{extension}"
        candidate = os.path.join(target_folder, filename)
        collision_idx += 1

    return candidate, filename


def plan_operations(
    options: ScanOptions,
    progress_cb: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> list[FileOperation]:
    """Scan source_dir and build a deterministic, non-destructive plan of file operations."""
    validate_directories(options.source_dir, options.target_dir)

    all_files = collect_supported_files(options.source_dir)
    total_files = len(all_files)
    if total_files == 0:
        return []

    source_abs = os.path.abspath(options.source_dir)
    output_base = os.path.abspath(options.target_dir) if options.target_dir else source_abs

    proposals: list[FileOperation] = []
    assigned_paths: set[str] = set()
    dup_cache = DuplicateCache()

    for idx, file_path in enumerate(all_files):
        if cancel_event is not None and cancel_event.is_set():
            logger.info("Scan cancelled at file %d of %d.", idx, total_files)
            break

        filename_only = os.path.basename(file_path)
        if progress_cb is not None and (idx % 5 == 0 or idx == total_files - 1):
            progress_cb(idx + 1, total_files, filename_only)

        meta = analyze_metadata(
            file_path,
            min_year=options.min_valid_year,
            max_year=options.max_valid_year,
        )
        source_norm = norm_path(file_path)

        if meta.dt is None:
            display_folder_rel = UNKNOWN_FOLDER_NAME
            target_folder_full = os.path.join(output_base, UNKNOWN_FOLDER_NAME)
            stem, extension = os.path.splitext(filename_only)
        else:
            dt = meta.dt
            year_str = str(dt.year)
            month_str = MONTHS_IN_ENGLISH[dt.month]
            day_str = f"{dt.day:02d}"

            if options.depth == DepthOption.YEAR:
                display_folder_rel = year_str
                target_folder_full = os.path.join(output_base, display_folder_rel)
            elif options.depth == DepthOption.YEAR_MONTH:
                display_folder_rel = os.path.join(year_str, month_str)
                target_folder_full = os.path.join(output_base, display_folder_rel)
            elif options.depth == DepthOption.YEAR_MONTH_DAY:
                display_folder_rel = os.path.join(year_str, month_str, day_str)
                target_folder_full = os.path.join(output_base, display_folder_rel)
            else:
                rel_sub = os.path.relpath(os.path.dirname(file_path), source_abs)
                if rel_sub == ".":
                    display_folder_rel = ""
                    target_folder_full = output_base
                else:
                    display_folder_rel = rel_sub
                    target_folder_full = os.path.join(output_base, rel_sub)

            stem = f"{dt.strftime('%Y_%m_%d_%H%M%S')}{meta.suffix}"
            extension = os.path.splitext(file_path)[1].lower()

        base_proposed_filename = f"{stem}{extension}"
        base_proposed_path = os.path.join(target_folder_full, base_proposed_filename)

        # 1. Check if the file is already at its exact target path (avoid spurious renames).
        if norm_path(base_proposed_path) == source_norm and norm_path(base_proposed_path) not in assigned_paths:
            assigned_paths.add(source_norm)
            try:
                src_size = os.path.getsize(file_path)
            except OSError:
                src_size = -1
            dup_cache.register(target_folder_full, file_path, src_size)
            proposals.append(
                FileOperation(
                    original_path=file_path,
                    proposed_full_path=file_path,
                    display_folder_rel=display_folder_rel,
                    display_filename=f"[ALREADY ORGANIZED] {filename_only}",
                    status=OperationStatus.ALREADY_ORGANIZED,
                    date_source=meta.source,
                    extracted_date=meta.dt,
                    warning=meta.warning,
                )
            )
            continue

        # 2. Check for byte-identical duplicates in the destination folder or earlier in this batch.
        duplicate_of, src_size, src_hash = dup_cache.find_duplicate(target_folder_full, file_path)
        if duplicate_of is not None:
            safe_path, safe_filename = _resolve_unique_path(
                target_folder_full, stem, extension, assigned_paths, source_norm
            )
            proposals.append(
                FileOperation(
                    original_path=file_path,
                    proposed_full_path=safe_path,
                    display_folder_rel=display_folder_rel,
                    display_filename=f"[DUPLICATE] {safe_filename}",
                    status=OperationStatus.DUPLICATE,
                    date_source=meta.source,
                    extracted_date=meta.dt,
                    duplicate_of=duplicate_of,
                    warning=meta.warning,
                )
            )
            continue

        # 3. Resolve genuine filename collisions only AFTER duplicate & self-path checks.
        final_path, final_filename = _resolve_unique_path(
            target_folder_full, stem, extension, assigned_paths, source_norm
        )
        assigned_paths.add(norm_path(final_path))
        dup_cache.register(target_folder_full, file_path, src_size, src_hash)

        if norm_path(final_path) == source_norm:
            proposals.append(
                FileOperation(
                    original_path=file_path,
                    proposed_full_path=file_path,
                    display_folder_rel=display_folder_rel,
                    display_filename=f"[ALREADY ORGANIZED] {filename_only}",
                    status=OperationStatus.ALREADY_ORGANIZED,
                    date_source=meta.source,
                    extracted_date=meta.dt,
                    warning=meta.warning,
                )
            )
            continue

        proposals.append(
            FileOperation(
                original_path=file_path,
                proposed_full_path=final_path,
                display_folder_rel=display_folder_rel,
                display_filename=final_filename,
                status=OperationStatus.READY,
                date_source=meta.source,
                extracted_date=meta.dt,
                warning=meta.warning,
            )
        )

    return proposals
