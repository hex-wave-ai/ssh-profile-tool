"""Rollback behavior for git identity writes (needs a real git binary)."""

import shutil
import subprocess

import pytest

from sshprofile import gitident

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not available")


@pytest.fixture
def git_home(tmp_path, monkeypatch):
    """Isolate global git config inside a temp HOME."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    return tmp_path


@pytest.fixture
def fail_email_set(monkeypatch):
    """Make only the `git config --global user.email <value>` write fail."""
    real_run = subprocess.run

    def fake_run(cmd, *args, **kwargs):
        # The SET form is [..., "user.email", value]; get/unset put a flag at [3].
        if len(cmd) >= 5 and cmd[3] == "user.email":
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="boom")
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", fake_run)


def test_rollback_unsets_name_when_previously_absent(git_home, fail_email_set):
    # No prior identity -> name gets unset on rollback.
    with pytest.raises(gitident.GitError):
        gitident.set_identity("New Name", "new@co.dev", scope="global")
    assert gitident.get_identity("global") == (None, None)


def test_rollback_restores_previous_name(git_home, monkeypatch):
    # Seed prior identity with real git first.
    subprocess.run(["git", "config", "--global", "user.name", "Old Name"], check=True)
    subprocess.run(
        ["git", "config", "--global", "user.email", "old@co.dev"], check=True
    )

    # Now patch so the email write fails.
    real_run = subprocess.run

    def fake_run(cmd, *args, **kwargs):
        if len(cmd) >= 5 and cmd[3] == "user.email":
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="boom")
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", fake_run)

    with pytest.raises(gitident.GitError):
        gitident.set_identity("New Name", "new@co.dev", scope="global")

    # Name restored to the previous value; email never changed.
    assert gitident.get_identity("global") == ("Old Name", "old@co.dev")
