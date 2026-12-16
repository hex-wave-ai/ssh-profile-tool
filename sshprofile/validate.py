"""Validation for profile data before it is saved or acted on.

These checks exist because profile fields end up in two sensitive places:
``~/.ssh/config`` (the host alias and the key path) and ``git config`` (the
identity). A stray newline or control character in any of those values could
corrupt the SSH config or inject extra directives, so we reject them up front --
on ``add``/``edit`` (before writing ``profiles.toml``) and again before
``switch`` actually applies anything.

This module deliberately depends only on :mod:`profiles` and :mod:`fsutil` so it
can be imported anywhere without creating import cycles.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from . import fsutil
from .profiles import expand_key_path

# A profile host alias must be a single concrete token -- letters, digits, and
# ``. _ -``. This excludes whitespace and, deliberately, OpenSSH pattern
# metacharacters (``*``, ``?``, ``!``, ``[`` ...) so a profile can never target
# a wildcard like ``Host *`` and apply its key to every host.
_HOST_ALIAS_RE = re.compile(r"^[A-Za-z0-9._-]+$")

if TYPE_CHECKING:
    from .profiles import Profile


class ValidationError(Exception):
    """Raised when profile data is unsafe or malformed (shown to the user)."""


def ensure_no_control_chars(value: str, field: str) -> None:
    """Reject newlines and other control characters in a config/git value."""
    for ch in value:
        # C0 controls (incl. \n, \r, \t, \0) and DEL.
        if ord(ch) < 0x20 or ord(ch) == 0x7F:
            raise ValidationError(
                f"{field} contains a control character (0x{ord(ch):02x}); "
                f"newlines and control characters are not allowed"
            )


def validate_profile_name(name: str) -> None:
    """A profile name must be a non-empty string with no control characters
    or surrounding whitespace."""
    if not name or not name.strip():
        raise ValidationError("profile name must not be empty")
    ensure_no_control_chars(name, "profile name")
    if name != name.strip():
        raise ValidationError(
            f"profile name {name!r} must not have leading or trailing whitespace"
        )


def validate_host_alias(host: str) -> None:
    """A host alias must be a single concrete token (one alias, no patterns)."""
    if not host:
        raise ValidationError("host alias must not be empty")
    ensure_no_control_chars(host, "host alias")
    if not _HOST_ALIAS_RE.match(host):
        raise ValidationError(
            f"host alias {host!r} may contain only letters, digits, '.', '_', "
            f"and '-' — no whitespace and no ssh patterns like '*', '?', '!'"
        )


def validate_hostname(hostname: str) -> None:
    """A HostName value must be a single token (a real hostname or IP).

    It is always written into ``~/.ssh/config``, which has no escape for a
    literal double quote, so reject that here rather than at switch time.
    """
    if not hostname:
        raise ValidationError("hostname must not be empty")
    ensure_no_control_chars(hostname, "hostname")
    if any(ch.isspace() for ch in hostname):
        raise ValidationError(f"hostname {hostname!r} must not contain whitespace")
    if '"' in hostname:
        raise ValidationError(f"hostname {hostname!r} must not contain a double quote")


def validate_key_path(key: str) -> None:
    """The key path must be a non-empty path to an existing, safe-perms file."""
    if not key or not key.strip():
        raise ValidationError("key path must not be empty")
    ensure_no_control_chars(key, "key path")
    path = expand_key_path(key)
    if not path.exists():
        raise ValidationError(f"key not found: {path}")
    if not path.is_file():
        raise ValidationError(f"key path is not a regular file: {path}")
    try:
        fsutil.require_safe_key_perms(path)
    except fsutil.UnsafePermissionsError as exc:
        raise ValidationError(str(exc)) from exc


def validate_git_identity(git_name: str | None, git_email: str | None) -> None:
    """git_name and git_email must be provided together, or neither.

    Setting only one would leave the other field inherited from whatever profile
    was active before -- exactly the mixed-identity bug this tool exists to avoid.
    """
    # An empty/whitespace-only value is malformed: "unset" must be None, not "".
    for field, value in (("git_name", git_name), ("git_email", git_email)):
        if value is not None and not value.strip():
            raise ValidationError(f"{field} must not be empty (omit it instead)")
    if (git_name is None) != (git_email is None):
        raise ValidationError(
            "git identity must set both git_name and git_email, or neither "
            "(got only one)"
        )
    if git_name is not None:
        ensure_no_control_chars(git_name, "git_name")
    if git_email is not None:
        ensure_no_control_chars(git_email, "git_email")


def validate_profile(profile: "Profile") -> None:
    """Run every check against a fully-formed profile."""
    validate_profile_name(profile.name)
    validate_key_path(profile.key)
    validate_git_identity(profile.git_name, profile.git_email)
    if profile.host is not None:
        validate_host_alias(profile.host)
        # With a host, the key path becomes an IdentityFile in the config block,
        # where a literal double quote can't be represented. Check the *expanded*
        # path (a stored ~ or $VAR may resolve to one containing a quote), and
        # catch it now on add/edit instead of only when `switch` writes the block.
        if '"' in str(expand_key_path(profile.key)):
            raise ValidationError(
                "key path contains a double quote, which can't be written to a "
                "host block; use a path without it or drop --host"
            )
    if profile.hostname is not None:
        if profile.host is None:
            raise ValidationError(
                "hostname is only used inside a host block; set --host as well"
            )
        validate_hostname(profile.hostname)
