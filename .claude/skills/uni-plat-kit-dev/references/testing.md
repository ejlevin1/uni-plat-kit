# Testing standards

## Layout

- Each package tests itself in `packages/<pkg>/tests/`; repo-level checks (scripts, workspace
  rules, this skill) in `tests/`. Test modules may share basenames (`--import-mode=importlib`).
- Folder conventions (from `uni-plat-kit-testing`), auto-marked and **not imported** on a
  mismatch (modules and their `conftest.py`), each file reported as one skip:
  - `tests/arch/<key>/` → `platform(<key>)` (e.g. `tests/arch/arm64_darwin/`),
  - `tests/os/<os>/` → `os_only(<os>)`,
  - `tests/root/` → `requires_root`.
  The terminal summary lists what was left out and why. *Why:* such tests may import
  platform-only modules; honest skips beat import errors or silent omissions.
- No local plugin code in `conftest.py`. Shared helpers go into `uni-plat-kit-testing`.

## Markers (registered; `--strict-markers` is on)

| marker | use for |
|---|---|
| `platform("arm64_darwin", …)` | a single test elsewhere that needs a platform |
| `os_only("darwin")`, `arch_only("arm64")` | OS-only or CPU-only behaviour |
| `requires_tool("diskutil", …)` | tests that really run a program (read-only!) |
| `requires_root` | real-root tests (skipped unless euid 0) |
| `integration` | real services/host state; opt-in `--run-integration` |
| `slow` | > ~1 s; opt-in `--run-slow` |

Skips carry reasons like `requires arm64_darwin (this is x86_64_linux)`; a wrong platform is a
skip, never a failure.

## Fixtures

- `fake_platform("x86_64_linux")` / `fake_platform(os="linux")`: code asking
  `uni_plat_kit_core.platforms` sees that platform for the test.
- `fake_user`, `fake_root`, `fake_sudo_user`: identity simulation for `@privileged` /
  `@requires_root` paths; no real uid changes.
- `command_recorder`: every `run_ro`/`Ctx.ro`/`Ctx.mut` goes to it instead of a subprocess.
  `respond(prefix, stdout=…, returncode=…)` answers (longest prefix wins; bytes for
  `binary=True`), `strict = True` fails on unexpected commands, `.argvs`, `.mutations`,
  `.ran("diskutil", "apfs")` inspect.
- `temp_tree({...})`, `isolated_home`: temp trees and `$HOME`, always removed.

## Unit vs integration vs root

- **Unit (default):** pure functions plus recorder-faked commands. Runs everywhere, < 100 ms.
- **Host read-only** (`requires_tool`): may run real read-only commands (`diskutil info`); never
  a mutation.
- **Integration** (`integration`): anything touching real services, volumes or the network;
  opt-in and documented.
- **Root** (`tests/root/` or `requires_root`): opt-in by running as root; still harmless.
- Never run `volume move`/`undo` for real in tests; use `--dry-run` or `fake_sudo_user` +
  `command_recorder`.

## Required tests for changes

- **New command:** dry-run test (exit 0, the steps printed, `command_recorder.mutations == []`,
  nothing on disk changed), a without-root test if privileged (`fake_user` → exit 2 +
  `re-run: sudo`), `--json` shape if it has one, and a **simulated-other-platform check**
  (`fake_platform(...)` + `require_macos()`/`build_app("x86_64_linux")`, or the whole suite with
  `--simulate-platform`).
- **Core change:** tests in `packages/uni-plat-kit-core/tests` without the plugin's fixtures where
  possible (core must be testable alone); keep coverage of the test hooks.
- **Plugin change:** `pytester` tests that prove the behaviour from the outside: skips (not
  failures), mismatched dirs not imported (a module that raises at import must not error),
  markers under `--simulate-platform`, `-p uni_plat_kit_testing` working. Always pass
  `--simulate-platform` to inner runs so results do not depend on the machine.
- **Bug fix:** a test that fails before the fix.

## Running

```sh
uv run pytest                                   # whole workspace
uv run pytest packages/uni-plat-kit/tests       # one package
uv run pytest --simulate-platform x86_64_linux  # what Linux CI sees
uv run pytest --run-integration --run-slow      # opt-in tests
```
