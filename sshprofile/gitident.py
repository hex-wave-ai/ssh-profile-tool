"""Thin wrappers around ``git config`` for switching commit identity.

The default scope is ``global`` (matching the design spec); ``local`` only
touches the current repository and refuses to run outside one, so a ``--local``
switch can never silently fall back to a surprise global change.
"""

from __future__ import annotations

import subprocess


class GitError(Exception):
    """Raised when git fails, is missing, or is misused (e.g. --local outside a repo)."""


def _scope_flag(scope: str) -> str:
    if scope not in ("global", "local"):
        raise ValueError(f"unknown git config scope: {scope!r}")
    return f"--{scope}"


def _run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    """Run a ``git`` command, turning a missing binary into GitError."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True)
    except FileNotFoundError as exc:
        raise GitError("git not found on PATH; is git installed?") from exc


def ensure_available() -> None:
    """Raise :class:`GitError` if the git binary cannot be run.

    Used as a preflight before a switch touches the ssh-agent, so a profile with
    a git identity fails fast on a missing git instead of part-way through.
    """
    result = _run(["git", "--version"])
    if result.returncode != 0:
        raise GitError(result.stderr.strip() or "git is not usable")


def is_inside_work_tree() -> bool:
    """True if the current directory is inside a git working tree.

    Raises :class:`GitError` if git itself is unavailable, so callers can tell
    "git is missing" apart from "not inside a repository" instead of conflating
    the two.
    """
    result = _run(["git", "rev-parse", "--is-inside-work-tree"])
    return result.returncode == 0 and result.stdout.strip() == "true"


def get_identity(scope: str = "global") -> tuple[str | None, str | None]:
    """Return ``(user.name, user.email)`` for the given scope (``None`` if unset).

    Informational only; degrades to ``(None, None)`` when git is unavailable.
    """
    flag = _scope_flag(scope)

    def _get(key: str) -> str | None:
        try:
            result = _run(["git", "config", flag, "--get", key])
        except GitError:
            return None
        value = result.stdout.strip()
        return value or None

    return _get("user.name"), _get("user.email")


def _set_one(flag: str, key: str, value: str) -> None:
    result = _run(["git", "config", flag, key, value])
    if result.returncode != 0:
        raise GitError(result.stderr.strip() or f"git config {key} failed")


def _unset_one(flag: str, key: str) -> None:
    # Best-effort; used only during rollback, where failures are non-fatal.
    _run(["git", "config", flag, "--unset", key])


def set_identity(name: str | None, email: str | None, scope: str = "global") -> None:
    """Set git ``user.name``/``user.email`` for the given scope, atomically.

    git config can only set one key per invocation, so this writes ``user.name``
    and ``user.email`` separately. If the second write fails, the first is rolled
    back to its previous value (or *unset* if it had none), so a failure never
    leaves a half-updated, mixed identity behind.

    For ``local`` scope, fails loudly if not inside a git repository. Raises
    :class:`GitError` if git is missing or a config write fails.
    """
    flag = _scope_flag(scope)
    if scope == "local" and not is_inside_work_tree():
        raise GitError(
            "cannot set local git identity: not inside a git repository"
        )

    prev = dict(zip(("user.name", "user.email"), get_identity(scope)))
    applied: list[str] = []
    try:
        for key, value in (("user.name", name), ("user.email", email)):
            if value is None:
                continue
            _set_one(flag, key, value)
            applied.append(key)
    except GitError:
        for key in reversed(applied):
            try:
                if prev[key] is None:
                    _unset_one(flag, key)
                else:
                    _set_one(flag, key, prev[key])
            except GitError:
                # Rollback is best-effort; never mask the original failure.
                pass
        raise


def restore_identity(name: str | None, email: str | None, scope: str = "global") -> None:
    """Best-effort: force the identity back to ``(name, email)``.

    Used by :mod:`cli` to compensate a successful identity change when a *later*
    switch step fails. Unsets a field whose target value is ``None`` (i.e. it had
    no prior value). Never raises -- a rollback must not mask the original error.
    """
    flag = _scope_flag(scope)
    for key, value in (("user.name", name), ("user.email", email)):
        try:
            if value is None:
                _unset_one(flag, key)
            else:
                _set_one(flag, key, value)
        except GitError:
            pass
