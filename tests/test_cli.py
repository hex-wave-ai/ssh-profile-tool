"""End-to-end-ish CLI tests using an isolated temp HOME.

These never touch the real ~/.ssh, ~/.config, ssh-agent, or global git config:
HOME and XDG_CONFIG_HOME are redirected into a temp dir, and we only exercise
commands that don't mutate external state (notably `switch --dry-run`).
"""

import os
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from sshprofile import profiles
from sshprofile.cli import app

runner = CliRunner()


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("COLUMNS", "200")  # keep rich from truncating output

    ssh = home / ".ssh"
    ssh.mkdir(mode=0o700)
    key = ssh / "id_work"
    key.write_text("PRIVATE")
    os.chmod(key, 0o600)
    (ssh / "id_work.pub").write_text("ssh-ed25519 AAAA work")
    return SimpleNamespace(home=home, ssh=ssh, key=key)


def _add_work(env):
    return runner.invoke(
        app,
        [
            "add", "work",
            "--key", str(env.key),
            "--git-name", "Jane Dev",
            "--git-email", "jane@company.com",
            "--host", "github.com-work",
        ],
    )


def test_add_and_list(env):
    result = _add_work(env)
    assert result.exit_code == 0, result.output

    loaded = profiles.load_profiles()
    assert "work" in loaded
    assert loaded["work"].git_email == "jane@company.com"

    result = runner.invoke(app, ["list"])
    assert result.exit_code == 0
    assert "work" in result.output


def test_add_rejects_unsafe_key(env):
    os.chmod(env.key, 0o644)
    result = runner.invoke(app, ["add", "bad", "--key", str(env.key)])
    assert result.exit_code == 1
    assert "unsafe permissions" in result.output


def test_add_rejects_missing_key(env):
    result = runner.invoke(app, ["add", "ghost", "--key", str(env.ssh / "nope")])
    assert result.exit_code == 1
    assert "key not found" in result.output


def test_current_starts_empty(env):
    result = runner.invoke(app, ["current"])
    assert result.exit_code == 0
    assert "No active profile" in result.output


def test_switch_dry_run_changes_nothing(env):
    _add_work(env)
    result = runner.invoke(app, ["switch", "work", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "Dry run" in result.output
    assert "Nothing was changed" in result.output
    # No state recorded, no config written.
    assert profiles.load_state() is None
    assert not (env.ssh / "config").exists()


def test_switch_unknown_profile(env):
    result = runner.invoke(app, ["switch", "nope"])
    assert result.exit_code == 1
    assert "no such profile" in result.output


def test_rename_and_edit(env):
    _add_work(env)

    result = runner.invoke(app, ["rename", "work", "job"])
    assert result.exit_code == 0
    assert "job" in profiles.load_profiles()
    assert "work" not in profiles.load_profiles()

    result = runner.invoke(app, ["edit", "job", "--git-email", "new@co.dev"])
    assert result.exit_code == 0
    assert profiles.load_profiles()["job"].git_email == "new@co.dev"

    # Empty string clears an optional field.
    result = runner.invoke(app, ["edit", "job", "--host", ""])
    assert result.exit_code == 0
    assert profiles.load_profiles()["job"].host is None


def test_remove(env):
    _add_work(env)
    result = runner.invoke(app, ["remove", "work"])
    assert result.exit_code == 0
    assert profiles.load_profiles() == {}
    # Key file must NOT be deleted.
    assert env.key.exists()


def test_keys_lists_discovered_key(env):
    result = runner.invoke(app, ["keys"])
    assert result.exit_code == 0
    assert "id_work" in result.output


def test_doctor_flags_and_fixes_unsafe_key(env):
    os.chmod(env.key, 0o644)

    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 1  # problems found
    assert "id_work" in result.output

    result = runner.invoke(app, ["doctor", "--fix"])
    assert result.exit_code == 0
    assert oct(os.stat(env.key).st_mode & 0o777) == oct(0o600)

    # Clean now.
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 0
    assert "All clear" in result.output
