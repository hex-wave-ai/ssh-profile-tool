"""Thin wrappers around ``ssh-add`` for talking to the running ssh-agent.

These only ever pass key *paths* to ``ssh-add`` and parse its non-sensitive
output (fingerprints from ``ssh-add -l``). Private key bytes are never read,
printed, or logged here.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


class AgentError(Exception):
    """Raised when an ``ssh-add`` invocation fails."""


def _supports_apple_keychain() -> bool:
    """True on macOS, where ``ssh-add --apple-use-keychain`` is available."""
    return sys.platform == "darwin"


def add_key(key_path: Path | str, use_keychain: bool | None = None) -> None:
    """Load ``key_path`` into the agent via ``ssh-add``.

    On macOS the key is also stored in the login keychain (``--apple-use-keychain``)
    unless ``use_keychain`` is explicitly ``False``.
    """
    if use_keychain is None:
        use_keychain = _supports_apple_keychain()
    cmd = ["ssh-add"]
    if use_keychain and _supports_apple_keychain():
        cmd.append("--apple-use-keychain")
    cmd.append(str(key_path))
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise AgentError(result.stderr.strip() or "ssh-add failed")


def remove_key(key_path: Path | str) -> None:
    """Remove ``key_path`` from the agent (``ssh-add -d``). No-op if absent."""
    subprocess.run(
        ["ssh-add", "-d", str(key_path)],
        capture_output=True,
        text=True,
    )


def loaded_fingerprints() -> list[str]:
    """Return fingerprints currently loaded in the agent (``ssh-add -l``).

    Returns an empty list when the agent holds no identities or is unreachable.
    """
    result = subprocess.run(["ssh-add", "-l"], capture_output=True, text=True)
    if result.returncode != 0:
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def is_agent_available() -> bool:
    """True if an ssh-agent is reachable (regardless of how many keys it holds)."""
    result = subprocess.run(["ssh-add", "-l"], capture_output=True, text=True)
    # rc 0 = has keys, 1 = reachable but empty, 2 = cannot connect to agent.
    return result.returncode in (0, 1)
