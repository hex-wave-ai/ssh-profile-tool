# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `switch --quiet` / `-q`: print nothing on success, for shell startup files,
  hooks and scripts. Errors still go to stderr with exit code 1. It can't be
  combined with `--dry-run`.

## [0.1.0] - 2026-12-16

### Added

- Profile registry (`profiles.toml`) and active-profile tracking (`state.toml`)
  under `~/.config/sshprofile/` (with full `XDG_CONFIG_HOME` support).
- Core CLI commands (`sshprofile`):
  - `list`, `show`, and `current` to inspect profiles and active context.
  - `add` (interactive prompts or CLI flags, `--hostname`, `--force`), `edit`,
    `rename`, and `remove` (never deletes private key files).
  - `keys` to discover candidate private keys under `~/.ssh` and check their
    permission safety.
  - `doctor [--fix]` to audit and tighten loose permissions on `~/.ssh`,
    `~/.ssh/config`, discovered keys, and `~/.config/sshprofile`.
  - `switch [--local/--global] [--dry-run] [--no-remove-old]` to atomically
    load the profile's key into `ssh-agent` (using `--apple-use-keychain` on
    macOS), update `git` author identity, and optionally upsert a managed
    `Host` block in `~/.ssh/config`, with unified diff preview in `--dry-run`
    mode and full rollback on partial failure.
- Comment- and indentation-preserving `~/.ssh/config` parser and writer that
  updates single-alias `Host` blocks in place (`HostName`, `AddKeysToAgent yes`,
  `IdentityFile`, `IdentitiesOnly yes`) and refuses to mutate multi-alias
  `Host` lines.
- Friendly error messages when `git` or `ssh-add` is missing or when
  `profiles.toml` / `state.toml` is malformed.
- Built-in shell completion via `--install-completion` and `--show-completion`.

### Security

- Zero private-key-material access: `sshprofile` operates strictly on file
  paths and `os.stat()` metadata and never reads, copies, prints, or logs
  private key contents.
- Permission enforcement (`0600` for created/updated files and backups, `0700`
  for created directories, and refusal to use group/world-accessible private
  keys).
- Timestamped `0600` sibling backups (`.bak-YYYYMMDD-HHMMSS`) and same-directory
  atomic replacement (`mkstemp` + `fsync` + `os.replace`) for `~/.ssh/config`
  and registry files.
- Strict input validation rejecting ASCII control characters, whitespace or
  wildcard `Host` patterns (`*`, `?`, `!`, `[`), unquotable double quotes, and
  half-specified git identities, plus `--` option-injection protection on all
  `ssh-add` invocations.

[Unreleased]: https://github.com/hex-wave-ai/ssh-profile-tool/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/hex-wave-ai/ssh-profile-tool/releases/tag/v0.1.0
