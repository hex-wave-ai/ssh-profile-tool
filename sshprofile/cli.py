"""The ``sshprofile`` command-line interface (typer app).

This module only orchestrates the lower-level modules -- it never reads key
material itself. The safety-critical work (permissions, backups, atomic writes,
idempotent config edits) lives in :mod:`fsutil`, :mod:`ssh_config`,
:mod:`agent`, and :mod:`gitident`.
"""

from __future__ import annotations

import difflib
from dataclasses import replace
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from . import __version__, agent, fsutil, gitident, ssh_config, validate
from .profiles import (
    ConfigError,
    Profile,
    config_dir,
    expand_key_path,
    load_profiles,
    load_state,
    normalize_key_for_storage,
    save_profiles,
    save_state,
)

app = typer.Typer(
    help="Manage SSH keys and developer profiles (key + git identity + ssh config).",
    no_args_is_help=True,
    add_completion=True,
)

console = Console()
err_console = Console(stderr=True)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"sshprofile {__version__}")
        raise typer.Exit()


@app.callback()
def _root(
    ctx: typer.Context,
    version: bool = typer.Option(
        False,
        "--version",
        "-V",
        help="Show the installed version and exit.",
        callback=_version_callback,
        is_eager=True,
    ),
) -> None:
    """Manage SSH keys and developer profiles (key + git identity + ssh config)."""
    if ctx.invoked_subcommand is None:
        typer.echo(ctx.get_help())
        raise typer.Exit(code=2)


# Files in ~/.ssh that are never private keys.
_NON_KEY_NAMES = {"config", "authorized_keys", "known_hosts", "environment", "rc"}
_NON_KEY_SUFFIXES = (".pub", ".bak", ".tmp", ".old", ".ds_store")


def ssh_dir() -> Path:
    return Path.home() / ".ssh"


def ssh_config_path() -> Path:
    return ssh_dir() / "config"


def _fail(message: str) -> "typer.Exit":
    """Print an error and return an Exit(1) for the caller to raise."""
    err_console.print(f"[bold red]error:[/] {message}")
    return typer.Exit(code=1)


def _discover_private_keys(directory: Path) -> list[Path]:
    """Best-effort list of private keys under ``directory``.

    A file is treated as a private key when it has a sibling ``<name>.pub`` and
    is not itself an obvious non-key (``config``, ``*.pub``, backups, ...). Key
    *contents* are never opened.
    """
    if not directory.is_dir():
        return []
    keys: list[Path] = []
    for entry in sorted(directory.iterdir()):
        if not entry.is_file():
            continue
        lower = entry.name.lower()
        if lower in _NON_KEY_NAMES or lower.startswith("known_hosts"):
            continue
        if any(
            lower.endswith(suffix) or suffix in lower for suffix in _NON_KEY_SUFFIXES
        ):
            continue
        if entry.with_name(entry.name + ".pub").exists():
            keys.append(entry)
    return keys


def _require_profile(name: str) -> Profile:
    profiles = load_profiles()
    if name not in profiles:
        raise _fail(f"no such profile: {name!r} (see `sshprofile list`)")
    return profiles[name]


def _invalidate_active_if_changed(
    name: str, old: Optional[Profile], new: Profile
) -> None:
    """Clear the active state if we just changed the *active* profile.

    After an edit or a ``--force`` overwrite of the active profile, the loaded
    key / git identity / ssh config still reflect its old definition, so the
    recorded active state can no longer be trusted. Clearing it keeps `current`
    honest and the active-key bookkeeping in `switch` correct.
    """
    if old is not None and new != old and load_state() == name:
        save_state(None)
        console.print(
            f"[yellow]Note:[/] {name} was the active profile; its loaded key / "
            f"identity / config are now stale. Run "
            f"[bold]sshprofile switch {name}[/] to re-apply."
        )


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #


@app.command("list")
def list_profiles() -> None:
    """List all known profiles and show which is active."""
    profiles = load_profiles()
    active = load_state()
    if not profiles:
        console.print("No profiles yet. Add one with `sshprofile add`.")
        return

    table = Table(title="sshprofile profiles")
    table.add_column("", style="green", no_wrap=True)
    table.add_column("Name", style="bold")
    table.add_column("Key")
    table.add_column("Git identity")
    table.add_column("Host")

    for name, profile in sorted(profiles.items()):
        marker = "●" if name == active else ""
        identity = "—"
        if profile.git_name or profile.git_email:
            identity = f"{profile.git_name or '?'} <{profile.git_email or '?'}>"
        table.add_row(marker, name, profile.key, identity, profile.host or "—")

    console.print(table)


@app.command("add")
def add(
    name: Optional[str] = typer.Argument(None, help="Profile name."),
    key: Optional[str] = typer.Option(None, "--key", help="Path to the private key."),
    git_name: Optional[str] = typer.Option(None, "--git-name", help="git user.name."),
    git_email: Optional[str] = typer.Option(
        None, "--git-email", help="git user.email."
    ),
    host: Optional[str] = typer.Option(
        None, "--host", help="~/.ssh/config host alias."
    ),
    hostname: Optional[str] = typer.Option(
        None, "--hostname", help="Real HostName for the host block (e.g. github.com)."
    ),
    force: bool = typer.Option(False, "--force", help="Overwrite an existing profile."),
) -> None:
    """Add a new profile (interactive when flags are omitted)."""
    if name is None:
        name = typer.prompt("Profile name").strip()
    if not name:
        raise _fail("profile name must not be empty")

    profiles = load_profiles()
    if name in profiles and not force:
        raise _fail(f"profile {name!r} already exists (use --force or `edit`)")

    # Fully interactive only when no key was supplied on the command line.
    interactive = key is None
    if interactive:
        console.print("Tip: run `sshprofile keys` to see available keys.")
        key = typer.prompt("Path to private key").strip()

    # Fail fast on a bad key before asking for anything else.
    try:
        validate.validate_key_path(key)
    except validate.ValidationError as exc:
        raise _fail(str(exc)) from exc

    if interactive:
        if git_name is None:
            git_name = (
                typer.prompt("git user.name (optional)", default="").strip() or None
            )
        if git_email is None:
            git_email = (
                typer.prompt("git user.email (optional)", default="").strip() or None
            )
        if host is None:
            host = (
                typer.prompt("ssh config host alias (optional)", default="").strip()
                or None
            )
        if host and hostname is None:
            hostname = (
                typer.prompt(
                    "real HostName for that alias (optional)", default=""
                ).strip()
                or None
            )

    # Treat an empty flag value (e.g. --git-name "") as "unset", matching `edit`.
    profile = Profile(
        name=name,
        key=normalize_key_for_storage(key),
        git_name=git_name or None,
        git_email=git_email or None,
        host=host or None,
        hostname=hostname or None,
    )
    try:
        validate.validate_profile(profile)
    except validate.ValidationError as exc:
        raise _fail(str(exc)) from exc

    existing = profiles.get(name)  # set when --force overwrites an existing one
    profiles[name] = profile
    save_profiles(profiles)
    console.print(f"[green]Added profile[/] [bold]{name}[/].")
    _invalidate_active_if_changed(name, existing, profile)


@app.command("show")
def show(name: str = typer.Argument(..., help="Profile name.")) -> None:
    """Show details of one profile."""
    profile = _require_profile(name)
    active = load_state()
    console.print(
        f"[bold]{profile.name}[/]" + ("  [green](active)[/]" if name == active else "")
    )
    console.print(f"  key:        {profile.key}")
    console.print(f"  git_name:   {profile.git_name or '—'}")
    console.print(f"  git_email:  {profile.git_email or '—'}")
    console.print(f"  host:       {profile.host or '—'}")
    console.print(f"  hostname:   {profile.hostname or '—'}")


@app.command("current")
def current() -> None:
    """Print the currently active profile."""
    active = load_state()
    if active is None:
        console.print("No active profile.")
        return
    console.print(active)


@app.command("remove")
def remove(name: str = typer.Argument(..., help="Profile name.")) -> None:
    """Remove a profile from the registry (does not delete the key file)."""
    profiles = load_profiles()
    if name not in profiles:
        raise _fail(f"no such profile: {name!r}")
    del profiles[name]
    save_profiles(profiles)
    if load_state() == name:
        save_state(None)
    console.print(f"[green]Removed profile[/] [bold]{name}[/] (key file untouched).")


@app.command("rename")
def rename(
    old: str = typer.Argument(..., help="Current profile name."),
    new: str = typer.Argument(..., help="New profile name."),
) -> None:
    """Rename a profile without recreating it."""
    profiles = load_profiles()
    if old not in profiles:
        raise _fail(f"no such profile: {old!r}")
    if new in profiles:
        raise _fail(f"profile {new!r} already exists")
    profile = profiles.pop(old)
    profile.name = new
    profiles[new] = profile
    save_profiles(profiles)
    if load_state() == old:
        save_state(new)
    console.print(f"[green]Renamed[/] [bold]{old}[/] → [bold]{new}[/].")


@app.command("edit")
def edit(
    name: str = typer.Argument(..., help="Profile name."),
    key: Optional[str] = typer.Option(None, "--key", help="New private key path."),
    git_name: Optional[str] = typer.Option(
        None, "--git-name", help="New git user.name ('' clears)."
    ),
    git_email: Optional[str] = typer.Option(
        None, "--git-email", help="New git user.email ('' clears)."
    ),
    host: Optional[str] = typer.Option(
        None, "--host", help="New host alias ('' clears)."
    ),
    hostname: Optional[str] = typer.Option(
        None, "--hostname", help="New HostName ('' clears)."
    ),
) -> None:
    """Edit fields of an existing profile."""
    profiles = load_profiles()
    if name not in profiles:
        raise _fail(f"no such profile: {name!r}")

    # Build a candidate from the requested changes and validate *that*, leaving
    # the stored profile untouched until the candidate is known-good.
    updates: dict[str, str | None] = {}
    if key is not None:
        updates["key"] = normalize_key_for_storage(key)
    if git_name is not None:
        updates["git_name"] = git_name or None
    if git_email is not None:
        updates["git_email"] = git_email or None
    if host is not None:
        updates["host"] = host or None
    if hostname is not None:
        updates["hostname"] = hostname or None

    original = profiles[name]
    candidate = replace(original, **updates)
    try:
        validate.validate_profile(candidate)
    except validate.ValidationError as exc:
        raise _fail(str(exc)) from exc

    profiles[name] = candidate
    save_profiles(profiles)
    console.print(f"[green]Updated profile[/] [bold]{name}[/].")

    # Clearing host/hostname only updates the registry -- the matching block
    # already written to ~/.ssh/config is left as-is (we can't tell which lines
    # the user owns). Tell them so a stale HostName/block can be removed by hand.
    host_cleared = host == "" and original.host is not None
    hostname_cleared = hostname == "" and original.hostname is not None
    if (host_cleared or hostname_cleared) and ssh_config_path().exists():
        console.print(
            "[yellow]Note:[/] the matching block in ~/.ssh/config is not removed "
            "automatically; edit or remove it by hand if it is now stale."
        )

    _invalidate_active_if_changed(name, original, candidate)


@app.command("keys")
def keys() -> None:
    """List private keys found under ~/.ssh (helper for `add`)."""
    discovered = _discover_private_keys(ssh_dir())
    if not discovered:
        console.print(f"No private keys found under {ssh_dir()}.")
        return

    referenced = {
        str(expand_key_path(p.key).resolve()) for p in load_profiles().values()
    }

    table = Table(title=f"private keys under {ssh_dir()}")
    table.add_column("Key", style="bold")
    table.add_column("Perms")
    table.add_column("Safe?")
    table.add_column("In a profile?")
    for key_path in discovered:
        perms = oct(fsutil.mode_bits(key_path))
        safe = not fsutil.is_group_or_world_accessible(key_path)
        in_profile = str(key_path.resolve()) in referenced
        table.add_row(
            str(key_path),
            perms,
            "[green]yes[/]" if safe else "[red]no[/]",
            "yes" if in_profile else "—",
        )
    console.print(table)


@app.command("doctor")
def doctor(
    fix: bool = typer.Option(
        False, "--fix", help="Tighten unsafe permissions to 600/700."
    ),
) -> None:
    """Audit ~/.ssh permissions; report (or fix) anything group/world-accessible."""
    problems: list[tuple[Path, str, int]] = []  # (path, kind, safe_mode)

    sshd = ssh_dir()
    if sshd.is_dir() and fsutil.is_group_or_world_accessible(sshd):
        problems.append((sshd, "dir", fsutil.DIR_MODE))

    cfg = ssh_config_path()
    if cfg.exists() and fsutil.is_group_or_world_accessible(cfg):
        problems.append((cfg, "config", fsutil.FILE_MODE))

    for key_path in _discover_private_keys(sshd):
        if fsutil.is_group_or_world_accessible(key_path):
            problems.append((key_path, "key", fsutil.FILE_MODE))

    # The tool's own config directory (holds profiles.toml / state.toml).
    tool_dir = config_dir()
    if tool_dir.is_dir() and fsutil.is_group_or_world_accessible(tool_dir):
        problems.append((tool_dir, "config dir", fsutil.DIR_MODE))

    if not problems:
        console.print("[green]All clear[/] — no group/world-accessible keys or config.")
        return

    table = Table(title="permission issues")
    table.add_column("Path", style="bold")
    table.add_column("Type")
    table.add_column("Current")
    table.add_column("Expected")
    table.add_column("Action" if fix else "")
    for path, kind, safe_mode in problems:
        action = ""
        if fix:
            fsutil.enforce_perms(path, safe_mode)
            action = "[green]fixed[/]"
        table.add_row(
            str(path), kind, oct(fsutil.mode_bits(path)), oct(safe_mode), action
        )
    console.print(table)

    if not fix:
        console.print(
            "Run [bold]sshprofile doctor --fix[/] to tighten these to 600/700."
        )
        raise typer.Exit(code=1)


@app.command("switch")
def switch(
    name: str = typer.Argument(..., help="Profile to activate."),
    local: bool = typer.Option(
        False, "--local/--global", help="Set git identity locally (default: global)."
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Show what would change without applying it."
    ),
    no_remove_old: bool = typer.Option(
        False, "--no-remove-old", help="Keep the previous profile's key in the agent."
    ),
) -> None:
    """Activate a profile: load its key, set git identity, update ssh config."""
    profile = _require_profile(name)
    key_path = expand_key_path(profile.key)
    scope = "local" if local else "global"

    # Validate the stored profile before touching anything. This also catches a
    # legacy profile saved with only half a git identity, or an unsafe key.
    try:
        validate.validate_profile(profile)
    except validate.ValidationError as exc:
        raise _fail(str(exc)) from exc

    if scope == "local":
        try:
            inside_repo = gitident.is_inside_work_tree()
        except gitident.GitError as exc:
            raise _fail(str(exc)) from exc
        if not inside_repo:
            raise _fail("--local requires being inside a git repository")

    # Compute planned changes before any mutation, so a refusal (e.g. a
    # multi-alias Host block) aborts cleanly with nothing changed.
    cur_name, cur_email = gitident.get_identity(scope)
    try:
        config_diff = _config_diff(profile)
    except (ssh_config.MultiAliasError, validate.ValidationError) as exc:
        raise _fail(str(exc)) from exc
    except OSError as exc:
        raise _fail(f"cannot read {ssh_config_path()}: {exc}") from exc

    if dry_run:
        _print_plan(profile, scope, key_path, cur_name, cur_email, config_diff)
        return

    # Remember which profile is active now, before we overwrite the state file.
    previous_active = load_state()
    identity_changed = bool(profile.git_name or profile.git_email)

    # If the previously active profile uses this very same key, it was already
    # loaded in the agent before this switch. We must neither remove it during a
    # rollback nor drop it as "the old key" afterwards.
    prev_key_path = None
    if previous_active:
        prev_profile = load_profiles().get(previous_active)
        if prev_profile is not None:
            prev_key_path = expand_key_path(prev_profile.key)
    key_already_active = (
        prev_key_path is not None and prev_key_path.resolve() == key_path.resolve()
    )

    # Preflight: if this profile sets a git identity, make sure git is usable
    # *before* we touch the agent, so a missing git can't leave a key loaded with
    # no identity applied.
    if identity_changed:
        try:
            gitident.ensure_available()
        except gitident.GitError as exc:
            raise _fail(str(exc)) from exc

    # Snapshot the SSH config so we can undo our edit if a later step fails.
    config_path = ssh_config_path()
    try:
        old_config_text = (
            config_path.read_text(encoding="utf-8")
            if profile.host and config_path.exists()
            else None
        )
    except OSError as exc:
        raise _fail(f"cannot read {config_path}: {exc}") from exc

    # Apply with compensation: each forward step pushes an undo action, and if a
    # later step fails we roll the applied ones back so a switch is all-or-nothing.
    # The previous profile's key is dropped only at the very end, once everything
    # else has succeeded.
    rollbacks: list = []
    try:
        agent.add_key(key_path)
        if not key_already_active:
            rollbacks.append(lambda: agent.remove_key(key_path))

        if identity_changed:
            gitident.set_identity(profile.git_name, profile.git_email, scope=scope)
            rollbacks.append(
                lambda: gitident.restore_identity(cur_name, cur_email, scope=scope)
            )

        if profile.host:
            _apply_config(profile)
            rollbacks.append(lambda: _restore_config(old_config_text))

        save_state(name)
    except (
        agent.AgentError,
        gitident.GitError,
        ssh_config.MultiAliasError,
        validate.ValidationError,
        OSError,
    ) as exc:
        for undo in reversed(rollbacks):
            try:
                undo()
            except Exception:
                pass
        if isinstance(exc, agent.AgentError):
            raise _fail(f"ssh-add failed: {exc}") from exc
        if isinstance(exc, OSError):
            raise _fail(f"failed to update files (changes rolled back): {exc}") from exc
        raise _fail(str(exc)) from exc

    # Everything succeeded: now drop the previously active profile's key -- but
    # not if it is the same key this profile just activated.
    if (
        not no_remove_old
        and previous_active
        and previous_active != name
        and not key_already_active
    ):
        profiles = load_profiles()
        if previous_active in profiles:
            agent.remove_key(expand_key_path(profiles[previous_active].key))

    console.print(f"[green]Switched to[/] [bold]{name}[/].")
    console.print(f"  key:          {key_path}")
    if identity_changed:
        console.print(
            f"  git identity: {profile.git_name} <{profile.git_email}> ({scope})"
        )
    else:
        console.print(
            f"  git identity: [yellow]unchanged[/] — still "
            f"{cur_name or '—'} <{cur_email or '—'}> ({scope})"
        )
    if profile.host:
        console.print(f"  ssh host:     {profile.host}")


# --------------------------------------------------------------------------- #
# switch helpers
# --------------------------------------------------------------------------- #


def _config_diff(profile: Profile) -> Optional[list[str]]:
    """Return a unified diff of the ssh config change, or ``None`` if no host."""
    if not profile.host:
        return None
    path = ssh_config_path()
    old_text = path.read_text(encoding="utf-8") if path.exists() else ""
    config = ssh_config.parse(old_text)
    ssh_config.upsert_host(
        config,
        profile.host,
        hostname=profile.hostname,
        identity_file=str(expand_key_path(profile.key)),
    )
    new_text = config.render()
    if old_text == new_text:
        return []
    return list(
        difflib.unified_diff(
            old_text.splitlines(),
            new_text.splitlines(),
            fromfile="~/.ssh/config",
            tofile="~/.ssh/config (after)",
            lineterm="",
        )
    )


def _apply_config(profile: Profile) -> None:
    path = ssh_config_path()
    config = ssh_config.load(path)
    changed = ssh_config.upsert_host(
        config,
        profile.host,
        hostname=profile.hostname,
        identity_file=str(expand_key_path(profile.key)),
    )
    if changed:
        ssh_config.write(path, config)


def _restore_config(old_text: Optional[str]) -> None:
    """Undo an SSH config write: restore the prior contents, or remove the file
    if it did not exist before. Best-effort (used during switch rollback)."""
    path = ssh_config_path()
    if old_text is None:
        path.unlink(missing_ok=True)
    else:
        fsutil.atomic_write(path, old_text)


def _print_plan(
    profile: Profile,
    scope: str,
    key_path: Path,
    cur_name: Optional[str],
    cur_email: Optional[str],
    config_diff: Optional[list[str]],
) -> None:
    console.print(f"[bold]Dry run[/] — switching to [bold]{profile.name}[/] would:")
    console.print(f"  • ssh-add {key_path}")
    if profile.git_name or profile.git_email:
        console.print(
            f"  • set git identity ({scope}): "
            f"{cur_name or '—'} <{cur_email or '—'}>  →  "
            f"{profile.git_name} <{profile.git_email}>"
        )
    else:
        console.print(
            f"  • git identity: [yellow]leave unchanged[/] — still "
            f"{cur_name or '—'} <{cur_email or '—'}> ({scope})"
        )
    if profile.host:
        if config_diff:
            console.print(f"  • update ~/.ssh/config host [bold]{profile.host}[/]:")
            for line in config_diff:
                style = (
                    "green"
                    if line.startswith("+")
                    else "red"
                    if line.startswith("-")
                    else "dim"
                )
                console.print(f"      [{style}]{line}[/]")
        else:
            console.print(
                f"  • ~/.ssh/config host [bold]{profile.host}[/]: already up to date"
            )
    console.print("Nothing was changed.")


def main() -> None:
    # A corrupt profiles.toml / state.toml surfaces as a friendly message rather
    # than a raw TOML parser traceback.
    try:
        app()
    except ConfigError as exc:
        err_console.print(f"[bold red]error:[/] {exc}")
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
