"""Tests for the comment-preserving ssh config parser/writer."""

import os
import stat

import pytest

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
    # A concrete host block lacking an IdentityFile gets one inserted in place,
    # preserving its existing options.
    config = ssh_config.parse("Host plain\n    HostName plain.example.com\n")
    ssh_config.upsert_host(config, "plain", identity_file="~/.ssh/id_int")
    rendered = config.render()
    assert rendered.count("Host plain") == 1
    block = ssh_config.parse(rendered).find_host("plain")
    assert block.get_option("IdentityFile") == "~/.ssh/id_int"
    assert block.get_option("HostName") == "plain.example.com"


@pytest.mark.parametrize("bad_alias", ["*", "*.internal", "gh?", "!nope", "a[b]"])
def test_upsert_rejects_pattern_alias(bad_alias):
    from sshprofile.validate import ValidationError

    config = ssh_config.parse("")
    with pytest.raises(ValidationError):
        ssh_config.upsert_host(config, bad_alias, identity_file="~/.ssh/k")
    assert config.render() == ""


def test_upsert_writes_identities_only():
    config = ssh_config.parse("")
    ssh_config.upsert_host(config, "gh", identity_file="/tmp/id")
    assert "IdentitiesOnly yes" in config.render()


def test_empty_config_then_first_host():
    config = ssh_config.parse("")
    ssh_config.upsert_host(config, "only", identity_file="~/.ssh/id_only")
    rendered = config.render()
    reparsed = ssh_config.parse(rendered)
    assert reparsed.find_host("only").get_option("IdentityFile") == "~/.ssh/id_only"


MULTI_ALIAS = """\
Host github.com github.com-work
    HostName github.com
    IdentityFile ~/.ssh/id_shared
"""


def test_upsert_refuses_multi_alias_block():
    config = ssh_config.parse(MULTI_ALIAS)
    with pytest.raises(ssh_config.MultiAliasError) as excinfo:
        ssh_config.upsert_host(
            config, "github.com-work", identity_file="~/.ssh/id_work"
        )
    # Nothing was mutated.
    assert config.render() == MULTI_ALIAS
    assert "github.com" in excinfo.value.aliases
    assert "github.com-work" in excinfo.value.aliases


def test_upsert_rejects_multi_token_alias_directly():
    # CLI validation blocks this, but upsert_host must defend itself too.
    from sshprofile.validate import ValidationError

    config = ssh_config.parse("")
    with pytest.raises(ValidationError):
        ssh_config.upsert_host(config, "a b", identity_file="~/.ssh/k")
    assert config.render() == ""  # nothing written


def test_upsert_quotes_identity_file_with_spaces():
    config = ssh_config.parse("")
    ssh_config.upsert_host(config, "h", identity_file="/tmp/my key/id_demo")
    rendered = config.render()
    assert 'IdentityFile "/tmp/my key/id_demo"' in rendered
    # The quoted value round-trips and re-upserting is idempotent.
    reparsed = ssh_config.parse(rendered)
    second = ssh_config.upsert_host(reparsed, "h", identity_file="/tmp/my key/id_demo")
    assert second is False


def test_upsert_does_not_quote_plain_path():
    config = ssh_config.parse("")
    ssh_config.upsert_host(config, "h", identity_file="/tmp/id_demo")
    assert "IdentityFile /tmp/id_demo" in config.render()
    assert '"' not in config.render()


def test_upsert_rejects_double_quote_in_identity():
    # A double quote in a path cannot be represented safely in ssh config.
    from sshprofile.validate import ValidationError

    config = ssh_config.parse("")
    with pytest.raises(ValidationError):
        ssh_config.upsert_host(config, "h", identity_file='/tmp/we"ird/id')
    assert config.render() == ""  # nothing written


@pytest.mark.parametrize("field", ["alias", "identity", "hostname"])
def test_upsert_rejects_control_chars(field):
    config = ssh_config.parse("")
    kwargs = {"alias": "host", "identity_file": "~/.ssh/k", "hostname": "github.com"}
    if field == "alias":
        kwargs["alias"] = "ho\nst"
    elif field == "identity":
        kwargs["identity_file"] = "~/.ssh/k\nProxyCommand evil"
    else:
        kwargs["hostname"] = "git\nhub.com"
    alias = kwargs.pop("alias")
    from sshprofile.validate import ValidationError

    with pytest.raises(ValidationError):
        ssh_config.upsert_host(config, alias, **kwargs)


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
