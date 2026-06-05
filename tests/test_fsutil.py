"""Tests for the fsutil safety foundation."""

import os
import stat

import pytest

from sshprofile import fsutil


def _perms(path):
    return stat.S_IMODE(os.stat(path).st_mode)


def test_atomic_write_sets_600_and_content(tmp_path):
    target = tmp_path / "state.toml"
    fsutil.atomic_write(target, "hello = 1\n")
    assert target.read_text() == "hello = 1\n"
    assert _perms(target) == 0o600


def test_atomic_write_replaces_in_place_without_temp_residue(tmp_path):
    target = tmp_path / "f.txt"
    fsutil.atomic_write(target, "first")
    fsutil.atomic_write(target, "second")
    assert target.read_text() == "second"
    # No leftover temp files in the directory.
    leftovers = [p.name for p in tmp_path.iterdir() if p.name != "f.txt"]
    assert leftovers == []


def test_atomic_write_leaves_original_on_failure(tmp_path):
    target = tmp_path / "f.txt"
    fsutil.atomic_write(target, "original")

    class Boom:
        def __str__(self):
            raise RuntimeError("cannot stringify")

    # Passing non-str data makes the write fail mid-way; original must survive.
    with pytest.raises(Exception):
        fsutil.atomic_write(target, Boom())  # type: ignore[arg-type]
    assert target.read_text() == "original"
    leftovers = [p.name for p in tmp_path.iterdir() if p.name != "f.txt"]
    assert leftovers == []


def test_ensure_dir_is_700(tmp_path):
    d = tmp_path / "cfg"
    fsutil.ensure_dir(d)
    assert d.is_dir()
    assert _perms(d) == 0o700


def test_backup_file_creates_timestamped_copy(tmp_path):
    target = tmp_path / "config"
    target.write_text("Host x\n")
    backup = fsutil.backup_file(target)
    assert backup is not None
    assert backup.exists()
    assert backup.read_text() == "Host x\n"
    assert ".bak-" in backup.name
    # Original is untouched.
    assert target.read_text() == "Host x\n"


def test_backup_missing_file_returns_none(tmp_path):
    assert fsutil.backup_file(tmp_path / "nope") is None


def test_backup_forces_0600_even_from_world_readable(tmp_path):
    target = tmp_path / "config"
    target.write_text("Host x\n")
    os.chmod(target, 0o644)  # world-readable source
    backup = fsutil.backup_file(target)
    assert backup is not None
    assert _perms(backup) == 0o600  # backup is locked down regardless


def test_ensure_dir_does_not_touch_existing_perms(tmp_path):
    existing = tmp_path / "ssh"
    existing.mkdir(mode=0o755)
    os.chmod(existing, 0o755)  # ensure exact bits despite umask
    fsutil.ensure_dir(existing)
    assert _perms(existing) == 0o755  # left untouched, no silent 700


def test_ensure_dir_sets_700_on_creation(tmp_path):
    fresh = tmp_path / "newdir"
    fsutil.ensure_dir(fresh)
    assert _perms(fresh) == 0o700


def test_ensure_dir_chmod_existing_tightens_own_dir(tmp_path):
    own = tmp_path / "sshprofile"
    own.mkdir(mode=0o755)
    os.chmod(own, 0o755)
    fsutil.ensure_dir(own, chmod_existing=True)
    assert _perms(own) == 0o700  # our own dir is tightened


def test_ensure_dir_rejects_non_directory(tmp_path):
    not_a_dir = tmp_path / "afile"
    not_a_dir.write_text("x")
    with pytest.raises(NotADirectoryError):
        fsutil.ensure_dir(not_a_dir)


def test_is_group_or_world_accessible(tmp_path):
    safe = tmp_path / "safe"
    safe.write_text("x")
    os.chmod(safe, 0o600)
    assert not fsutil.is_group_or_world_accessible(safe)

    loose = tmp_path / "loose"
    loose.write_text("x")
    os.chmod(loose, 0o644)
    assert fsutil.is_group_or_world_accessible(loose)


def test_require_safe_key_perms(tmp_path):
    key = tmp_path / "id_demo"
    key.write_text("not-a-real-key")

    os.chmod(key, 0o600)
    fsutil.require_safe_key_perms(key)  # should not raise

    os.chmod(key, 0o644)
    with pytest.raises(fsutil.UnsafePermissionsError):
        fsutil.require_safe_key_perms(key)


def test_require_safe_key_perms_missing(tmp_path):
    with pytest.raises(FileNotFoundError):
        fsutil.require_safe_key_perms(tmp_path / "ghost")
