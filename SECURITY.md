# Security Policy

`sshprofile` operates adjacent to sensitive developer credentials — SSH key
paths, `~/.ssh/config`, `ssh-agent`, and `git` author configuration. Security
and predictability are primary design constraints of this project.

## Supported Versions

| Version | Supported |
| ------- | --------- |
| `0.1.x` | Yes       |
| `< 0.1` | No        |

## Reporting a Vulnerability

**Please do not report security vulnerabilities through public GitHub issues,
discussions, or pull requests.**

Instead, use one of the following private channels:

1. **GitHub Private Vulnerability Reporting (preferred):**
   Submit an advisory directly at
   <https://github.com/hex-wave-ai/ssh-profile-tool/security/advisories/new>.
2. **Email:**
   Send a report to **nakonechniy10@gmail.com** with `[SECURITY] sshprofile:` in
   the subject line.

When reporting, please include:

- The affected `sshprofile` version (or commit hash), Python version, and OS.
- Minimal steps or a proof-of-concept reproducing the issue.
- The potential security impact (e.g., config directive injection, unsafe file
  permissions, unintended state mutation).
- **Never attach real private keys or sensitive host configurations.**

### Response Timeline

- **Acknowledgment:** within **72 hours** of receiving the report.
- **Initial triage & status update:** within **7 days**.
- **Fix & coordinated disclosure:** once a patch is verified and published, we
  will coordinate public disclosure and credit the reporter (unless anonymity is
  requested).

---

## Security Model & Safety Guarantees

The guarantees below are enforced in the codebase and verified by the automated
test suite:

### 1. Zero Private Key Material Access

- **Paths only, never key bytes:** `sshprofile` never opens, reads, copies,
  parses, logs, or prints the contents of private key files.
- **Safe key discovery:** `sshprofile keys` and `sshprofile doctor` identify
  candidate keys solely by filename heuristics, sibling `.pub` existence, and
  `os.stat()` permission bits.
- **Argument-injection protection on `ssh-add`:** key paths are expanded to
  absolute paths and passed strictly after an `--` option terminator
  (`ssh-add [...] -- /abs/path/to/key`), ensuring a dash-prefixed filename can
  never be interpreted as an `ssh-add` flag.

### 2. File Permissions & Directory Hygiene

- **Strict refusal on loose keys:** `sshprofile` refuses to add or activate any
  private key with group or world access bits set (`mode & 0o077 != 0`),
  matching OpenSSH's own permission requirement.
- **Locked-down writes:** every file created or updated by `sshprofile`
  (`profiles.toml`, `state.toml`, `~/.ssh/config`, and config backups) is
  written with mode `0600` (`rw-------`).
- **Config directory isolation:** the tool's own directory
  (`~/.config/sshprofile`, or `$XDG_CONFIG_HOME/sshprofile`) is created and
  enforced at mode `0700` (`rwx------`).
- **No silent `chmod` on user directories:** pre-existing user-owned directories
  such as `~/.ssh` are never silently re-permissioned during normal commands.
  Auditing and tightening permissions on `~/.ssh`, `~/.ssh/config`, and keys is
  explicit via `sshprofile doctor` and `sshprofile doctor --fix`.

### 3. Safe `~/.ssh/config` Handling & Injection Defenses

- **Control-character rejection:** all profile fields (`key`, `host`,
  `hostname`, `git_name`, `git_email`) reject ASCII control characters
  (`0x00`–`0x1F`, including `\n`, `\r`, `\t`) and `DEL` (`0x7F`), preventing
  newline or directive injection into `~/.ssh/config` or `git config`. These
  checks run both when saving a profile (`add`/`edit`) and again before writing
  `~/.ssh/config` (`switch`), defending against hand-edited `profiles.toml`
  files.
- **Concrete single-token `Host` aliases:** a profile's `host` alias must match
  `^[A-Za-z0-9._-]+$`. Whitespace and OpenSSH wildcard/negation metacharacters
  (`*`, `?`, `!`, `[`) are rejected so a profile can never target `Host *` or
  inject extra tokens onto a `Host` line.
- **Quote safety:** values containing `"` are rejected for host-block directives
  because OpenSSH's config syntax has no escape for a literal double quote.
  Paths containing spaces are safely wrapped in double quotes.
- **Multi-alias protection:** `sshprofile` refuses to modify a `Host` block
  whose header lists multiple aliases (e.g., `Host github.com github.com-work`)
  so switching one profile never alters options for unrelated hosts.
- **Timestamped `0600` backups & atomic replacement:** before modifying
  `~/.ssh/config`, `sshprofile` creates a sibling `.bak-YYYYMMDD-HHMMSS` backup
  forced to `0600` (even if the source file had looser permissions) and writes
  the updated config via a same-directory temporary file, `flush()`,
  `os.fsync()`, `chmod(0600)`, and atomic `os.replace()`.
  - *Note for symlinked dotfiles:* because `os.replace()` atomically replaces
    the directory entry, if `~/.ssh/config` is a symbolic link (for example,
    managed by GNU Stow, chezmoi, or Nix Home Manager), updating a `Host` block
    will replace the symlink with a regular file. If you manage `~/.ssh/config`
    via symlinks, omit `host` on your profiles so `switch` leaves
    `~/.ssh/config` untouched.

### 4. Transactional `switch` with Rollback

- `sshprofile switch` validates the target profile, checks `git` availability
  (when an identity is configured), and verifies `~/.ssh/config` updatability
  *before* making any change.
- The new key is loaded into `ssh-agent` before the previous profile's key is
  removed, and shared keys across profiles are preserved.
- If any step fails mid-switch, previously applied steps (newly loaded key,
  `git config` changes, and `~/.ssh/config` edits) are rolled back
  automatically.

---

## Threat Model Boundaries

`sshprofile` runs in user space with the privileges of the invoking user. Its
security controls protect against accidental misconfiguration, mixed commit
identities, config corruption, overly permissive file modes, and injection via
malformed profile fields.

The following are outside `sshprofile`'s threat model:

- An already-compromised local user account, root access, or malicious processes
  running under the same UID.
- Compromised `ssh-agent`, `ssh-add`, or `git` binaries on the user's `PATH`.
- Protecting private key passphrases (passphrase prompts are handled directly by
  OpenSSH's `ssh-add` and the OS keychain).
