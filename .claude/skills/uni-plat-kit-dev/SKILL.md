---
name: uni-plat-kit-dev
description: >-
  Coding, testing and release standards for the uni-plat-kit repository (Universal Platform Kit:
  the uni-plat-kit-core, uni-plat-kit-testing and uni-plat-kit CLI packages in one uv workspace).
  Load it BEFORE writing, reviewing, refactoring or testing any code in this repo; before adding a
  command, command group, platform (arch/<key>), module, package, fixture or test; before touching
  privileged/sudo code, subprocess calls, platform detection, pyproject.toml, dependencies,
  workflows, versions, changelogs or releases; and before finishing any change here (it has the
  pre-commit commands and the review checklist). Use it even for "small" edits, docs-only changes
  to code examples, and questions like "where should this go?" or "how do I release this?".
---

# uni-plat-kit development standards

This repo is **public** and ships three packages from one uv workspace. These rules come from
its actual design; each has a reason. Detail lives in `references/` — read the file for the
area you touch.

| you are… | read |
|---|---|
| deciding where code goes, adding a module/package/platform | [references/architecture.md](references/architecture.md) |
| writing any code | [references/coding-standards.md](references/coding-standards.md) |
| touching root, sudo, `@privileged`, `@requires_root` | [references/privileged-code.md](references/privileged-code.md) |
| writing or changing tests, markers, fixtures, the plugin | [references/testing.md](references/testing.md) |
| committing, versioning, releasing | [references/workflow.md](references/workflow.md) |
| adding a command group or a platform; finishing a change | [references/checklists.md](references/checklists.md) |

## The package map (and the dependency direction)

```
uni-plat-kit (CLI, Typer)  ──►  uni-plat-kit-core (stdlib only)  ◄──  uni-plat-kit-testing (pytest plugin)
        └── dev dependency ───────────────────────────────────────────────►┘
```

- **core** (`uni_plat_kit_core`): `platforms`, `privilege`, `run`. Production library: stdlib
  only, mypy strict, `py.typed`, explicit `__all__`, docstrings, framework-neutral. *Why:* any
  tool (not just this CLI) can depend on it without pulling Typer, rich or pytest.
- **testing** (`uni_plat_kit_testing`): the pytest plugin (markers, folder conventions,
  `--simulate-platform`) and fixtures. Depends on core + pytest only. *Why:* consumers get the
  same test conventions this repo uses.
- **cli** (`uni_plat_kit`): Typer app, rich output, command groups, `arch/<key>/` code.
- **Never** core → anything else; never testing → cli; never cli → testing at runtime (dev only).
  *Why:* the wheels install independently; a reverse import breaks `pip install uni-plat-kit-core`.

## Reuse before you write (DRY checklist)

Before writing a helper, search core first: `rg -n "def " packages/uni-plat-kit-core/src`.

1. **Platform?** Use `uni_plat_kit_core.platforms` (`current_key()`, `is_macos()` …). Never call
   `platform.machine()/system()/uname()`, `sys.platform` or `os.uname()` — ruff TID251 rejects
   them outside `platforms.py` for the whole workspace. *Why:* one answer everywhere, and tests
   can simulate it.
2. **Root?** Never shell out to `sudo`, never prompt for a password. Mark the command
   `@privileged`, the helper `@requires_root`. *Why:* one password prompt, an auditable surface.
3. **Subprocess or a mutating step?** Use `Ctx` from `uni_plat_kit_core.run` (`ro`, `mut`,
   `act`, `note`) — never bare `subprocess`/`os.system`, never your own dry-run `if`. *Why:*
   dry-run parity, argv-only (no shell), recorder-friendly tests, root/user handling for free.
4. **Test helper?** Put it in `uni-plat-kit-testing` (fixture or marker), not in a local
   `conftest.py`. *Why:* consumers and every package get it; no drift between copies.
5. **About to copy code a second time?** Move it to the right shared module instead (core if
   stdlib-only and framework-neutral; `uni_plat_kit.lib` if CLI-only).

## Core coding rules (summary; details in coding-standards.md)

- Typed for **mypy strict**; public API has docstrings and is listed in `__all__`.
- Errors are actionable: say what is wrong and the exact fix command
  (`re-run: sudo /path/upk volume move …`, `scripts/check_versions.py --fix`).
- Libraries do not print: core reports through injectable `Output` / `set_reporter` hooks;
  console output (rich) lives only in the CLI.
- Small pure functions plus small step functions; system-changing steps are idempotent
  (resume checks reality) and every mutating step has a dry-run representation.
- Host safety: refuse system paths, never delete user data, keep originals (`_<basename>`),
  always provide an undo path.
- No personal or host-specific data anywhere (paths, host names, IPs, emails): use `~`,
  `example.com`, `~/work-dir`. The public-check hook enforces it.

## Privileged code (summary; details in privileged-code.md)

`@app.command()` then `@privileged(reason=…)` (from `uni_plat_kit.lib.privilege` in the CLI,
core's in other tools) on commands; `@requires_root` on helpers that run root-only primitives;
`@dry_run_only` on read-only commands that build a plan through a dry-run `Ctx`. Root work goes
through `ctx.mut(argv, root=True)`; everything else runs as the invoking user (`SUDO_UID`), via
`Ctx.mut` without `root`, `Ctx.act`, or `as_invoking_user()`. `privilege.audit()` (a test)
fails if a command reaches a root helper unguarded.

## Testing (summary; details in testing.md)

- Layout: `packages/<pkg>/tests/`; platform-only tests in `tests/arch/<key>/`,
  `tests/os/<os>/`, `tests/root/` (auto-marked, **not imported** elsewhere).
- Markers: `platform`, `os_only`, `arch_only`, `requires_tool`, `requires_root`,
  `integration`, `slow`. Fixtures: `fake_platform`, `fake_root`, `fake_sudo_user`, `fake_user`,
  `command_recorder`, `temp_tree`, `isolated_home`.
- Every new command: dry-run tests (nothing executed: `command_recorder.mutations == []`) plus
  a simulated-other-platform check. Plugin changes: `pytester` tests.
- No test needs real root, a real volume, the network or another machine.

## Before you commit (all must pass)

```sh
uv run ruff check && uv run ruff format --check
uv run mypy                                        # strict, all three src trees
uv run pytest                                      # whole workspace
uv run pytest --simulate-platform x86_64_linux     # darwin tests skipped, none failing
python3 scripts/check_versions.py && python3 scripts/check_skill.py
```

Commits: Conventional Commits with the package as scope — `feat(core): …`, `fix(cli): …`,
`test(testing): …`, `ci: …`, `docs: …`. Versions and changelogs are owned by **release-please**:
never edit `__version__`, `.release-please-manifest.json` or a package `CHANGELOG.md` by hand.

## Review checklist (run it on your own diff before finishing)

1. Right package and module? Dependency direction intact (core imports nothing outside stdlib)?
2. Reused core (`platforms`, `privilege`, `run`) instead of re-implementing? No second copy?
3. No `sudo`, no bare `subprocess`, no platform reads outside `platforms.py`?
4. Every mutating step dry-run-visible, idempotent, with an undo path and safe-path checks?
5. Root work behind `@privileged`/`@requires_root`; audit test green?
6. Public API typed, documented, in `__all__`; error messages name the fix?
7. Tests: dry-run, simulated other platform, recorder for system commands; nothing real touched?
8. Docs updated (package README, root README, CONTRIBUTING, this skill) if behaviour or rules changed?
9. Commit message Conventional with the right scope; no hand-edited versions/changelogs?
10. No personal/host data; all commands above green; report actual results, not assumptions.

Full checklists (new command group, new platform, release): [references/checklists.md](references/checklists.md).
