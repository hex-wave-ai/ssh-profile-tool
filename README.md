# sshprofile

A small, safe CLI for managing SSH keys and developer **profiles** (key + git
identity + `~/.ssh/config` host blocks). Built for people who juggle work /
personal / client identities and keep mixing up which key and which
`git user.email` is active.

Switching contexts usually means changing *three* things at once — the SSH key,
the `git user.name`/`user.email`, and the relevant `Host` entry in
`~/.ssh/config`. `sshprofile` treats those as a single switchable unit: a
**profile**.

The tool never reads, prints, copies, or logs private key contents. It deals in
*paths* and manages config — nothing more.

## Requirements

- **Python 3.11+** (uses the stdlib `tomllib` to read TOML)
- `ssh-add` / `ssh-agent` and `git` on `PATH`

## Install

Recommended: install as an isolated CLI with [pipx](https://pipx.pypa.io):

```bash
pipx install --python python3.11 .
```

> `--python` is worth specifying explicitly so pipx doesn't pick up an older
> system interpreter.

For development:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

## Shell completion

Powered by Typer:

```bash
sshprofile --install-completion   # install for your shell
sshprofile --show-completion      # print it to inspect/customize
```

## Commands

| Command                    | Description                                                                      |
| -------------------------- | -------------------------------------------------------------------------------- |
| `sshprofile list`          | List all known profiles and show which is active                                 |
| `sshprofile add`           | Add a new profile (interactive or via flags)                                     |
| `sshprofile switch <name>` | Activate a profile: load its key into the agent, set git identity, update config |
| `sshprofile show <name>`   | Show details of one profile                                                      |
| `sshprofile edit <name>`   | Edit fields of an existing profile                                               |
| `sshprofile rename <a> <b>`| Rename a profile                                                                 |
| `sshprofile remove <name>` | Remove a profile from the registry (does **not** delete the key file)            |
| `sshprofile current`       | Print the currently active profile                                               |
| `sshprofile keys`          | List private keys found under `~/.ssh` (with a safety check)                     |
| `sshprofile doctor`        | Audit `~/.ssh` permissions; `--fix` tightens them to `600`/`700`                 |

### Examples

```bash
# Add a profile interactively
sshprofile add

# Add via flags
sshprofile add work \
  --key ~/.ssh/id_ed25519_work \
  --git-name "Jane Dev" \
  --git-email jane@company.com \
  --host github.com-work

# See everything
sshprofile list

# Preview a switch without changing anything
sshprofile switch work --dry-run

# Switch context (key + git identity + config)
sshprofile switch work

# Who am I right now?
sshprofile current

# Find loose-permission keys and fix them
sshprofile doctor --fix
```

## What `switch` actually does

1. Validates the key exists and has safe permissions (refuses otherwise).
2. Removes the previously active profile's key from `ssh-agent` (unless
   `--no-remove-old`), then adds this profile's key (`ssh-add`; on macOS with
   `--apple-use-keychain`).
3. Sets git identity. By default the **global** `git config user.name/user.email`;
   with `--local` it sets only the current repo (and refuses if you're not inside
   one).
4. Ensures the associated `Host` block exists in `~/.ssh/config` (in place — never
   duplicated), after backing the file up.
5. Records the active profile in the state file.

`--dry-run` prints exactly what each of these steps *would* do — including a diff
of the `~/.ssh/config` change — and applies nothing.

## Configuration & state

- Config file: `~/.config/sshprofile/profiles.toml`
- State (active profile): `~/.config/sshprofile/state.toml`
- Both created `600`, inside a `700` directory.
- `XDG_CONFIG_HOME` is honored when set.

Example `profiles.toml`:

```toml
[profiles.work]
key = "~/.ssh/id_ed25519_work"
git_name = "Jane Dev"
git_email = "jane@company.com"
host = "github.com-work"

[profiles.personal]
key = "~/.ssh/id_ed25519"
git_name = "jane"
git_email = "jane@personal.dev"
host = "github.com"
```

## Safety guarantees

These are enforced in code and covered by tests:

- **Never touch key contents.** The tool works with paths only; `ssh-add` output
  is parsed for fingerprints, never key bytes.
- **Safe permissions.** Files the tool creates end up `600`, directories `700`.
  It refuses to use a private key that is group/world-readable (and `doctor`
  finds and fixes such keys).
- **Backup before any config write.** `~/.ssh/config` is copied to a timestamped
  `.bak-…` and replaced atomically (temp file + `os.replace`), so a hand-edited
  config is never silently destroyed.
- **Idempotent config edits.** Re-adding an existing `Host` block updates it in
  place instead of duplicating; an unchanged switch writes nothing at all.

## Project layout

```
sshprofile/
├── cli.py          # typer app, command definitions
├── profiles.py     # load/save profiles.toml, state.toml
├── ssh_config.py   # safe parse + write of ~/.ssh/config
├── agent.py        # ssh-add wrappers
├── gitident.py     # git config wrappers
└── fsutil.py       # perms checks, atomic write, backups
tests/
├── test_fsutil.py
├── test_profiles.py
├── test_ssh_config.py
└── test_cli.py
```

## Out of scope (v1)

- Generating new keys (`ssh-keygen`).
- Remote/cloud sync of profiles.
- GUI.

## License

MIT — see [LICENSE](LICENSE).
