"""Filesystem safety helpers.

Everything in sshprofile that touches a key, the SSH config, or the tool's own
state files goes through this module. It enforces the non-negotiable safety
requirements from the design spec:

- safe permissions (``600`` for files, ``700`` for directories),
- atomic writes (never leave a half-written file in place),
- timestamped backups before overwriting an existing file,
- a hard refusal to operate on private keys with loose permissions.

None of these helpers ever read or emit private key *contents* -- they deal in
paths and permission bits only.
"""

from __future__ import annotations

import os
import shutil
import stat
import tempfile
from datetime import datetime
from pathlib import Path

# Permission bits used throughout the tool.
FILE_MODE = 0o600  # rw-------
DIR_MODE = 0o700  # rwx------

# Mask for "group or world has any access". If any of these bits are set on a
# private key, ssh itself would refuse to use it -- so do we.
_GROUP_WORLD_MASK = 0o077


class UnsafePermissionsError(Exception):
    """Raised when a private key has group/world-accessible permissions."""


def ensure_dir(
    path: os.PathLike[str] | str,
    mode: int = DIR_MODE,
    chmod_existing: bool = False,
) -> Path:
    """Create ``path`` (and parents) if needed and return it as a :class:`Path`.

    By default ``mode`` is applied only when we actually create the directory; an
    already-existing directory is left untouched, so this never silently
    re-permissions a *user-owned* directory like ``~/.ssh``.

    Pass ``chmod_existing=True`` for directories the tool itself owns (e.g.
    ``~/.config/sshprofile``), where tightening to ``mode`` even if it pre-exists
    is expected rather than surprising.

    Raises :class:`NotADirectoryError` if ``path`` exists but is not a directory.
    """
    p = Path(path)
    try:
        p.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        if not p.is_dir():
            raise NotADirectoryError(f"expected a directory at {p}") from exc
        if chmod_existing:
            os.chmod(p, mode)
        return p
    os.chmod(p, mode)
    return p


def mode_bits(path: os.PathLike[str] | str) -> int:
    """Return just the permission bits of ``path`` (e.g. ``0o600``)."""
    return stat.S_IMODE(os.stat(path).st_mode)


def is_group_or_world_accessible(path: os.PathLike[str] | str) -> bool:
    """True if ``path`` grants any permission to group or others."""
    return bool(mode_bits(path) & _GROUP_WORLD_MASK)


def enforce_perms(path: os.PathLike[str] | str, mode: int) -> None:
    """Set ``path`` permissions to exactly ``mode``."""
    os.chmod(path, mode)


def require_safe_key_perms(path: os.PathLike[str] | str) -> None:
    """Refuse to proceed if a private key is group/world accessible.

    Raises :class:`FileNotFoundError` if the key is missing and
    :class:`UnsafePermissionsError` if its permissions are too open. We never
    open or read the key file itself.
    """
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"key not found: {p}")
    if is_group_or_world_accessible(p):
        current = oct(mode_bits(p))
        raise UnsafePermissionsError(
            f"key {p} has unsafe permissions {current}; "
            f"expected {oct(FILE_MODE)} (run `chmod 600 {p}`)"
        )


def atomic_write(
    path: os.PathLike[str] | str,
    data: str,
    mode: int = FILE_MODE,
    encoding: str = "utf-8",
) -> Path:
    """Atomically write ``data`` to ``path`` with permissions ``mode``.

    The data is written to a temporary file in the *same directory* (so the
    final :func:`os.replace` is a same-filesystem rename and therefore atomic),
    flushed and fsync'd, given the requested permissions, and only then moved
    into place. A crash mid-write can never leave a partially written target.
    """
    p = Path(path)
    directory = p.parent
    directory.mkdir(parents=True, exist_ok=True)

    fd, tmp_name = tempfile.mkstemp(dir=directory, prefix=f".{p.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding=encoding) as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, p)
    except BaseException:
        # Best-effort cleanup; never mask the original error.
        tmp_path.unlink(missing_ok=True)
        raise
    return p


def backup_file(path: os.PathLike[str] | str) -> Path | None:
    """Copy ``path`` to a timestamped ``.bak-YYYYMMDD-HHMMSS`` sibling.

    Returns the backup path, or ``None`` if the source does not exist. The
    backup is always locked down to ``600`` regardless of the source's mode, so
    a world-readable config (e.g. ``644``) never spawns a world-readable copy.
    """
    p = Path(path)
    if not p.exists():
        return None
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = p.with_name(f"{p.name}.bak-{timestamp}")
    # Avoid clobbering a backup made within the same second.
    counter = 1
    while backup.exists():
        backup = p.with_name(f"{p.name}.bak-{timestamp}-{counter}")
        counter += 1
    shutil.copy2(p, backup)
    os.chmod(backup, FILE_MODE)
    return backup
