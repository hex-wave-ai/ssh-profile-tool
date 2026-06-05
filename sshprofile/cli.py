"""The ``sshprofile`` command-line interface (typer app).

This module only orchestrates the lower-level modules -- it never reads key
material itself. The safety-critical work (permissions, backups, atomic writes,
idempotent config edits) lives in :mod:`fsutil`, :mod:`ssh_config`,
:mod:`agent`, and :mod:`gitident`.
"""

from __future__ import annotations

import difflib
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from . import agent, fsutil, gitident, ssh_config
from .profiles import (
    Profile,
    expand_key_path,
    load_profiles,
    load_state,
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
        if any(lower.endswith(suffix) or suffix in lower for suffix in _NON_KEY_SUFFIXES):
            continue
        if entry.with_name(entry.name + ".pub").exists():
            keys.append(entry)
    return keys


def _require_profile(name: str) -> Profile:
    profiles = load_profiles()
    if name not in profiles:
        raise _fail(f"no such profile: {name!r} (see `sshprofile list`)")
    return profiles[name]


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
    git_email: Optional[str] = typer.Option(None, "--git-email", help="git user.email."),
    host: Optional[str] = typer.Option(None, "--host", help="~/.ssh/config host alias."),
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

    # Validate the key up front, before asking for anything else.
    key_path = expand_key_path(key)
    try:
        fsutil.require_safe_key_perms(key_path)
    except FileNotFoundError:
        raise _fail(f"key not found: {key_path}")
    except fsutil.UnsafePermissionsError as exc:
        raise _fail(str(exc))

    if interactive:
        if git_name is None:
            git_name = typer.prompt("git user.name (optional)", default="").strip() or None
        if git_email is None:
            git_email = typer.prompt("git user.email (optional)", default="").strip() or None
        if host is None:
            host = typer.prompt("ssh config host alias (optional)", default="").strip() or None

    profiles[name] = Profile(
        name=name,
        key=key,
        git_name=git_name,
        git_email=git_email,
        host=host,
    )
    save_profiles(profiles)
    console.print(f"[green]Added profile[/] [bold]{name}[/].")


@app.command("show")
def show(name: str = typer.Argument(..., help="Profile name.")) -> None:
    """Show details of one profile."""
    profile = _require_profile(name)
    active = load_state()
    console.print(f"[bold]{profile.name}[/]" + ("  [green](active)[/]" if name == active else ""))
    console.print(f"  key:        {profile.key}")
    console.print(f"  git_name:   {profile.git_name or '—'}")
    console.print(f"  git_email:  {profile.git_email or '—'}")
    console.print(f"  host:       {profile.host or '—'}")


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
    git_name: Optional[str] = typer.Option(None, "--git-name", help="New git user.name ('' clears)."),
    git_email: Optional[str] = typer.Option(None, "--git-email", help="New git user.email ('' clears)."),
    host: Optional[str] = typer.Option(None, "--host", help="New host alias ('' clears)."),
) -> None:
    """Edit fields of an existing profile."""
    profiles = load_profiles()
    if name not in profiles:
        raise _fail(f"no such profile: {name!r}")
    profile = profiles[name]

    if key is not None:
        key_path = expand_key_path(key)
        try:
            fsutil.require_safe_key_perms(key_path)
        except FileNotFoundError:
            raise _fail(f"key not found: {key_path}")
        except fsutil.UnsafePermissionsError as exc:
            raise _fail(str(exc))
        profile.key = key
    if git_name is not None:
        profile.git_name = git_name or None
    if git_email is not None:
        profile.git_email = git_email or None
    if host is not None:
        profile.host = host or None

    save_profiles(profiles)
    console.print(f"[green]Updated profile[/] [bold]{name}[/].")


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
    fix: bool = typer.Option(False, "--fix", help="Tighten unsafe permissions to 600/700."),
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
        table.add_row(str(path), kind, oct(fsutil.mode_bits(path)), oct(safe_mode), action)
    console.print(table)

    if not fix:
        console.print("Run [bold]sshprofile doctor --fix[/] to tighten these to 600/700.")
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

    # Validate the key up front (existence + safe permissions).
    try:
        fsutil.require_safe_key_perms(key_path)
    except FileNotFoundError:
        raise _fail(f"key not found: {key_path}")
    except fsutil.UnsafePermissionsError as exc:
        raise _fail(str(exc))

    if scope == "local" and not gitident.is_inside_work_tree():
        raise _fail("--local requires being inside a git repository")

    # Compute planned changes (used for both dry-run preview and the summary).
    cur_name, cur_email = gitident.get_identity(scope)
    config_diff = _config_diff(profile)

    if dry_run:
        _print_plan(profile, scope, key_path, cur_name, cur_email, config_diff)
        return

    # 1. Remove the previously active profile's key from the agent.
    previous = load_state()
    if not no_remove_old and previous and previous != name:
        profiles = load_profiles()
        if previous in profiles:
            agent.remove_key(expand_key_path(profiles[previous].key))

    # 2. Load this profile's key.
    try:
        agent.add_key(key_path)
    except agent.AgentError as exc:
        raise _fail(f"ssh-add failed: {exc}")

    # 3. Set git identity (if the profile defines one).
    if profile.git_name or profile.git_email:
        try:
            gitident.set_identity(profile.git_name, profile.git_email, scope=scope)
        except gitident.GitError as exc:
            raise _fail(str(exc))

    # 4. Ensure the associated Host block exists in ~/.ssh/config.
    if profile.host:
        _apply_config(profile)

    # 5. Record the active profile.
    save_state(name)

    console.print(f"[green]Switched to[/] [bold]{name}[/].")
    console.print(f"  key:          {key_path}")
    console.print(f"  git identity: {profile.git_name or '—'} <{profile.git_email or '—'}> ({scope})")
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
        config, profile.host, identity_file=str(expand_key_path(profile.key))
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
        config, profile.host, identity_file=str(expand_key_path(profile.key))
    )
    if changed:
        ssh_config.write(path, config)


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
            f"{profile.git_name or '—'} <{profile.git_email or '—'}>"
        )
    if profile.host:
        if config_diff:
            console.print(f"  • update ~/.ssh/config host [bold]{profile.host}[/]:")
            for line in config_diff:
                style = "green" if line.startswith("+") else "red" if line.startswith("-") else "dim"
                console.print(f"      [{style}]{line}[/]")
        else:
            console.print(f"  • ~/.ssh/config host [bold]{profile.host}[/]: already up to date")
    console.print("Nothing was changed.")


def main() -> None:
    app()


if __name__ == "__main__":
    main()
