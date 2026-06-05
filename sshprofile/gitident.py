"""Thin wrappers around ``git config`` for switching commit identity.

The default scope is ``global`` (matching the design spec); ``local`` only
touches the current repository and refuses to run outside one, so a ``--local``
switch can never silently fall back to a surprise global change.
"""

from __future__ import annotations

import subprocess


class GitError(Exception):
    """Raised when a git command fails or is used outside a repo for --local."""


def _scope_flag(scope: str) -> str:
    if scope not in ("global", "local"):
        raise ValueError(f"unknown git config scope: {scope!r}")
    return f"--{scope}"


def is_inside_work_tree() -> bool:
    """True if the current directory is inside a git working tree."""
    result = subprocess.run(
        ["git", "rev-parse", "--is-inside-work-tree"],
        capture_output=True,
        text=True,
    )
    return result.returncode == 0 and result.stdout.strip() == "true"


def get_identity(scope: str = "global") -> tuple[str | None, str | None]:
    """Return ``(user.name, user.email)`` for the given scope (``None`` if unset)."""
    flag = _scope_flag(scope)

    def _get(key: str) -> str | None:
        result = subprocess.run(
            ["git", "config", flag, "--get", key],
            capture_output=True,
            text=True,
        )
        value = result.stdout.strip()
        return value or None

    return _get("user.name"), _get("user.email")


def set_identity(name: str | None, email: str | None, scope: str = "global") -> None:
    """Set git ``user.name``/``user.email`` for the given scope.

    For ``local`` scope, fails loudly if not inside a git repository.
    """
    flag = _scope_flag(scope)
    if scope == "local" and not is_inside_work_tree():
        raise GitError(
            "cannot set local git identity: not inside a git repository"
        )

    for key, value in (("user.name", name), ("user.email", email)):
        if value is None:
            continue
        result = subprocess.run(
            ["git", "config", flag, key, value],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            raise GitError(result.stderr.strip() or f"git config {key} failed")
