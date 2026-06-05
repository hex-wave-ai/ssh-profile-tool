"""Missing-binary handling for the ssh-add and git wrappers."""

import subprocess

import pytest

from sshprofile import agent, gitident


@pytest.fixture
def no_binary(monkeypatch):
    """Make every subprocess.run raise FileNotFoundError (binary not on PATH)."""

    def raise_missing(*args, **kwargs):
        raise FileNotFoundError(2, "No such file or directory")

    monkeypatch.setattr(subprocess, "run", raise_missing)


# --- agent ---------------------------------------------------------------- #


def test_add_key_missing_ssh_add_raises_agent_error(no_binary):
    with pytest.raises(agent.AgentError) as excinfo:
        agent.add_key("/some/key")
    assert "ssh-add not found" in str(excinfo.value)


def test_remove_key_missing_is_silent(no_binary):
    agent.remove_key("/some/key")  # best-effort cleanup, must not raise


def test_add_key_uses_option_terminator(monkeypatch):
    # A dash-prefixed key path must reach ssh-add after "--", never as a flag.
    captured = {}

    def fake_run(cmd):
        captured["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(agent, "_run", fake_run)
    agent.add_key("/tmp/-D")
    cmd = captured["cmd"]
    assert "--" in cmd
    assert cmd[-1] == "/tmp/-D"
    assert cmd.index("--") == len(cmd) - 2  # path is the only thing after "--"


def test_remove_key_uses_option_terminator(monkeypatch):
    captured = {}

    def fake_run(cmd):
        captured["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(agent, "_run", fake_run)
    agent.remove_key("/tmp/-D")
    cmd = captured["cmd"]
    assert cmd[:2] == ["ssh-add", "-d"]
    assert "--" in cmd and cmd[-1] == "/tmp/-D"


def test_loaded_fingerprints_missing_degrades(no_binary):
    assert agent.loaded_fingerprints() == []


def test_is_agent_available_missing_degrades(no_binary):
    assert agent.is_agent_available() is False


# --- gitident ------------------------------------------------------------- #


def test_set_identity_missing_git_raises_git_error(no_binary):
    with pytest.raises(gitident.GitError) as excinfo:
        gitident.set_identity("Jane", "jane@co.dev", scope="global")
    assert "git not found" in str(excinfo.value)


def test_ensure_available_missing_raises(no_binary):
    with pytest.raises(gitident.GitError) as excinfo:
        gitident.ensure_available()
    assert "git not found" in str(excinfo.value)


def test_set_identity_rollback_does_not_mask_original_error(monkeypatch):
    # name write succeeds, email write fails, and the rollback unset *also*
    # fails. The user must still see the original email failure, not the unset's.
    def fake_run(cmd):
        if cmd[:2] == ["git", "config"]:
            if "--get" in cmd:
                return subprocess.CompletedProcess(cmd, 1, "", "")  # no prior value
            if "--unset" in cmd:
                raise gitident.GitError("UNSET_BOOM")
            if cmd[3] == "user.email":
                return subprocess.CompletedProcess(cmd, 1, "", "EMAIL_BOOM")
            return subprocess.CompletedProcess(cmd, 0, "", "")  # user.name set OK
        return subprocess.CompletedProcess(cmd, 0, "true", "")

    monkeypatch.setattr(gitident, "_run", fake_run)

    with pytest.raises(gitident.GitError) as excinfo:
        gitident.set_identity("New", "new@co.dev", scope="global")
    assert "EMAIL_BOOM" in str(excinfo.value)
    assert "UNSET_BOOM" not in str(excinfo.value)


def test_get_identity_missing_degrades(no_binary):
    assert gitident.get_identity("global") == (None, None)


def test_is_inside_work_tree_missing_raises(no_binary):
    # Must NOT be swallowed: callers need to tell "git missing" apart from
    # "not inside a repo".
    with pytest.raises(gitident.GitError) as excinfo:
        gitident.is_inside_work_tree()
    assert "git not found" in str(excinfo.value)
