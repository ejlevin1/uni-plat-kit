# Changelog

## 0.1.0 (unreleased)

### Features

* `platforms`: the only reader of the host platform — `current_key()`, `os_name()`, `arch()`,
  `is_macos()`, `is_linux()`, `parse_key()`, the `aarch64`/`amd64`/`x64` alias map and the
  `simulate()` test hook.
* `privilege`: `@privileged`, `@requires_root`, `@dry_run_only`, `invoking_user()`,
  `as_invoking_user()`, the static `audit()`, a pluggable error reporter and the
  `simulate_identity()` test hook. Framework-neutral.
* `run`: `Ctx`, the dry-run aware step runner (`ro`, `mut`, `act`, `note`, recorded steps,
  pluggable `Output`), `StepError`, argv-only subprocess helpers and the `use_executor()` test hook.
