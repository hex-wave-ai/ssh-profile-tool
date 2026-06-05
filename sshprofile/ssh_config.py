"""A small, comment-preserving parser/writer for ``~/.ssh/config``.

``paramiko.SSHConfig`` is read-only and throws away formatting, so we keep our
own representation. The whole file is split into a *preamble* (anything before
the first ``Host``/``Match`` line) plus a list of :class:`HostBlock` objects,
each holding its raw lines verbatim. Blocks we never touch are rendered back
byte-for-byte; the only mutations happen through :meth:`HostBlock.set_option`,
which edits a single directive in place.

Key guarantees the design spec requires:

- comments, blank lines, indentation, and foreign blocks survive a round trip,
- :func:`upsert_host` updates an existing ``Host`` block in place instead of
  duplicating it (idempotent),
- writes go through a timestamped backup and an atomic replace.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from . import fsutil
from .validate import ValidationError, ensure_no_control_chars, validate_host_alias

# Keywords that start a new top-level block when splitting the file.
_BLOCK_KEYWORDS = {"host", "match"}
_DEFAULT_INDENT = "    "  # 4 spaces, the ssh convention


def _quote_if_needed(value: str) -> str:
    """Double-quote a directive value that contains whitespace.

    ssh treats an unquoted value with spaces as multiple arguments (e.g.
    ``IdentityFile /tmp/my key`` is a parse error), so a path with spaces must be
    wrapped: ``IdentityFile "/tmp/my key"``. The tool always writes absolute key
    paths, so simple quoting is sufficient.

    OpenSSH's config parser has no escape for a literal ``"`` inside a quoted
    value, so a value containing a double quote cannot be represented safely --
    we reject it rather than emit a broken config.
    """
    if '"' in value:
        raise ValidationError(
            f"value contains a double quote, which cannot be written safely to "
            f"ssh config: {value!r}"
        )
    if value and any(ch.isspace() for ch in value):
        return f'"{value}"'
    return value


class MultiAliasError(Exception):
    """Raised when an upsert would mutate a Host block that owns several aliases.

    Editing such a block in place would change options for every host on the
    line, so we refuse and ask the user to split it by hand instead.
    """

    def __init__(self, alias: str, aliases: list[str]) -> None:
        self.alias = alias
        self.aliases = aliases
        super().__init__(
            f"host {alias!r} shares a Host line with other aliases "
            f"({' '.join(aliases)}); split it into its own block in ~/.ssh/config "
            f"before switching"
        )


def _directive_keyword(line: str) -> str | None:
    """Return the lowercased keyword of a directive line, or ``None``.

    Blank lines and comments (``#``) return ``None``. ssh accepts both
    ``Keyword value`` and ``Keyword=value`` forms.
    """
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None
    # Split on the first run of whitespace or an '=' separator.
    token = stripped.replace("=", " ", 1).split(None, 1)[0]
    return token.lower()


def _split_keyword_value(line: str) -> tuple[str, str, str]:
    """Split a directive line into (indent, keyword, value).

    ``value`` keeps any inline content after the keyword (whitespace-trimmed).
    Used only on lines we already know are directives.
    """
    indent = line[: len(line) - len(line.lstrip())]
    body = line.strip()
    if "=" in body and (
        "=" in body.split()[0] or body.split(None, 1)[0].endswith("=")
    ):
        keyword, _, value = body.partition("=")
        return indent, keyword.strip(), value.strip()
    parts = body.split(None, 1)
    keyword = parts[0]
    value = parts[1].strip() if len(parts) > 1 else ""
    return indent, keyword, value


@dataclass
class HostBlock:
    """One ``Host`` (or ``Match``) block, stored as raw lines."""

    lines: list[str] = field(default_factory=list)

    @property
    def keyword(self) -> str | None:
        return _directive_keyword(self.lines[0]) if self.lines else None

    @property
    def is_host(self) -> bool:
        return self.keyword == "host"

    @property
    def aliases(self) -> list[str]:
        """Host patterns from the opening line (empty for ``Match`` blocks)."""
        if not self.is_host:
            return []
        _, _, value = _split_keyword_value(self.lines[0])
        return value.split()

    def matches(self, alias: str) -> bool:
        return alias in self.aliases

    def _indent(self) -> str:
        """Indentation used by this block's option lines (default 4 spaces)."""
        for line in self.lines[1:]:
            if _directive_keyword(line) is not None:
                return line[: len(line) - len(line.lstrip())]
        return _DEFAULT_INDENT

    def get_option(self, keyword: str) -> str | None:
        target = keyword.lower()
        for line in self.lines[1:]:
            if _directive_keyword(line) == target:
                return _split_keyword_value(line)[2]
        return None

    def set_option(self, keyword: str, value: str) -> bool:
        """Set ``keyword`` to ``value``; update in place or insert.

        Returns ``True`` if anything changed. Existing lines keep their original
        indentation and keyword spelling; only the value is swapped.
        """
        target = keyword.lower()
        for i, line in enumerate(self.lines[1:], start=1):
            if _directive_keyword(line) == target:
                indent, existing_kw, existing_val = _split_keyword_value(line)
                if existing_val == value:
                    return False
                self.lines[i] = f"{indent}{existing_kw} {value}"
                return True
        # Not present: insert after the last existing option line.
        insert_at = 1
        for i, line in enumerate(self.lines[1:], start=1):
            if _directive_keyword(line) is not None:
                insert_at = i + 1
        self.lines.insert(insert_at, f"{self._indent()}{keyword} {value}")
        return True


@dataclass
class SSHConfig:
    """Parsed ``~/.ssh/config``: a preamble plus an ordered list of blocks."""

    preamble: list[str] = field(default_factory=list)
    blocks: list[HostBlock] = field(default_factory=list)

    def find_host(self, alias: str) -> HostBlock | None:
        for block in self.blocks:
            if block.is_host and block.matches(alias):
                return block
        return None

    def render(self) -> str:
        out = list(self.preamble)
        for block in self.blocks:
            out.extend(block.lines)
        return "\n".join(out)


def parse(text: str) -> SSHConfig:
    """Parse config text without losing a single byte on round trip."""
    lines = text.split("\n")
    preamble: list[str] = []
    blocks: list[HostBlock] = []
    current: HostBlock | None = None

    for line in lines:
        if _directive_keyword(line) in _BLOCK_KEYWORDS:
            current = HostBlock(lines=[line])
            blocks.append(current)
        elif current is None:
            preamble.append(line)
        else:
            current.lines.append(line)

    return SSHConfig(preamble=preamble, blocks=blocks)


def upsert_host(
    config: SSHConfig,
    alias: str,
    *,
    hostname: str | None = None,
    identity_file: str | None = None,
    add_keys_to_agent: bool = True,
) -> bool:
    """Ensure a ``Host <alias>`` block exists with the given options.

    Updates an existing block in place (idempotent) or appends a new one.
    Returns ``True`` if the config changed. Raises :class:`MultiAliasError` when
    the matched block owns more than one alias.

    Only the fixed set of options below is supported in v1, so every value that
    reaches the config file passes through the control-character guard.
    """
    # Defense-in-depth: validate the alias (single clean token) and reject
    # control characters in any value, even if profiles.toml was hand-edited to
    # bypass CLI validation. Values with spaces are quoted so ssh parses them as
    # a single argument.
    validate_host_alias(alias)
    if hostname is not None:
        ensure_no_control_chars(hostname, "host name")
    if identity_file is not None:
        ensure_no_control_chars(identity_file, "key path")

    options: list[tuple[str, str]] = []
    if hostname is not None:
        options.append(("HostName", _quote_if_needed(hostname)))
    if add_keys_to_agent:
        options.append(("AddKeysToAgent", "yes"))
    if identity_file is not None:
        options.append(("IdentityFile", _quote_if_needed(identity_file)))
        # Force ssh to use *only* this key, not whatever else the agent holds.
        options.append(("IdentitiesOnly", "yes"))

    block = config.find_host(alias)
    if block is not None:
        if len(block.aliases) > 1:
            raise MultiAliasError(alias, block.aliases)
        changed = False
        for keyword, value in options:
            if block.set_option(keyword, value):
                changed = True
        return changed

    # New block: separate from previous content with exactly one blank line.
    new_lines = [f"Host {alias}"]
    new_lines.extend(f"{_DEFAULT_INDENT}{kw} {val}" for kw, val in options)

    if config.blocks or any(line.strip() for line in config.preamble):
        # Drop trailing empties on the last block so we control the spacing.
        tail = config.blocks[-1].lines if config.blocks else config.preamble
        while tail and tail[-1] == "":
            tail.pop()
        tail.append("")
    config.blocks.append(HostBlock(lines=new_lines + [""]))
    return True


def load(path: Path) -> SSHConfig:
    """Load and parse a config file (returns an empty config if absent)."""
    if not path.exists():
        return SSHConfig()
    return parse(path.read_text(encoding="utf-8"))


def write(path: Path, config: SSHConfig) -> Path | None:
    """Back up the existing config, then atomically write the new content.

    Returns the backup path (or ``None`` if there was nothing to back up).
    """
    fsutil.ensure_dir(path.parent)
    backup = fsutil.backup_file(path)
    fsutil.atomic_write(path, config.render())
    return backup
