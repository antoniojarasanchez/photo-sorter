"""Fast file hashing and size-indexed duplicate lookup cache."""

from __future__ import annotations

import hashlib
import logging
import os
from dataclasses import dataclass

logger = logging.getLogger(__name__)


def norm_path(path: str) -> str:
    """Return a canonical, OS-case-normalized absolute path."""
    return os.path.normcase(os.path.abspath(path))


def get_file_hash(file_path: str, chunk_size: int = 65536) -> str | None:
    """Compute the MD5 hex digest of a file, returning None on I/O error."""
    if not os.path.isfile(file_path):
        return None
    digest = hashlib.md5()
    try:
        with open(file_path, "rb") as handle:
            while chunk := handle.read(chunk_size):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError as exc:
        logger.warning("Could not hash %s: %s", file_path, exc)
        return None


@dataclass
class _CachedEntry:
    path: str
    normalized_path: str
    file_hash: str | None = None


class DuplicateCache:
    """Lazy size-first, MD5-second duplicate detector scoped per destination folder."""

    def __init__(self) -> None:
        self._folders: dict[str, dict[int, list[_CachedEntry]]] = {}

    def _ensure_folder_indexed(self, folder_path: str) -> dict[int, list[_CachedEntry]]:
        key = norm_path(folder_path)
        if key in self._folders:
            return self._folders[key]

        size_index: dict[int, list[_CachedEntry]] = {}
        if os.path.isdir(folder_path):
            try:
                with os.scandir(folder_path) as entries:
                    for entry in entries:
                        try:
                            if not entry.is_file(follow_symlinks=False):
                                continue
                            size = entry.stat(follow_symlinks=False).st_size
                            size_index.setdefault(size, []).append(
                                _CachedEntry(
                                    path=entry.path,
                                    normalized_path=norm_path(entry.path),
                                )
                            )
                        except OSError as exc:
                            logger.debug("Failed reading entry %s: %s", entry.path, exc)
            except OSError as exc:
                logger.warning("Could not index target folder %s: %s", folder_path, exc)

        self._folders[key] = size_index
        return size_index

    def find_duplicate(self, folder_path: str, src_path: str) -> tuple[str | None, int, str | None]:
        """Check if src_path duplicates any file already in or planned for folder_path.

        Returns:
            (duplicate_of_path_or_None, src_size, computed_src_hash_or_None)
        """
        try:
            src_size = os.path.getsize(src_path)
        except OSError as exc:
            logger.warning("Could not read file size for %s: %s", src_path, exc)
            return None, -1, None

        size_index = self._ensure_folder_indexed(folder_path)
        candidates = size_index.get(src_size)
        if not candidates:
            return None, src_size, None

        src_norm = norm_path(src_path)
        src_hash: str | None = None

        for candidate in candidates:
            if candidate.normalized_path == src_norm:
                continue

            if candidate.file_hash is None:
                candidate.file_hash = get_file_hash(candidate.path)
            if candidate.file_hash is None:
                continue

            if src_hash is None:
                src_hash = get_file_hash(src_path)
            if src_hash is None:
                return None, src_size, None

            if src_hash == candidate.file_hash:
                return candidate.path, src_size, src_hash

        return None, src_size, src_hash

    def register(
        self,
        folder_path: str,
        file_path: str,
        file_size: int,
        file_hash: str | None = None,
    ) -> None:
        """Register a planned file in folder_path so later batch items can detect duplicates."""
        if file_size < 0:
            return
        size_index = self._ensure_folder_indexed(folder_path)
        norm = norm_path(file_path)
        bucket = size_index.setdefault(file_size, [])
        if any(entry.normalized_path == norm for entry in bucket):
            return
        bucket.append(_CachedEntry(path=file_path, normalized_path=norm, file_hash=file_hash))
