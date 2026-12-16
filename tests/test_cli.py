"""End-to-end-ish CLI tests using an isolated temp HOME.

These never touch the real ~/.ssh, ~/.config, ssh-agent, or global git config:
HOME and XDG_CONFIG_HOME are redirected into a temp dir, and we only exercise
commands that don't mutate external state (notably `switch --dry-run`).
"""

import os
import sys
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from sshprofile import agent, cli, gitident, profiles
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
            "add",
            "work",
            "--key",
            str(env.key),
            "--git-name",
            "Jane Dev",
            "--git-email",
            "jane@company.com",
            "--host",
            "github.com-work",
        ],
    )


def test_corrupt_profiles_toml_friendly_error(env, monkeypatch, capsys):
    cfg = profiles.config_dir()
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "profiles.toml").write_text("garbage = [[[")
    monkeypatch.setattr(sys, "argv", ["sshprofile", "list"])
    with pytest.raises(SystemExit) as excinfo:
        cli.main()
    assert excinfo.value.code == 1
    assert "profiles.toml" in capsys.readouterr().err  # friendly, not a traceback


def test_add_and_list(env):
    result = _add_work(env)
    assert result.exit_code == 0, result.output

    loaded = profiles.load_profiles()
    assert "work" in loaded
    assert loaded["work"].git_email == "jane@company.com"

    result = runner.invoke(app, ["list"])
    assert result.exit_code == 0
    assert "work" in result.output


def test_add_with_hostname_and_switch_writes_hostname(env, monkeypatch):
    result = runner.invoke(
        app,
        [
            "add",
            "work",
            "--key",
            str(env.key),
            "--git-name",
            "J",
            "--git-email",
            "j@h.dev",
            "--host",
            "github.com-work",
            "--hostname",
            "github.com",
        ],
    )
    assert result.exit_code == 0
    assert profiles.load_profiles()["work"].hostname == "github.com"

    # show surfaces it.
    result = runner.invoke(app, ["show", "work"])
    assert "github.com" in result.output

    # A real switch writes HostName + IdentitiesOnly into the managed block.
    monkeypatch.setattr(agent, "add_key", lambda k: None)
    monkeypatch.setattr(agent, "remove_key", lambda k: None)
    monkeypatch.setattr(gitident, "ensure_available", lambda: None)
    monkeypatch.setattr(gitident, "set_identity", lambda *a, **k: None)
    result = runner.invoke(app, ["switch", "work"])
    assert result.exit_code == 0
    cfg = (env.ssh / "config").read_text()
    assert "HostName github.com" in cfg
    assert "IdentitiesOnly yes" in cfg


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


def test_switch_no_identity_reports_unchanged(env, monkeypatch):
    other = env.ssh / "id_noident"
    other.write_text("PRIVATE")
    os.chmod(other, 0o600)
    runner.invoke(app, ["add", "noident", "--key", str(other)])  # no git identity
    monkeypatch.setattr(agent, "add_key", lambda k: None)
    monkeypatch.setattr(agent, "remove_key", lambda k: None)

    result = runner.invoke(app, ["switch", "noident"])
    assert result.exit_code == 0
    # Must not look like the identity was emptied — it is explicitly unchanged.
    assert "unchanged" in result.output


def test_switch_unknown_profile(env):
    result = runner.invoke(app, ["switch", "nope"])
    assert result.exit_code == 1
    assert "no such profile" in result.output


def _fake_switch_side_effects(monkeypatch):
    """Stub out ssh-agent and git so a real (non-dry-run) switch stays isolated."""
    monkeypatch.setattr(agent, "add_key", lambda k: None)
    monkeypatch.setattr(agent, "remove_key", lambda k: None)
    monkeypatch.setattr(gitident, "ensure_available", lambda: None)
    monkeypatch.setattr(gitident, "set_identity", lambda *a, **k: None)


@pytest.mark.parametrize("flag", ["--quiet", "-q"])
def test_switch_quiet_prints_nothing_on_success(env, monkeypatch, flag):
    _add_work(env)
    _fake_switch_side_effects(monkeypatch)

    result = runner.invoke(app, ["switch", "work", flag])
    assert result.exit_code == 0, result.output
    assert result.stdout == ""
    assert result.stderr == ""
    # Quiet only hides the summary: the switch itself still happened.
    assert profiles.load_state() == "work"
    assert "IdentityFile" in (env.ssh / "config").read_text()


def test_switch_quiet_still_reports_unknown_profile_on_stderr(env):
    result = runner.invoke(app, ["switch", "nope", "--quiet"])
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "no such profile" in result.stderr


def test_switch_quiet_still_reports_ssh_add_failure_on_stderr(env, monkeypatch):
    _add_work(env)
    _fake_switch_side_effects(monkeypatch)

    def failing_add_key(key):
        raise agent.AgentError("agent refused operation")

    monkeypatch.setattr(agent, "add_key", failing_add_key)

    result = runner.invoke(app, ["switch", "work", "-q"])
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "ssh-add failed: agent refused operation" in result.stderr
    assert profiles.load_state() is None


@pytest.mark.parametrize("profile", ["work", "nope"])
def test_switch_refuses_dry_run_with_quiet(env, profile):
    _add_work(env)

    result = runner.invoke(app, ["switch", profile, "--dry-run", "--quiet"])
    assert result.exit_code == 1
    assert result.stdout == ""
    # Reported before the profile is even looked up, so an unknown profile
    # gets the same message.
    assert "--dry-run and --quiet cannot be used together" in result.stderr
    assert profiles.load_state() is None
    assert not (env.ssh / "config").exists()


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


def test_add_force_overwriting_active_clears_state(env):
    _add_work(env)
    profiles.save_state("work")
    other = env.ssh / "id_force"
    other.write_text("PRIVATE")
    os.chmod(other, 0o600)
    result = runner.invoke(
        app,
        [
            "add",
            "work",
            "--force",
            "--key",
            str(other),
            "--git-name",
            "J",
            "--git-email",
            "j@h.dev",
        ],
    )
    assert result.exit_code == 0
    assert profiles.load_state() is None  # stale active state was cleared
    assert "switch work" in result.output


def test_add_relative_key_stored_absolute(env, monkeypatch, tmp_path):
    # Add with a relative key path from inside ~/.ssh ...
    monkeypatch.chdir(env.ssh)
    result = runner.invoke(app, ["add", "rel", "--key", "id_work"])
    assert result.exit_code == 0
    stored = profiles.load_profiles()["rel"].key
    assert os.path.isabs(stored)
    # ... and it still points to the original file from a different cwd.
    monkeypatch.chdir(tmp_path)
    assert str(profiles.expand_key_path(stored)) == str(env.key)


def test_add_tilde_key_kept_verbatim(env, monkeypatch):
    # Tilde paths stay readable/portable (not rewritten to an absolute path).
    monkeypatch.setenv("HOME", str(env.home))
    runner.invoke(app, ["add", "t", "--key", "~/.ssh/id_work"])
    assert profiles.load_profiles()["t"].key == "~/.ssh/id_work"


def test_edit_active_profile_clears_state(env):
    _add_work(env)
    profiles.save_state("work")
    result = runner.invoke(app, ["edit", "work", "--git-email", "new@co.dev"])
    assert result.exit_code == 0
    assert profiles.load_state() is None  # no longer claims a stale active profile
    assert "switch work" in result.output


def test_edit_inactive_profile_keeps_state(env):
    _add_work(env)
    other = env.ssh / "id_other"
    other.write_text("PRIVATE")
    os.chmod(other, 0o600)
    runner.invoke(
        app,
        [
            "add",
            "personal",
            "--key",
            str(other),
            "--git-name",
            "P",
            "--git-email",
            "p@h.dev",
        ],
    )
    profiles.save_state("personal")
    result = runner.invoke(app, ["edit", "work", "--git-email", "new@co.dev"])
    assert result.exit_code == 0
    assert profiles.load_state() == "personal"  # unrelated active profile untouched


def test_edit_noop_keeps_active_state(env):
    _add_work(env)
    profiles.save_state("work")
    # Re-set the same email -> nothing actually changes -> state stays.
    result = runner.invoke(app, ["edit", "work", "--git-email", "jane@company.com"])
    assert result.exit_code == 0
    assert profiles.load_state() == "work"


def test_failed_switch_rolls_back_new_key_after_editing_active_key(env, monkeypatch):
    # Edit the active profile's key, then a failed switch to a profile using that
    # new key must still roll it back (the bookkeeping must not be fooled by the
    # edited registry).
    _add_work(env)  # key = env.key
    k2 = env.ssh / "id_k2"
    k2.write_text("PRIVATE")
    os.chmod(k2, 0o600)
    runner.invoke(
        app,
        ["add", "p", "--key", str(k2), "--git-name", "P", "--git-email", "p@h.dev"],
    )
    profiles.save_state("work")
    runner.invoke(app, ["edit", "work", "--key", str(k2)])  # active profile edited
    assert profiles.load_state() is None  # state was cleared

    removed: list = []
    monkeypatch.setattr(agent, "add_key", lambda kk: None)
    monkeypatch.setattr(agent, "remove_key", lambda kk: removed.append(str(kk)))
    monkeypatch.setattr(gitident, "ensure_available", lambda: None)

    def boom(*a, **k):
        raise gitident.GitError("simulated git failure")

    monkeypatch.setattr(gitident, "set_identity", boom)

    result = runner.invoke(app, ["switch", "p"])
    assert result.exit_code == 1
    assert str(k2) in removed  # newly added key was correctly rolled back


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


@pytest.mark.parametrize("bad_host", ["a b", "gh\nProxyCommand evil"])
def test_add_rejects_bad_host(env, bad_host):
    result = runner.invoke(app, ["add", "h", "--key", str(env.key), "--host", bad_host])
    assert result.exit_code == 1
    assert "h" not in profiles.load_profiles()


def test_add_rejects_key_with_newline(env):
    result = runner.invoke(
        app, ["add", "k", "--key", str(env.key) + "\nProxyCommand evil"]
    )
    assert result.exit_code == 1


def test_add_partial_empty_identity_rejected(env):
    # --git-name "" is treated as unset -> leaves a partial identity -> rejected.
    result = runner.invoke(
        app,
        ["add", "p", "--key", str(env.key), "--git-name", "", "--git-email", "x@y.dev"],
    )
    assert result.exit_code == 1
    assert "p" not in profiles.load_profiles()


def test_add_both_empty_identity_means_none(env):
    result = runner.invoke(
        app,
        ["add", "p", "--key", str(env.key), "--git-name", "", "--git-email", ""],
    )
    assert result.exit_code == 0
    p = profiles.load_profiles()["p"]
    assert p.git_name is None and p.git_email is None


def test_add_rejects_partial_identity(env):
    result = runner.invoke(
        app, ["add", "p", "--key", str(env.key), "--git-name", "Jane"]
    )
    assert result.exit_code == 1
    assert "both" in result.output.lower()
    assert "p" not in profiles.load_profiles()


def test_edit_rejects_clearing_half_of_identity(env):
    _add_work(env)  # has both name and email
    result = runner.invoke(app, ["edit", "work", "--git-email", ""])
    assert result.exit_code == 1
    # Unchanged on disk.
    assert profiles.load_profiles()["work"].git_email == "jane@company.com"


def test_switch_does_not_drop_old_key_when_add_fails(env, monkeypatch):
    # Two profiles; "work" is currently active.
    _add_work(env)
    other = env.ssh / "id_other"
    other.write_text("PRIVATE")
    os.chmod(other, 0o600)
    runner.invoke(
        app,
        [
            "add",
            "personal",
            "--key",
            str(other),
            "--git-name",
            "P",
            "--git-email",
            "p@h.dev",
        ],
    )
    profiles.save_state("work")

    removed: list = []
    monkeypatch.setattr(agent, "remove_key", lambda k: removed.append(k))

    def boom(*a, **k):
        raise agent.AgentError("simulated add failure")

    monkeypatch.setattr(agent, "add_key", boom)

    result = runner.invoke(app, ["switch", "personal"])
    assert result.exit_code == 1
    # Old key was never removed, and the active profile is unchanged.
    assert removed == []
    assert profiles.load_state() == "work"


def test_switch_preflight_missing_git_never_touches_agent(env, monkeypatch):
    # A profile with a git identity must fail BEFORE the key is added when git
    # is unavailable.
    _add_work(env)  # work has a git identity
    added: list = []
    monkeypatch.setattr(agent, "add_key", lambda k: added.append(k))

    def no_git():
        raise gitident.GitError("git not found on PATH; is git installed?")

    monkeypatch.setattr(gitident, "ensure_available", no_git)

    result = runner.invoke(app, ["switch", "work"])
    assert result.exit_code == 1
    assert "git not found" in result.output
    assert added == []  # agent was never touched
    assert profiles.load_state() is None


def test_switch_rolls_back_when_config_write_fails(env, monkeypatch):
    # add_key + set_identity succeed, but writing ssh config fails -> both must
    # be rolled back and the active profile must not change.
    _add_work(env)  # work: identity + host github.com-work
    other = env.ssh / "id_other"
    other.write_text("PRIVATE")
    os.chmod(other, 0o600)
    runner.invoke(
        app,
        [
            "add",
            "personal",
            "--key",
            str(other),
            "--git-name",
            "P",
            "--git-email",
            "p@h.dev",
            "--host",
            "github.com-personal",
        ],
    )
    profiles.save_state("work")

    removed: list = []
    restored: list = []
    monkeypatch.setattr(agent, "add_key", lambda k: None)
    monkeypatch.setattr(agent, "remove_key", lambda k: removed.append(str(k)))
    monkeypatch.setattr(gitident, "ensure_available", lambda: None)
    monkeypatch.setattr(gitident, "set_identity", lambda *a, **k: None)
    monkeypatch.setattr(
        gitident, "restore_identity", lambda *a, **k: restored.append(True)
    )

    def boom(profile):
        raise OSError("simulated disk full")

    monkeypatch.setattr(cli, "_apply_config", boom)

    result = runner.invoke(app, ["switch", "personal"])
    assert result.exit_code == 1
    assert str(other) in removed  # newly added key was rolled back
    assert restored == [True]  # git identity was restored
    assert profiles.load_state() == "work"  # active profile unchanged


def test_switch_does_not_remove_shared_key_on_failure(env, monkeypatch):
    # "work" and "twin" share the same key file. A failure while switching to
    # twin must not remove the key that was already active for work.
    _add_work(env)
    runner.invoke(
        app,
        [
            "add",
            "twin",
            "--key",
            str(env.key),
            "--git-name",
            "T",
            "--git-email",
            "t@h.dev",
        ],
    )
    profiles.save_state("work")

    removed: list = []
    monkeypatch.setattr(agent, "add_key", lambda k: None)
    monkeypatch.setattr(agent, "remove_key", lambda k: removed.append(str(k)))
    monkeypatch.setattr(gitident, "ensure_available", lambda: None)

    def boom(*a, **k):
        raise gitident.GitError("simulated git failure")

    monkeypatch.setattr(gitident, "set_identity", boom)

    result = runner.invoke(app, ["switch", "twin"])
    assert result.exit_code == 1
    assert str(env.key) not in removed  # shared, previously active key preserved


def test_switch_keeps_shared_key_on_success(env, monkeypatch):
    # Switching between two profiles that share a key must not drop that key.
    _add_work(env)
    runner.invoke(
        app,
        [
            "add",
            "twin",
            "--key",
            str(env.key),
            "--git-name",
            "T",
            "--git-email",
            "t@h.dev",
            "--host",
            "github.com-twin",
        ],
    )
    profiles.save_state("work")

    removed: list = []
    monkeypatch.setattr(agent, "add_key", lambda k: None)
    monkeypatch.setattr(agent, "remove_key", lambda k: removed.append(str(k)))
    monkeypatch.setattr(gitident, "ensure_available", lambda: None)
    monkeypatch.setattr(gitident, "set_identity", lambda *a, **k: None)

    result = runner.invoke(app, ["switch", "twin"])
    assert result.exit_code == 0
    assert str(env.key) not in removed  # old key not dropped (shared with twin)
    assert profiles.load_state() == "twin"


def test_switch_reports_unreadable_config(env):
    _add_work(env)  # host github.com-work
    cfg = env.ssh / "config"
    cfg.write_text("Host x\n")
    os.chmod(cfg, 0o000)
    try:
        result = runner.invoke(app, ["switch", "work"])
        assert result.exit_code == 1
        assert "cannot read" in result.output
    finally:
        os.chmod(cfg, 0o600)


def test_switch_does_not_drop_old_key_when_git_fails(env, monkeypatch):
    # New key adds fine, but setting git identity fails -> the old key must stay
    # and the active profile must not change.
    _add_work(env)
    other = env.ssh / "id_other"
    other.write_text("PRIVATE")
    os.chmod(other, 0o600)
    runner.invoke(
        app,
        [
            "add",
            "personal",
            "--key",
            str(other),
            "--git-name",
            "P",
            "--git-email",
            "p@h.dev",
        ],
    )
    profiles.save_state("work")

    removed: list = []
    monkeypatch.setattr(agent, "add_key", lambda *a, **k: None)
    monkeypatch.setattr(agent, "remove_key", lambda k: removed.append(k))

    def boom(*a, **k):
        raise gitident.GitError("simulated git failure")

    monkeypatch.setattr(gitident, "set_identity", boom)

    result = runner.invoke(app, ["switch", "personal"])
    assert result.exit_code == 1
    # The previously active key must never be dropped on failure. (Compensation
    # may remove the *newly added* key as part of rollback — that's expected.)
    assert str(env.key) not in [str(p) for p in removed]
    assert profiles.load_state() == "work"  # active profile unchanged


def test_doctor_flags_and_fixes_loose_config_dir(env):
    _add_work(env)  # creates ~/.config/sshprofile at 700
    cfg_dir = profiles.config_dir()
    os.chmod(cfg_dir, 0o755)

    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 1
    assert "config dir" in result.output

    result = runner.invoke(app, ["doctor", "--fix"])
    assert result.exit_code == 0
    assert oct(os.stat(cfg_dir).st_mode & 0o777) == oct(0o700)


def test_switch_local_reports_missing_git_not_repo(env, monkeypatch):
    _add_work(env)

    def missing(*a, **k):
        raise gitident.GitError("git not found on PATH; is git installed?")

    monkeypatch.setattr(gitident, "is_inside_work_tree", missing)
    result = runner.invoke(app, ["switch", "work", "--local"])
    assert result.exit_code == 1
    assert "git not found" in result.output
    assert "not inside a git repository" not in result.output


def test_switch_refuses_multi_alias_host(env, monkeypatch):
    _add_work(env)  # host = github.com-work
    # A pre-existing multi-alias block that owns our alias.
    (env.ssh / "config").write_text(
        "Host github.com github.com-work\n    IdentityFile ~/.ssh/shared\n"
    )
    # Stub the agent so we'd notice if it mutated state past the refusal.
    monkeypatch.setattr(agent, "add_key", lambda *a, **k: None)
    monkeypatch.setattr(agent, "remove_key", lambda *a, **k: None)

    result = runner.invoke(app, ["switch", "work"])
    assert result.exit_code == 1
    assert "split" in result.output.lower()
    assert profiles.load_state() is None  # nothing applied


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
