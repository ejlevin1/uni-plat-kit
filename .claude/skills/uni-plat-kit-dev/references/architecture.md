# Architecture and modularity

## Repository layout

```
pyproject.toml            workspace root (not published): members, shared dev group, ruff/mypy/pytest config
uv.lock                   the one lockfile (member versions are dynamic, so releases never touch it)
release-please-config.json, .release-please-manifest.json   per-package releases
packages/
  uni-plat-kit-core/      src/uni_plat_kit_core/{platforms,privilege,run}.py   tests/
  uni-plat-kit-testing/   src/uni_plat_kit_testing/{plugin,markers,layout,fixtures}.py   tests/ (pytester)
  uni-plat-kit/           src/uni_plat_kit/{cli.py, cmds/, lib/, arch/<key>/{cmds,mount,watch}/}   tests/
scripts/                  hooks and checks (stdlib only): check_commit_msg, check_versions, check_dist,
                          check_skill, check-public.sh, smoke-wheels.sh
tests/                    repo-level tests (scripts, workspace rules, this skill)
uni-plat-kit              optional checkout wrapper (handles sudo), runs the CLI via uv
```

## What belongs where

| put it in | when | rules | why |
|---|---|---|---|
| **core** `uni_plat_kit_core` | any host tool could use it, and it needs only the stdlib | no third-party imports (not even typing helpers), no Typer/rich/pytest, no printing except through `Output`/`set_reporter`, `__all__` + docstrings, test hooks are explicit functions (`simulate`, `simulate_identity`, `use_executor`) | consumers install it alone; the wheel smoke test checks it pulls in nothing |
| **testing** `uni_plat_kit_testing` | test support: markers, folder conventions, fixtures, fakes | depends on core + pytest only; uses core's test hooks instead of monkeypatching internals | consumers get the same conventions; one copy for every package |
| **cli** `uni_plat_kit` | Typer commands, rich output, anything platform-specific | `cmds/` = platform-neutral groups; `arch/<key>/` = platform code; `lib/` = CLI-only helpers (rich `Ctx`, Typer `@privileged`, tree compare) | platform code is imported only on its platform |

Examples: platform detection, sudo model, step runner → core. A `fake_*` fixture or a marker →
testing. `diskutil`/APFS mechanics, fstab text, the watch probe → `arch/arm64_darwin/`.
`human_bytes`, rich console, `fail()` → `uni_plat_kit.lib.common`.

## Dependency direction

`cli → core`, `testing → core`, `cli -(dev)→ testing`. Never `core → anything`, never
`testing → cli`, never import `arch/<key>` from platform-neutral code except behind the
platform check in `cli.build_app`. Internal dependencies are compatible ranges
(`uni-plat-kit-core>=0.1,<0.2`) plus `[tool.uv.sources] … = { workspace = true }`;
`scripts/check_versions.py` enforces that each range admits the current version.

## The `arch/<key>/` layout

- Key = `<arch>_<os>` from `platforms.current_key()`: `arm64_darwin`, `x86_64_linux`, `arm64_linux`.
- `arch/<key>/` is a normal package (an `__init__.py` in every subdir), imported with plain
  imports (`from uni_plat_kit.arch.arm64_darwin.mount import apfs`). Nothing is loaded by path
  or computed module name. *Why:* mypy, ruff and readers can follow every import.
- Its modules may import platform-only APIs at import time (e.g. `select.KQ_NOTE_WRITE`,
  pyobjc), so they are imported only inside `if platform_key == "<key>":` in `cli.build_app`.
- Its tests live in `packages/uni-plat-kit/tests/arch/<key>/` and are never imported elsewhere.
- Platform-only third-party deps use an environment marker
  (`pyobjc-framework-FSEvents>=10; sys_platform == 'darwin'`) so the wheel stays pure.

## New module, new package, or extend?

- **Extend an existing module** when the function serves the module's one purpose (a new
  `platforms` predicate, a new `Ctx` method).
- **New module** in the same package when it is a new concern with its own tests (e.g. a
  `core/fs.py` for safe-path checks used by two command groups). Add it to the package
  `__init__` docstring and give it `__all__`.
- **New command group** = one module `cmds/<group>.py` (or `arch/<key>/cmds/<group>.py`),
  registered in `cli.build_app`.
- **New package** only when it has a different audience or dependency set (e.g. a library that
  needs a third-party dependency core must not take). Then: `packages/<name>/` with its own
  pyproject (dynamic version from `__init__.py`), README, LICENSE, CHANGELOG, an entry in
  `release-please-config.json` + manifest, a tag pattern in `release.yml`, path filters in
  `ci.yml`, and PyPI trusted publisher + tag ruleset in `docs/repo-settings.md`.
