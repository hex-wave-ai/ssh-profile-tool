# Roadmap

`sshprofile` treats an SSH key, a git identity, and a `~/.ssh/config` host block
as one switchable **profile**. This file tracks what's shipped and what's next.

Have a request or found a bug? Please open an issue:
<https://github.com/hex-wave-ai/ssh-profile-tool/issues>.

## v0.1 — shipped

The current release is feature-complete for day-to-day use and covered by an
automated test suite. It manages *existing* keys only — it never reads, copies,
or generates private key material.

**Commands**

| Command | Purpose |
| --- | --- |
| `list` | List profiles, mark the active one |
| `add` | Add a profile (interactive or via flags) |
| `show` | Show one profile's details |
| `current` | Print the active profile |
| `remove` | Drop a profile (leaves the key file alone) |
| `rename` | Rename a profile |
| `edit` | Change profile fields (clears active state if it was active) |
| `keys` | List private keys under `~/.ssh` (no contents read) |
| `doctor [--fix]` | Audit/repair permissions on `~/.ssh`, its config, and the tool's own dir |
| `switch [--local/--global] [--dry-run] [--no-remove-old]` | Atomically load the key, set git identity, and update the host block |

**Safety guarantees (enforced + tested)**

- Never reads or emits private key bytes — paths only.
- `600`/`700` permissions; timestamped backup + atomic replace for `~/.ssh/config`.
- Idempotent host-block edits; refuses to touch multi-alias `Host` lines.
- Input validation: rejects control characters, whitespace/pattern host aliases
  (`*`, `?`, `!`), and partial git identities (both name+email or neither).
- `ssh-add` gets absolute paths after a `--` terminator (no option injection).
- Managed blocks write `IdentitiesOnly yes` (so the chosen key is the one used)
  and, when `--hostname` is given, a `HostName` so the alias actually resolves.
- `switch` is all-or-nothing: any failure rolls back the key, git identity, and
  config changes.
- Friendly errors when `git` / `ssh-add` are missing or when
  `profiles.toml` / `state.toml` is corrupt; shell completion built in.

## Planned

### v0.2 — quality of life
- `import`: scan an existing `~/.ssh/config` and key pairs into profiles.
- `show`/`keys`: display key fingerprints (via `ssh-keygen -lf`, no private bytes).
- `switch`: optional post-switch summary / `--quiet`.
- `switch --no-config`: a git-identity-only switch that never touches
  `~/.ssh/config`, even when the profile sets a `host`. Useful when you maintain
  your SSH config by hand and only want sshprofile to flip the git author
  identity (and agent). Today the equivalent is simply leaving `host` unset; this
  flag makes the intent explicit per-invocation.
- Full managed-block reconciliation: when `host`/`hostname` is cleared, remove
  the now-stale `HostName`/block from `~/.ssh/config` (today it is left for the
  user to clean up by hand).

### v0.3 — key lifecycle
- `keygen`: create a new `ed25519` key and a profile in one step.
- Support more than one `IdentityFile` per profile.

### v0.4 — commit signing
- Optional `user.signingkey` + `commit.gpgsign` / `gpg.format = ssh` per profile.

### Later / under consideration
- Per-repo auto-switch (a `direnv`-style hook).
- Encrypted remote/cloud sync of the profile registry.
- A TUI/GUI front end.

## Explicitly out of scope
- Storing, copying, or printing private key material.
- Managing key passphrases.
