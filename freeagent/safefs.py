"""Openat-based file access for the local workspace.

Every operation is relative to a directory descriptor opened with
``O_NOFOLLOW``: a symlink is never followed, and a path swapped between the
check and the read fails instead of leaking the target. This is the single
mechanism shared by the git tools, verification checks, cloud sync and the
file API.
"""

from __future__ import annotations

import os
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

MAX_FILE_BYTES = 100 * 1024 * 1024

FILE = "file"
DIR = "dir"
SYMLINK = "symlink"
OTHER = "other"
MISSING = "missing"

SYMLINK_MODE = "120000"


class SafePathError(RuntimeError):
    """A path leaves the root, or is not a plain file."""


def safe_parts(path: str) -> list[str]:
    """Split a relative path, refusing absolute paths and traversal."""
    if not isinstance(path, str) or not path or path.startswith("/") or "\x00" in path:
        raise SafePathError("not a relative path")
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise SafePathError("unsafe path component")
    if parts[0] == ".git":
        raise SafePathError(".git is not project content")
    return parts


def _kind(info: os.stat_result) -> str:
    if stat.S_ISLNK(info.st_mode):
        return SYMLINK
    if stat.S_ISREG(info.st_mode):
        return FILE
    if stat.S_ISDIR(info.st_mode):
        return DIR
    return OTHER


@dataclass(frozen=True)
class Entry:
    path: str
    kind: str
    size: int = 0

    @property
    def name(self) -> str:
        return self.path.rsplit("/", 1)[-1]


def _read_fd(fd: int, max_bytes: int) -> bytes:
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):
        raise SafePathError("not a regular file")
    if info.st_size > max_bytes:
        raise SafePathError(f"larger than {max_bytes} bytes")
    chunks: list[bytes] = []
    while chunk := os.read(fd, 1 << 20):
        chunks.append(chunk)
    return b"".join(chunks)


class SafeRoot:
    """A directory whose contents are read without ever following a symlink."""

    def __init__(self, root: str | Path) -> None:
        self.path = Path(root).resolve()
        self._fd = os.open(self.path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        self._closed = False

    def __enter__(self) -> "SafeRoot":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        if not self._closed:
            os.close(self._fd)
            self._closed = True

    # -- descriptor walk --------------------------------------------------

    def _open_dir(self, parts: list[str]) -> int:
        fd = os.dup(self._fd)
        try:
            for part in parts:
                child = os.open(
                    part,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                    dir_fd=fd,
                )
                os.close(fd)
                fd = child
            return fd
        except FileNotFoundError:
            os.close(fd)
            raise
        except OSError as exc:
            os.close(fd)
            raise SafePathError(exc.strerror or str(exc)) from None

    @contextmanager
    def _parent(self, parts: list[str]) -> Iterator[tuple[int, str]]:
        fd = self._open_dir(parts[:-1])
        try:
            yield fd, parts[-1]
        finally:
            os.close(fd)

    # -- queries ----------------------------------------------------------

    def kind(self, rel: str) -> str:
        parts = safe_parts(rel)
        try:
            with self._parent(parts) as (fd, name):
                return _kind(os.lstat(name, dir_fd=fd))
        except FileNotFoundError:
            return MISSING

    def lstat(self, rel: str) -> os.stat_result:
        parts = safe_parts(rel)
        with self._parent(parts) as (fd, name):
            return os.lstat(name, dir_fd=fd)

    def readlink(self, rel: str) -> str:
        parts = safe_parts(rel)
        with self._parent(parts) as (fd, name):
            return os.readlink(name, dir_fd=fd)

    def list_dir(self, rel: str = "") -> list[Entry]:
        parts = safe_parts(rel) if rel else []
        fd = self._open_dir(parts)
        try:
            entries: list[Entry] = []
            with os.scandir(fd) as iterator:
                for item in iterator:
                    info = item.stat(follow_symlinks=False)
                    kind = _kind(info)
                    entries.append(Entry(item.name, kind, info.st_size if kind == FILE else 0))
        finally:
            os.close(fd)
        return sorted(entries, key=lambda entry: (entry.kind != DIR, entry.name.lower()))

    def walk(
        self,
        rel: str = "",
        *,
        max_depth: int | None = None,
        skip_dirs: frozenset[str] = frozenset(),
    ) -> Iterator[Entry]:
        parts = safe_parts(rel) if rel else []
        yield from self._walk(parts, "", 0, max_depth, skip_dirs)

    def _walk(
        self,
        parts: list[str],
        prefix: str,
        depth: int,
        max_depth: int | None,
        skip_dirs: frozenset[str],
    ) -> Iterator[Entry]:
        if max_depth is not None and depth >= max_depth:
            return
        try:
            entries = self.list_dir("/".join(parts))
        except (SafePathError, OSError):
            return
        for entry in entries:
            path = f"{prefix}{entry.name}"
            yield Entry(path, entry.kind, entry.size)
            if entry.kind == DIR and entry.name not in skip_dirs:
                yield from self._walk([*parts, entry.name], f"{path}/", depth + 1, max_depth, skip_dirs)

    # -- writes -----------------------------------------------------------

    def mkdir(self, rel: str, *, mode: int = 0o755) -> None:
        """Create ``rel`` and its parents without following any symlink."""
        parts = safe_parts(rel)
        fd = os.dup(self._fd)
        try:
            for part in parts:
                try:
                    os.mkdir(part, mode=mode, dir_fd=fd)
                except FileExistsError:
                    pass
                child = os.open(
                    part,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                    dir_fd=fd,
                )
                os.close(fd)
                fd = child
        except OSError as exc:
            raise SafePathError(exc.strerror or str(exc)) from None
        finally:
            os.close(fd)

    def write_bytes(self, rel: str, data: bytes, *, mode: int = 0o644) -> int:
        """Write a regular file under the root; refuses symlinks at every step."""
        parts = safe_parts(rel)
        try:
            with self._parent(parts) as (fd, name):
                file_fd = os.open(
                    name,
                    os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC,
                    mode,
                    dir_fd=fd,
                )
                try:
                    if not stat.S_ISREG(os.fstat(file_fd).st_mode):
                        raise SafePathError("not a regular file")
                    os.fchmod(file_fd, mode)
                    view = memoryview(data)
                    while view:
                        view = view[os.write(file_fd, view) :]
                finally:
                    os.close(file_fd)
        except OSError as exc:
            raise SafePathError(exc.strerror or str(exc)) from None
        return len(data)

    # -- reads ------------------------------------------------------------

    def read_bytes(self, rel: str, *, max_bytes: int = MAX_FILE_BYTES) -> bytes:
        parts = safe_parts(rel)
        try:
            with self._parent(parts) as (fd, name):
                info = os.lstat(name, dir_fd=fd)
                if stat.S_ISLNK(info.st_mode):
                    raise SafePathError("is a symlink")
                if not stat.S_ISREG(info.st_mode):
                    raise SafePathError("not a regular file")
                file_fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
                try:
                    return _read_fd(file_fd, max_bytes)
                finally:
                    os.close(file_fd)
        except OSError as exc:
            raise SafePathError(exc.strerror or str(exc)) from None

    def read_prefix(self, rel: str, length: int = 8192) -> bytes:
        """Read the first ``length`` bytes of a regular file, without symlinks."""
        parts = safe_parts(rel)
        try:
            with self._parent(parts) as (fd, name):
                info = os.lstat(name, dir_fd=fd)
                if stat.S_ISLNK(info.st_mode):
                    raise SafePathError("is a symlink")
                if not stat.S_ISREG(info.st_mode):
                    raise SafePathError("not a regular file")
                file_fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
                try:
                    return os.read(file_fd, max(0, int(length)))
                finally:
                    os.close(file_fd)
        except OSError as exc:
            raise SafePathError(exc.strerror or str(exc)) from None

    def read_entry(self, rel: str, mode: str | None = None) -> tuple[str, bytes]:
        """Return ``(git_mode, blob)``; symlinks keep their target text."""
        parts = safe_parts(rel)
        try:
            with self._parent(parts) as (fd, name):
                info = os.lstat(name, dir_fd=fd)
                if stat.S_ISLNK(info.st_mode):
                    target = os.readlink(name, dir_fd=fd)
                    return SYMLINK_MODE, target.encode("utf-8", "surrogateescape")
                if not stat.S_ISREG(info.st_mode):
                    raise SafePathError("not a regular file or symlink")
                file_fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
                try:
                    data = _read_fd(file_fd, MAX_FILE_BYTES)
                finally:
                    os.close(file_fd)
                return ("100755" if mode == "100755" else "100644"), data
        except OSError as exc:
            raise SafePathError(exc.strerror or str(exc)) from None
