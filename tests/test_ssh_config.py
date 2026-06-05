"""Tests for the comment-preserving ssh config parser/writer."""

import os
import stat

from sshprofile import ssh_config

# A deliberately messy config: leading comment, a global option in the
# preamble, mixed indentation (tabs + spaces), inline comments, blank lines,
# and a Match block we must never disturb.
MESSY = """\
# my ssh config
# managed partly by hand

Host github.com-work
\tHostName github.com
\tUser git
    IdentityFile ~/.ssh/id_work

# personal stuff below
Host github.com-personal
    HostName github.com
    IdentityFile ~/.ssh/id_personal  # the old one

Host *.internal
    ProxyJump bastion

Match host bastion
    ForwardAgent yes
"""


def test_round_trip_is_byte_for_byte():
    config = ssh_config.parse(MESSY)
    assert config.render() == MESSY


def test_parse_finds_hosts_and_aliases():
    config = ssh_config.parse(MESSY)
    aliases = [a for b in config.blocks if b.is_host for a in b.aliases]
    assert aliases == ["github.com-work", "github.com-personal", "*.internal"]
    # The Match block is captured but reports no host aliases.
    match_blocks = [b for b in config.blocks if not b.is_host]
    assert len(match_blocks) == 1


def test_upsert_existing_updates_in_place_not_duplicate():
    config = ssh_config.parse(MESSY)
    changed = ssh_config.upsert_host(
        config, "github.com-work", identity_file="~/.ssh/id_work_v2"
    )
    assert changed is True

    rendered = config.render()
    # Still exactly one block for this alias.
    assert rendered.count("Host github.com-work") == 1
    # IdentityFile value swapped, original indentation/keyword preserved.
    assert "IdentityFile ~/.ssh/id_work_v2" in rendered
    assert "IdentityFile ~/.ssh/id_work\n" not in rendered
    # Untouched neighbours and comments survive.
    assert "# personal stuff below" in rendered
    assert "ProxyJump bastion" in rendered
    assert "ForwardAgent yes" in rendered


def test_upsert_is_idempotent():
    config = ssh_config.parse(MESSY)
    ssh_config.upsert_host(config, "github.com-work", identity_file="~/.ssh/id_work")
    # Value already matches → no change reported.
    second = ssh_config.upsert_host(
        config, "github.com-work", identity_file="~/.ssh/id_work"
    )
    assert second is False


def test_upsert_new_host_appends_block():
    config = ssh_config.parse(MESSY)
    changed = ssh_config.upsert_host(
        config,
        "github.com-client",
        hostname="github.com",
        identity_file="~/.ssh/id_client",
    )
    assert changed is True
    rendered = config.render()
    assert "Host github.com-client" in rendered
    assert "HostName github.com" in rendered
    assert "AddKeysToAgent yes" in rendered
    assert "IdentityFile ~/.ssh/id_client" in rendered
    # Original blocks remain present and singular.
    assert rendered.count("Host github.com-work") == 1
    # New block parses back cleanly.
    assert ssh_config.parse(rendered).find_host("github.com-client") is not None


def test_upsert_adds_identityfile_when_missing():
    config = ssh_config.parse(MESSY)
    # *.internal has no IdentityFile; adding one should insert a line, not a block.
    ssh_config.upsert_host(config, "*.internal", identity_file="~/.ssh/id_int")
    rendered = config.render()
    assert rendered.count("Host *.internal") == 1
    block = ssh_config.parse(rendered).find_host("*.internal")
    assert block.get_option("IdentityFile") == "~/.ssh/id_int"
    assert block.get_option("ProxyJump") == "bastion"


def test_empty_config_then_first_host():
    config = ssh_config.parse("")
    ssh_config.upsert_host(config, "only", identity_file="~/.ssh/id_only")
    rendered = config.render()
    reparsed = ssh_config.parse(rendered)
    assert reparsed.find_host("only").get_option("IdentityFile") == "~/.ssh/id_only"


def test_write_backs_up_and_writes_atomically(tmp_path):
    path = tmp_path / "config"
    path.write_text(MESSY)
    os.chmod(path, 0o600)

    config = ssh_config.load(path)
    ssh_config.upsert_host(config, "github.com-work", identity_file="~/.ssh/id_new")
    backup = ssh_config.write(path, config)

    assert backup is not None and backup.exists()
    assert backup.read_text() == MESSY  # backup holds the pre-edit content
    assert "IdentityFile ~/.ssh/id_new" in path.read_text()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
