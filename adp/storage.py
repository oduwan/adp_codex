"""Local atomic files and one process-wide/interprocess mutation queue."""
from __future__ import annotations

import hashlib
import os
import stat
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Iterator

from .config import safe_path
from .errors import ADPError

_MUTEX = threading.RLock()
_EXCLUSIVE = ContextVar("adp_canonical_locks", default=())


def require_creation_access(parent: os.stat_result) -> None:
    """Creation needs write and search on the nearest existing owned directory."""
    if parent.st_mode & 0o300 != 0o300:
        raise PermissionError("The owning account cannot create entries in this directory")


def mkdir_private(path: Path, *, parents=False, exist_ok=False):
    """Set exact private mode only on directories this call actually creates.

    mkdir's mode does not suppress inherited setgid; parents=True also applies
    no explicit mode to intermediate directories. Existing paths are left for
    their original caller's validation, never repaired here.
    """
    safe_path(path)
    try:
        path.mkdir(mode=0o700)
    except FileNotFoundError:
        if not parents:
            raise
        mkdir_private(path.parent, parents=True, exist_ok=True)
        return mkdir_private(path, exist_ok=exist_ok)
    except FileExistsError:
        if not exist_ok or not path.is_dir():
            raise
        return
    created = path.lstat()
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        actual = os.fstat(descriptor)
        if (actual.st_dev, actual.st_ino) != (created.st_dev, created.st_ino) or actual.st_uid != os.getuid():
            raise ADPError("New private directory changed during creation")
        os.fchmod(descriptor, 0o700)
        if stat.S_IMODE(os.fstat(descriptor).st_mode) != 0o700:
            raise ADPError("New private directory permissions are unavailable")
    finally:
        os.close(descriptor)


def lock_held(directory):
    return lock_identity(directory) is not None


def setup_lock_info(directory: Path, *, will_open: bool = True) -> os.stat_result | None:
    """Check compatibility with observing/locked without creating, opening or acquiring a lock."""
    try:
        info = (directory / "lock").lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise ADPError("Canonical lock is not a regular file")
    if info.st_uid != os.getuid():
        raise ADPError("Use an owned setup lock")
    if will_open and info.st_mode & 0o600 != 0o600:
        raise ADPError("Setup lock requires owner read and write permissions")
    return info


def lock_identity(directory):
    for path, pid, thread, identity in _EXCLUSIVE.get():
        if identity["active"] and (path, pid, thread) == (directory, os.getpid(), threading.get_ident()):
            return identity
    return None


@contextmanager
def observing(directory):
    """Read-only, nonblocking participation in the existing canonical lock."""
    try:
        import fcntl
    except ImportError as exc:
        raise ADPError("This platform requires POSIX flock for coherent memory observations") from exc
    if lock_held(directory):
        yield True
        return
    path = safe_path(directory / "lock")
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    except FileNotFoundError:
        yield True  # Uninitialized memory has no writer lock yet.
        return
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ADPError("Canonical lock is not a regular file")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def temporary_slot(path: Path) -> Path:
    """One bounded scratch slot per destination; callers hold the memory lock."""
    return path.parent / (".adp-tmp-" + hashlib.sha256(path.name.encode()).hexdigest())


def interrupted_slot(path: Path, limit: int) -> Path | None:
    temporary = safe_path(temporary_slot(path))
    if not temporary.exists():
        return None
    info = temporary.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
        raise ADPError("Unsafe interrupted atomic-write slot")
    return temporary


def clear_slot(path: Path, limit: int) -> bool:
    temporary = interrupted_slot(path, limit)
    if temporary is None:
        return False
    temporary.unlink()
    sync_directory(temporary.parent)
    return True


def atomic(path: Path, raw: bytes, *, replace: bool = True) -> None:
    safe_path(path)
    safe_path(path.parent)
    temporary = safe_path(temporary_slot(path))
    # The slot is ADP-owned scratch; unlink rather than truncate an old inode.
    clear_slot(path, 65 * 65536)
    fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            os.replace(temporary, path)
        else:
            # Atomic no-replace delivery: a duplicate never changes the first file.
            os.link(temporary, path)
        sync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def locked(directory: Path) -> Iterator[None]:
    # Fail closed where advisory file locking is unavailable; never guess a stale
    # PID or remove another process's lock. The OS releases flock after a crash.
    try:
        import fcntl
    except ImportError as exc:
        raise ADPError("This platform requires POSIX flock for serialized memory writes") from exc
    if lock_held(directory):
        yield
        return
    with _MUTEX:
        safe_path(directory)
        mkdir_private(directory, parents=True, exist_ok=True)
        path = safe_path(directory / "lock")
        descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        identity = {"active": True}
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise ADPError("Canonical lock is not a regular file")
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            token = _EXCLUSIVE.set((*_EXCLUSIVE.get(), (directory, os.getpid(), threading.get_ident(), identity)))
            try:
                yield
            finally:
                identity["active"] = False
                _EXCLUSIVE.reset(token)
        finally:
            identity["active"] = False
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)
