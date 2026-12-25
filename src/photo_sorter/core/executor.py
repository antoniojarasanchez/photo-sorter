"""Safe file transfer execution and empty-subdirectory cleanup."""

from __future__ import annotations

import logging
import os
import shutil
import threading
from collections.abc import Callable

from photo_sorter.core.hashing import norm_path
from photo_sorter.core.models import (
    ExecutionResult,
    FileOperation,
    OperationError,
    OperationMode,
)

logger = logging.getLogger(__name__)

ExecProgressCallback = Callable[[int, int], None]


def _ensure_non_overwriting_path(dst_path: str, src_path: str) -> str:
    """Guarantee that dst_path never silently overwrites another existing file."""
    src_norm = norm_path(src_path)
    if not os.path.exists(dst_path) or norm_path(dst_path) == src_norm:
        return dst_path

    folder = os.path.dirname(dst_path)
    stem, ext = os.path.splitext(os.path.basename(dst_path))
    idx = 1
    while True:
        candidate = os.path.join(folder, f"{stem}_{idx}{ext}")
        if not os.path.exists(candidate) or norm_path(candidate) == src_norm:
            return candidate
        idx += 1


def _cleanup_empty_subdirectories(base_directory: str) -> int:
    """Remove empty subdirectories under base_directory without ever deleting base_directory."""
    removed = 0
    if not base_directory or not os.path.isdir(base_directory):
        return 0

    base_norm = norm_path(os.path.realpath(base_directory))
    for root, _dirs, _files in os.walk(base_directory, topdown=False):
        if norm_path(os.path.realpath(root)) == base_norm:
            continue
        try:
            if not os.listdir(root):
                os.rmdir(root)
                removed += 1
        except OSError as exc:
            logger.debug("Could not remove empty directory %s: %s", root, exc)
    return removed


def execute_operations(
    operations: list[FileOperation],
    mode: OperationMode = OperationMode.MOVE,
    cleanup_empty_dirs: bool = False,
    base_directory: str | None = None,
    progress_cb: ExecProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> ExecutionResult:
    """Execute planned move/copy operations safely with full error capture."""
    total = len(operations)
    succeeded = 0
    errors: list[OperationError] = []
    skipped = 0
    cancelled = False

    for idx, op in enumerate(operations):
        if cancel_event is not None and cancel_event.is_set():
            cancelled = True
            logger.info("Execution cancelled after %d of %d files.", idx, total)
            break

        src = op.original_path
        dst = op.proposed_full_path

        try:
            if not os.path.exists(src):
                raise FileNotFoundError(f"Source file not found: {src}")

            if os.path.abspath(src) == os.path.abspath(dst):
                skipped += 1
            else:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                safe_dst = _ensure_non_overwriting_path(dst, src)

                if mode == OperationMode.COPY:
                    shutil.copy2(src, safe_dst)
                else:
                    shutil.move(src, safe_dst)

                succeeded += 1
        except Exception as exc:
            logger.error("Failed processing %s -> %s: %s", src, dst, exc)
            errors.append(
                OperationError(
                    source_path=src,
                    target_path=dst,
                    message=str(exc),
                )
            )

        if progress_cb is not None:
            progress_cb(idx + 1, total)

    removed_dirs = 0
    if cleanup_empty_dirs and mode == OperationMode.MOVE and succeeded > 0 and base_directory:
        removed_dirs = _cleanup_empty_subdirectories(base_directory)

    return ExecutionResult(
        total_requested=total,
        succeeded=succeeded,
        skipped=skipped,
        errors=errors,
        removed_empty_dirs=removed_dirs,
        cancelled=cancelled,
    )
