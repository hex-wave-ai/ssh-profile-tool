# Contributing to `sshprofile`

Thank you for your interest in contributing to `sshprofile`! This project aims
to stay small, dependency-light, and uncompromising about safety around SSH keys
and `~/.ssh/config`.

Before starting work on a large feature, please check [ROADMAP.md](ROADMAP.md)
and the [open issues](https://github.com/hex-wave-ai/ssh-profile-tool/issues)
— or open a feature request first so we can align on scope and CLI UX.

> **Security issues:** Please do **not** file public issues or PRs for security
> vulnerabilities. Follow the private disclosure process in
> [SECURITY.md](SECURITY.md).

---

## Prerequisites

- **macOS or Linux** (POSIX file permissions are required; Windows is not
  supported)
- **Python 3.11+** (`3.11`, `3.12`, and `3.13` are tested in CI)
- `git` and OpenSSH (`ssh-add` / `ssh-agent`) available on `PATH`

## Development Setup

1. Fork and clone the repository:

   ```bash
   git clone https://github.com/<your-username>/ssh-profile-tool.git
   cd ssh-profile-tool
   ```

2. Create and activate a virtual environment, then install the package in
   editable mode with development dependencies (`pytest` and `ruff`):

   ```bash
   python3.11 -m venv .venv
   source .venv/bin/activate
   python -m pip install --upgrade pip
   pip install -e ".[dev]"
   ```

   *(If you use [`uv`](https://docs.astral.sh/uv/), `uv venv --python 3.11 .venv`
   followed by `uv pip install -e ".[dev]"` works equally well.)*

## Running Tests

Run the full test suite with `pytest`:

```bash
pytest -v
```

### Test Safety & Isolation

Running `pytest` is completely safe on your development machine:

- Tests redirect `HOME` and `XDG_CONFIG_HOME` into temporary directories
  (`tmp_path`) and disable system git config (`GIT_CONFIG_NOSYSTEM=1`).
- Tests never touch your real `~/.ssh`, `~/.config/sshprofile`, running
  `ssh-agent`, or global `~/.gitconfig`.
- Any new test you write **must** preserve this isolation (use the `env`,
  `config_home`, or `git_home` fixtures or `tmp_path` + `monkeypatch`).

## Linting & Formatting

We use [Ruff](https://docs.astral.sh/ruff/) for both linting and code
formatting (configured in [pyproject.toml](pyproject.toml)):

```bash
# Check lint rules (E, F, I, B)
ruff check .

# Check formatting (CI runs this exact check)
ruff format --check .

# Auto-format code locally
ruff format .
```

Both `ruff` checks and `pytest` (across `ubuntu-latest` and `macos-latest` on
Python 3.11, 3.12, and 3.13) must pass in CI before a pull request can be
merged.

---

## Codebase Layout & Safety Invariants

```text
sshprofile/
├── cli.py          # Typer CLI commands & transactional switch rollback
├── profiles.py     # profiles.toml and state.toml persistence (XDG-aware)
├── ssh_config.py   # Comment-preserving ~/.ssh/config parser and writer
├── validate.py     # Input validation (control chars, host aliases, key perms)
├── agent.py        # Thin ssh-add subprocess wrappers
├── gitident.py     # Atomic git config user.name/user.email wrappers
└── fsutil.py       # 0600/0700 permissions, timestamped backups, atomic writes
```

When modifying code, please uphold these **non-negotiable invariants** (see
[SECURITY.md](SECURITY.md) for full details):

1. **Never read, copy, print, or log private key contents.** Deal strictly in
   file paths and `os.stat()` metadata.
2. **Use `fsutil` for all file writes.** Config and state writes must remain
   atomic (`fsutil.atomic_write`) with `0600` file permissions, and edits to
   `~/.ssh/config` must create a `0600` timestamped backup first.
3. **Preserve user formatting in `~/.ssh/config`.** Unedited blocks, comments,
   blank lines, and indentation must survive round-trips byte-for-byte, and
   host-block updates must stay idempotent.
4. **Validate untrusted strings at boundaries.** Reject control characters,
   wildcard host patterns, and unsafe quotes both on CLI input and before
   writing config files; pass paths to `ssh-add` only after `--`.
5. **Keep `switch` atomic.** Partial failures during `switch` must roll back
   applied steps cleanly and surface friendly error messages instead of raw
   tracebacks.

---

## Pull Request Process

1. Create a focused branch from the latest default branch (for example,
   `feat/key-fingerprints`, `fix/config-quoting`, or `docs/install-guide`).
2. Keep pull requests small and single-purpose.
3. Add or update tests under `tests/` covering happy paths, edge cases, and
   failure/rollback behavior.
4. Update `README.md` or `ROADMAP.md` if user-facing flags, commands, or shipped
   capabilities change.
5. Verify locally before pushing:
   ```bash
   ruff check .
   ruff format --check .
   pytest -v
   ```
6. Open a pull request and complete the PR checklist.
