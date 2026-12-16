"""Tests for the profile registry and active-profile state."""

import os
import stat

import pytest

from sshprofile import profiles


@pytest.fixture
def config_home(tmp_path, monkeypatch):
    """Point XDG_CONFIG_HOME at a temp dir so we never touch the real config."""
    home = tmp_path / "xdg"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    return home


def test_config_dir_honors_xdg(config_home):
    assert profiles.config_dir() == config_home / "sshprofile"


def test_save_and_load_round_trip(config_home):
    registry = {
        "work": profiles.Profile(
            name="work",
            key="~/.ssh/id_work",
            git_name="Jane Dev",
            git_email="jane@company.com",
            host="github.com-work",
            hostname="github.com",
        ),
        "personal": profiles.Profile(name="personal", key="~/.ssh/id_ed25519"),
    }
    profiles.save_profiles(registry)

    loaded = profiles.load_profiles()
    assert set(loaded) == {"work", "personal"}
    assert loaded["work"] == registry["work"]
    assert loaded["work"].hostname == "github.com"
    # Optional fields omitted when unset.
    assert loaded["personal"].git_name is None
    assert loaded["personal"].host is None
    assert loaded["personal"].hostname is None


def test_saved_files_have_safe_perms(config_home):
    profiles.save_profiles({"a": profiles.Profile(name="a", key="~/.ssh/k")})
    profiles.save_state("a")
    assert stat.S_IMODE(os.stat(profiles.profiles_path()).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(profiles.state_path()).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(profiles.config_dir()).st_mode) == 0o700


def test_save_tightens_preexisting_loose_config_dir(config_home):
    # A config dir that already exists with loose perms must be tightened to 700
    # when we write to it (it is the tool's own directory).
    cfg = profiles.config_dir()
    cfg.mkdir(parents=True)
    os.chmod(cfg, 0o755)
    profiles.save_profiles({"a": profiles.Profile(name="a", key="~/.ssh/k")})
    assert stat.S_IMODE(os.stat(cfg).st_mode) == 0o700


def test_load_missing_returns_empty(config_home):
    assert profiles.load_profiles() == {}
    assert profiles.load_state() is None


def test_load_profiles_corrupt_toml_raises_config_error(config_home):
    cfg = profiles.config_dir()
    cfg.mkdir(parents=True)
    (cfg / "profiles.toml").write_text("this is not valid = [[[ toml")
    with pytest.raises(profiles.ConfigError):
        profiles.load_profiles()


def test_load_profiles_missing_key_raises_config_error(config_home):
    cfg = profiles.config_dir()
    cfg.mkdir(parents=True)
    (cfg / "profiles.toml").write_text("[profiles.work]\ngit_name = 'x'\n")
    with pytest.raises(profiles.ConfigError):
        profiles.load_profiles()


def test_load_state_corrupt_toml_raises_config_error(config_home):
    cfg = profiles.config_dir()
    cfg.mkdir(parents=True)
    (cfg / "state.toml").write_text("active = [[[")
    with pytest.raises(profiles.ConfigError):
        profiles.load_state()


@pytest.mark.parametrize(
    "bad_toml",
    [
        "[profiles.work]\nkey = 123\n",
        "[profiles.work]\nkey = true\n",
        "[profiles.work]\nkey = ['~/.ssh/id']\n",
        "[profiles.work]\nkey = { path = '~/.ssh/id' }\n",
        "[profiles.work]\nkey = '~/.ssh/id'\ngit_name = 42\n",
        "[profiles.work]\nkey = '~/.ssh/id'\ngit_email = false\n",
        "[profiles.work]\nkey = '~/.ssh/id'\nhost = ['github.com']\n",
        "[profiles.work]\nkey = '~/.ssh/id'\nhostname = 99\n",
        '[profiles.""]\nkey = "~/.ssh/id"\n',
        '[profiles." work "]\nkey = "~/.ssh/id"\n',
        '[profiles."bad\\nname"]\nkey = "~/.ssh/id"\n',
    ],
)
def test_load_profiles_rejects_invalid_types_or_names(config_home, bad_toml):
    cfg = profiles.config_dir()
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "profiles.toml").write_text(bad_toml)
    with pytest.raises(profiles.ConfigError):
        profiles.load_profiles()


@pytest.mark.parametrize(
    "bad_state",
    [
        "active = 123\n",
        "active = true\n",
        "active = ['work']\n",
    ],
)
def test_load_state_rejects_non_string_active(config_home, bad_state):
    cfg = profiles.config_dir()
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "state.toml").write_text(bad_state)
    with pytest.raises(profiles.ConfigError):
        profiles.load_state()


def test_load_state_empty_string_returns_none(config_home):
    cfg = profiles.config_dir()
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "state.toml").write_text('active = ""\n')
    assert profiles.load_state() is None


def test_state_round_trip_and_clear(config_home):
    profiles.save_state("work")
    assert profiles.load_state() == "work"
    profiles.save_state(None)
    assert profiles.load_state() is None


def test_expand_key_path(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    expanded = profiles.expand_key_path("~/.ssh/id_demo")
    assert str(expanded) == str(tmp_path / ".ssh" / "id_demo")
