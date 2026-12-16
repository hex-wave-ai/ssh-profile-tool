## Summary

<!-- Briefly describe what this PR changes and why. -->

## Related Issue

<!-- Link any related issue, e.g. `Closes #12` or `Refs #12`. -->

## Changes

- 

## Verification & Safety Checklist

- [ ] `pytest -v` passes locally
- [ ] `ruff check .` and `ruff format --check .` pass locally
- [ ] Tests added or updated for any behavioral change (isolated via `tmp_path` / `HOME` / `XDG_CONFIG_HOME` — never touching real `~/.ssh` or global git config)
- [ ] Private key contents are **never** opened, read, copied, printed, or logged
- [ ] Config/state writes remain atomic (`0600` file perms, backups before `~/.ssh/config` edits, idempotent `Host` updates)
- [ ] Documentation (`README.md` / `ROADMAP.md`) updated if user-facing commands or flags changed
