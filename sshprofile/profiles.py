"""Profile registry and active-profile state.

Profiles live in ``profiles.toml`` and the name of the active profile lives in
``state.toml``, both under ``~/.config/sshprofile`` (honoring
``XDG_CONFIG_HOME`` when set). Reading uses the stdlib ``tomllib``; writing uses
``tomli_w`` and always goes through :func:`fsutil.atomic_write` so the files end
up ``600`` inside a ``700`` directory.

A profile only ever *references* a private key by path -- key bytes are never
read or stored here.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

import tomli_w

from . import fsutil


class ConfigError(Exception):
    """Raised when ``profiles.toml`` / ``state.toml`` is malformed or unreadable."""


@dataclass
class Profile:
    """A named bundle: key path + optional git identity + optional host alias."""

    name: str
    key: str
    git_name: str | None = None
    git_email: str | None = None
    host: str | None = None
    hostname: str | None = None

    def to_table(self) -> dict[str, str]:
        """Serialize to a TOML table (omitting unset optional fields)."""
        table: dict[str, str] = {"key": self.key}
        if self.git_name is not None:
            table["git_name"] = self.git_name
        if self.git_email is not None:
            table["git_email"] = self.git_email
        if self.host is not None:
            table["host"] = self.host
        if self.hostname is not None:
            table["hostname"] = self.hostname
        return table


def config_dir() -> Path:
    """Return the sshprofile config directory, honoring ``XDG_CONFIG_HOME``."""
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "sshprofile"


def profiles_path() -> Path:
    return config_dir() / "profiles.toml"


def state_path() -> Path:
    return config_dir() / "state.toml"


def expand_key_path(key: str) -> Path:
    """Expand ``~``/env vars in a stored key path and make it absolute.

    Returning an absolute path means callers never hand a relative, possibly
    dash-prefixed path (e.g. ``-D``) to ``ssh-add`` or write one as an
    ``IdentityFile``.
    """
    return Path(os.path.abspath(os.path.expandvars(os.path.expanduser(key))))


def normalize_key_for_storage(key: str) -> str:
    """Return a key path that is stable to store in ``profiles.toml``.

    ``~`` and ``$VAR`` paths are kept verbatim (they resolve consistently no
    matter the working directory, and stay portable/readable). A *relative* path
    is anchored to an absolute one now, so a profile added from one directory and
    used from another always refers to the same file.
    """
    expanded = os.path.expandvars(os.path.expanduser(key))
    if os.path.isabs(expanded):
        return key
    return os.path.abspath(expanded)


_OPTIONAL_PROFILE_FIELDS = ("git_name", "git_email", "host", "hostname")


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


def load_profiles() -> dict[str, Profile]:
    """Load all profiles keyed by name. Returns ``{}`` if the file is absent."""
    path = profiles_path()
    if not path.exists():
        return {}
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except (tomllib.TOMLDecodeError, OSError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc

    raw = data.get("profiles", {})
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: [profiles] must be a table")

    profiles: dict[str, Profile] = {}
    for name, table in raw.items():
        if not name or not name.strip() or name != name.strip():
            raise ConfigError(
                f"{path}: profile name {name!r} must be non-empty "
                f"without surrounding whitespace"
            )
        if _has_control_chars(name):
            raise ConfigError(
                f"{path}: profile name {name!r} contains control characters"
            )
        if not isinstance(table, dict):
            raise ConfigError(f"{path}: profile {name!r} must be a table")
        if "key" not in table:
            raise ConfigError(f"{path}: profile {name!r} is missing required 'key'")
        key = table["key"]
        if not isinstance(key, str):
            raise ConfigError(f"{path}: profile {name!r} field 'key' must be a string")
        optional_values: dict[str, str | None] = {}
        for field in _OPTIONAL_PROFILE_FIELDS:
            val = table.get(field)
            if val is not None and not isinstance(val, str):
                raise ConfigError(
                    f"{path}: profile {name!r} field {field!r} must be a string"
                )
            optional_values[field] = val

        profiles[name] = Profile(
            name=name,
            key=key,
            git_name=optional_values["git_name"],
            git_email=optional_values["git_email"],
            host=optional_values["host"],
            hostname=optional_values["hostname"],
        )
    return profiles


def save_profiles(profiles: dict[str, Profile]) -> None:
    """Persist the profile registry atomically with safe permissions."""
    # This directory is ours, so tighten it to 700 even if it already exists.
    fsutil.ensure_dir(config_dir(), chmod_existing=True)
    document = {"profiles": {name: p.to_table() for name, p in profiles.items()}}
    fsutil.atomic_write(profiles_path(), tomli_w.dumps(document))


def load_state() -> str | None:
    """Return the active profile name, or ``None`` if none is set."""
    path = state_path()
    if not path.exists():
        return None
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except (tomllib.TOMLDecodeError, OSError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc
    if "active" not in data:
        return None
    active = data["active"]
    if not isinstance(active, str):
        raise ConfigError(f"{path}: 'active' must be a string")
    return active.strip() or None


def save_state(name: str | None) -> None:
    """Record (or clear) the active profile name."""
    fsutil.ensure_dir(config_dir(), chmod_existing=True)
    document: dict[str, str] = {}
    if name is not None:
        document["active"] = name
    fsutil.atomic_write(state_path(), tomli_w.dumps(document))
