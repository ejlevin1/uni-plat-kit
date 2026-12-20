# Coding standards

## Types and API

- **mypy strict** on all three `src/` trees (`uv run mypy`). No `Any` leaks in public
  signatures unless the data really is untyped (plists, JSON). *Why:* the packages ship
  `py.typed`; consumers type-check against them. mypy runs as `platform = "darwin"` on every
  host (darwin-only APIs live in `arch/*_darwin`); CI adds a `--platform linux` pass over the
  rest (ci.yml lint job), so code outside `arch/` must type-check on both.
- `from __future__ import annotations` at the top of every module; Python ≥ 3.12 syntax
  (PEP 695 generics, `X | None`).
- **Public API** = names in `__all__`. Every public function/class has a docstring saying what
  it returns or raises. Private helpers start with `_`. *Why:* explicit surface, safe refactors.
- Prefer dataclasses (frozen when values) over dicts for structured data you own.

## Errors

- Raise `StepError(message, hint=…)` for step failures; the hint says how to resume or undo.
- Messages are actionable: name the object, what is wrong, and the exact fix command:
  `this command requires sudo (…)` + `re-run: sudo /full/path/upk volume move …`;
  `use 'uni-plat-kit-core>=0.2,<0.3' (scripts/check_versions.py --fix)`.
- Never echo secrets, command lines of other processes, or environment values in messages
  (`open_files` reads only pid + command name on purpose).

## Output

- **No `print` in libraries.** Core writes only through `run.Output` (default `PlainOutput`) and
  `privilege.set_reporter` (default: stderr). The CLI passes rich implementations
  (`uni_plat_kit.lib.common.RichOutput`, `install_reporter()`). *Why:* libraries must not
  decide where or how a host tool prints.
- In the CLI, use `console`/`err_console` from `uni_plat_kit.lib.common`; `--json` output goes
  through `console.print_json` and contains no markup.

## Functions and steps

- Keep logic in **small pure functions** (text in, text out: `fstab.add/remove/conflicts`,
  `parse_size`, `markers.skip_reason_*`) and keep I/O in thin step functions. *Why:* the pure
  parts are trivially testable on every platform.
- **Idempotent steps:** a system-changing flow checks reality first and skips what is done, so
  re-running the same command resumes (see `volume.move_flow`).
- **Dry-run parity:** every mutating action goes through `ctx.mut` / `ctx.act` / `ctx.note`, so a
  dry run prints (and `ctx.recorded` holds) exactly the steps a real run would take; `plan` is a
  quiet dry run.
- Subprocesses: argv lists only (`Ctx.ro`/`run_ro` reject strings), never `shell=True`, always a
  timeout for commands that can hang (`lsof +D`, `du`).

## Host safety

- Refuse system paths and anything containing the user's home (`check_safe_path`).
- Never delete user data. Keep the original (`_<basename>`), tell the user to delete it, and
  provide an `undo` that restores it.
- Back up system files before editing them (`/etc/fstab.uni-plat-kit.<stamp>.bak`) and touch
  only lines carrying our marker (`# uni-plat-kit:<NAME>`).
- Ask for confirmation before destructive steps unless `--yes`; `--dry-run` everywhere.
- State lives with the invoking user (`~/.config/uni-plat-kit/…`), written as that user.

## Public repo hygiene

- No personal or host-specific data: home paths, host names, private IPs, emails other than
  `example.com`/GitHub noreply, real volume or machine names. Use `~`, `~/work-dir`,
  `example.com`, `alice`. `scripts/check-public.sh` (pre-commit, pre-push, CI) enforces it,
  plus personal patterns from `~/.config/public-check/patterns` (never committed).
- Never paste captured output from a real machine; write synthetic examples.
- Dependencies: core has none; any new dependency elsewhere needs a stated reason in the PR and a
  comment in `pyproject.toml`; platform-only ones use an environment marker.
