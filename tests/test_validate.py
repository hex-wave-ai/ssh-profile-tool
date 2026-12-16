"""Tests for profile data validation."""

import os

import pytest

from sshprofile import validate
from sshprofile.profiles import Profile


@pytest.fixture
def good_key(tmp_path):
    key = tmp_path / "id_demo"
    key.write_text("PRIVATE")
    os.chmod(key, 0o600)
    return key


# --- control characters --------------------------------------------------- #


@pytest.mark.parametrize("bad", ["a\nb", "a\rb", "a\tb", "a\x00b", "a\x1bb"])
def test_ensure_no_control_chars_rejects(bad):
    with pytest.raises(validate.ValidationError):
        validate.ensure_no_control_chars(bad, "field")


def test_ensure_no_control_chars_allows_normal():
    validate.ensure_no_control_chars("github.com-work", "field")  # no raise


# --- profile name --------------------------------------------------------- #


@pytest.mark.parametrize("good", ["work", "client-acme", "personal_2.0", "my profile"])
def test_validate_profile_name_accepts_valid(good):
    validate.validate_profile_name(good)  # no raise


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "   ",
        " work",
        "work ",
        "work\nevil",
        "work\revil",
        "work\tevil",
        "work\x00evil",
        "work\x1b[31m",
        "work\x7fevil",
    ],
)
def test_validate_profile_name_rejects_invalid(bad):
    with pytest.raises(validate.ValidationError):
        validate.validate_profile_name(bad)


def test_validate_profile_rejects_invalid_name(good_key):
    with pytest.raises(validate.ValidationError):
        validate.validate_profile(Profile(name="", key=str(good_key)))
    with pytest.raises(validate.ValidationError):
        validate.validate_profile(Profile(name="bad\nname", key=str(good_key)))


# --- host alias ----------------------------------------------------------- #


@pytest.mark.parametrize(
    "bad",
    ["", "a b", "a\tb", "x\ny", "*", "*.internal", "gh?", "!nope", "a[b]", "a/b"],
)
def test_validate_host_alias_rejects(bad):
    with pytest.raises(validate.ValidationError):
        validate.validate_host_alias(bad)


def test_validate_host_alias_accepts_single_token():
    validate.validate_host_alias("github.com-work")  # no raise


# --- key path ------------------------------------------------------------- #


def test_validate_key_path_rejects_empty():
    with pytest.raises(validate.ValidationError):
        validate.validate_key_path("")


def test_validate_key_path_rejects_missing(tmp_path):
    with pytest.raises(validate.ValidationError):
        validate.validate_key_path(str(tmp_path / "nope"))


def test_validate_key_path_rejects_directory(tmp_path):
    with pytest.raises(validate.ValidationError):
        validate.validate_key_path(str(tmp_path))


def test_validate_key_path_rejects_unsafe_perms(good_key):
    os.chmod(good_key, 0o644)
    with pytest.raises(validate.ValidationError):
        validate.validate_key_path(str(good_key))


def test_validate_key_path_rejects_control_char(good_key):
    with pytest.raises(validate.ValidationError):
        validate.validate_key_path(str(good_key) + "\nProxyCommand evil")


def test_validate_key_path_accepts_good(good_key):
    validate.validate_key_path(str(good_key))  # no raise


# --- git identity --------------------------------------------------------- #


def test_validate_git_identity_both_ok():
    validate.validate_git_identity("Jane", "jane@co.dev")


def test_validate_git_identity_neither_ok():
    validate.validate_git_identity(None, None)


@pytest.mark.parametrize(
    "name,email",
    [("Jane", None), (None, "jane@co.dev")],
)
def test_validate_git_identity_partial_rejected(name, email):
    with pytest.raises(validate.ValidationError):
        validate.validate_git_identity(name, email)


@pytest.mark.parametrize(
    "name,email", [("", "jane@co.dev"), ("Jane", ""), ("", ""), (" ", "x@y")]
)
def test_validate_git_identity_rejects_empty(name, email):
    with pytest.raises(validate.ValidationError):
        validate.validate_git_identity(name, email)


# --- whole profile -------------------------------------------------------- #


def test_validate_profile_ok(good_key):
    profile = Profile(
        name="work",
        key=str(good_key),
        git_name="Jane",
        git_email="jane@co.dev",
        host="github.com-work",
    )
    validate.validate_profile(profile)  # no raise


def test_validate_profile_rejects_partial_identity(good_key):
    profile = Profile(name="work", key=str(good_key), git_name="Jane")
    with pytest.raises(validate.ValidationError):
        validate.validate_profile(profile)


# --- hostname ------------------------------------------------------------- #


def test_validate_hostname_ok():
    validate.validate_hostname("github.com")


@pytest.mark.parametrize("bad", ["", "a b", "git\nhub", 'git"hub.com'])
def test_validate_hostname_rejects(bad):
    with pytest.raises(validate.ValidationError):
        validate.validate_hostname(bad)


def test_validate_profile_rejects_double_quote_key_only_with_host(tmp_path):
    key = tmp_path / 'we"ird'
    key.write_text("x")
    os.chmod(key, 0o600)
    # With a host the key path would be written to ssh config -> rejected.
    with pytest.raises(validate.ValidationError):
        validate.validate_profile(Profile(name="x", key=str(key), host="github.com-x"))
    # Without a host the quote is harmless (key only reaches ssh-add argv).
    validate.validate_profile(Profile(name="x", key=str(key)))  # no raise


def test_validate_profile_quote_check_uses_expanded_path(tmp_path, monkeypatch):
    weird = tmp_path / 'we"ird'
    weird.mkdir()
    key = weird / "id"
    key.write_text("x")
    os.chmod(key, 0o600)
    monkeypatch.setenv("KDIR", str(weird))

    # The stored string has no quote — it only appears after $VAR expansion.
    profile = Profile(name="x", key="$KDIR/id", host="github.com-x")
    assert '"' not in profile.key
    with pytest.raises(validate.ValidationError):
        validate.validate_profile(profile)


def test_validate_profile_hostname_requires_host(good_key):
    profile = Profile(name="work", key=str(good_key), hostname="github.com")
    with pytest.raises(validate.ValidationError):
        validate.validate_profile(profile)


def test_validate_profile_host_and_hostname_ok(good_key):
    profile = Profile(
        name="work", key=str(good_key), host="github.com-work", hostname="github.com"
    )
    validate.validate_profile(profile)  # no raise
