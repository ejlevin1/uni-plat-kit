# Changelog

## [0.1.1](https://github.com/ejlevin1/uni-plat-kit/compare/uni-plat-kit-core-v0.1.0...uni-plat-kit-core-v0.1.1) (2026-12-20)

### Bug Fixes

* `privilege.as_invoking_user()` no longer crashes on exit with `ValueError: too many groups`
  on macOS when the invoking user is in more groups than `setgroups(2)` accepts (16). Groups are
  switched with `initgroups(3)` in both directions instead of restoring `getgroups()` with
  `setgroups()`; the restore puts euid and egid back before it raises any error
  ([#5](https://github.com/ejlevin1/uni-plat-kit/issues/5)).
* `Ctx.mut` clamps a child's supplementary groups to `privilege.ngroups_max()`
  (`SC_NGROUPS_MAX`) instead of a hard-coded 16.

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
