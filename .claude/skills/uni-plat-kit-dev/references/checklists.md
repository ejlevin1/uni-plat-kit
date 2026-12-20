# Checklists

## Add a command group

1. Platform-neutral → `packages/uni-plat-kit/src/uni_plat_kit/cmds/<group>.py`; platform-only →
   `arch/<key>/cmds/<group>.py` (+ mechanics in `arch/<key>/<topic>/`).
2. `app = typer.Typer(no_args_is_help=True, add_completion=False, help="…")`; commands take
   `--dry-run` (and `--json` if they report).
3. Register it in `cli.build_app` (neutral groups unconditionally, platform groups inside the
   `if platform_key == "<key>":` block).
4. All subprocesses through `Ctx`; root-only helpers `@requires_root`; commands that reach them
   `@privileged(reason=…)` (or `@dry_run_only`). Confirm destructive steps unless `--yes`.
5. Platform-only code calls `require_macos()` (or a similar guard) first.
6. Tests: dry-run, without-root, `--json`, recorder-faked system commands, simulated other platform;
   put platform-only tests in `tests/arch/<key>/`.
7. Docs: root README usage + package README; `feat(cli): add <group> command group`.

## Add a platform (`arch/<key>`)

1. Key from `platforms.current_key()` on that machine (aliases already map `aarch64`/`amd64`).
2. `src/uni_plat_kit/arch/<key>/` with an `__init__.py` in every subdir, docstring naming the
   platform.
3. One guarded block in `cli.build_app`; nothing else imports it.
4. Platform-only dependencies with an environment marker; mypy overrides for untyped ones.
5. Tests in `packages/uni-plat-kit/tests/arch/<key>/`; check they are skipped (not imported)
   with `--simulate-platform <other key>`.
6. CI: add a runner for the platform to the `test`/`build` matrices if GitHub offers one.
7. README layout section + this skill if conventions change.

## Add a core API

1. Stdlib only, framework-neutral, typed, docstring, in `__all__`.
2. If tests need to fake it, add an explicit test hook in core and a fixture in testing.
3. Tests in `packages/uni-plat-kit-core/tests` (no plugin fixtures needed).
4. `feat(core): …`. If it changes behaviour dependents rely on, it is breaking (`feat(core)!:`).

## Release (normally automatic)

1. Land Conventional Commits on main; release-please keeps the release PR up to date.
2. Review the release PR (versions, changelogs, internal pins — CI must be green).
3. Squash-merge it; tags, GitHub releases and (optionally) PyPI follow.
4. Never move or reuse a published tag; roll back with a fix release (and a PyPI yank).

## Review your own diff before finishing

1. Correct package/module; dependency direction intact; no core third-party import.
2. Core reused; nothing copied twice; shared test helpers in `uni-plat-kit-testing`.
3. No `sudo`, bare `subprocess`, shell strings, or platform reads outside `platforms.py`.
4. Mutations: dry-run visible, idempotent, safe-path checked, undo path, originals kept.
5. Privileged surface: decorators right, audit test green.
6. Public API typed, documented, in `__all__`; errors actionable with the fix command.
7. Tests cover dry-run + simulated other platform; nothing real touched.
8. Docs and this skill updated if behaviour or rules changed.
9. Conventional commit with package scope; no hand-edited versions/changelogs.
10. Full check list green (`references/workflow.md`); report real numbers.
