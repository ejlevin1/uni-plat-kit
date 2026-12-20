# Agent rules for this repo

**Universal Platform Kit (uni-plat-kit)**: platform-aware host tooling as three packages in one
uv workspace. This repository is **public**. Treat every byte you commit as published.

| package | import | what |
|---|---|---|
| `packages/uni-plat-kit-core` | `uni_plat_kit_core` | production library, stdlib only: `platforms`, `privilege` (sudo model), `run` (dry-run step runner) |
| `packages/uni-plat-kit-testing` | `uni_plat_kit_testing` | pytest plugin: platform/OS/arch/tool/root markers, `tests/arch/<key>/` conventions, fakes |
| `packages/uni-plat-kit` | `uni_plat_kit` | the CLI (`uni-plat-kit` / `upk`, Typer); `arch/<key>/` platform code |

## Mandatory

Before developing, reviewing or changing anything in this repo, load and follow the
`uni-plat-kit-dev` skill (`.claude/skills/uni-plat-kit-dev/SKILL.md`). If your agent can't load
skills, read that file and its references directly.

## Hard rules
1. No secrets, tokens, keys or credentials, ever, anywhere (code, tests, docs, commit messages).
2. No system or personal information: no real names, home paths (`/Users/<name>/`, `/home/<name>/`),
   host names, private IPs, internal domains or emails other than `@example.com` / GitHub noreply.
   Use `~`, `~/work-dir`, `example.com`. Never paste captured output from a real machine.
3. Dependency direction: cli → core, testing → core. Core imports only the stdlib and never Typer,
   rich or pytest.
4. Only `uni_plat_kit_core.platforms` reads the platform (ruff TID251 enforces it workspace-wide).
5. Never call `sudo` from code. Root work: `@privileged` commands, `@requires_root` helpers,
   `ctx.mut(argv, root=True)`; everything else runs as the invoking user.
6. All subprocesses and mutating steps go through `uni_plat_kit_core.run.Ctx` (argv lists, no shell,
   dry-run parity). Never hand-roll dry-run handling.
7. Host safety: refuse system paths, never delete user data, keep originals, always an undo path.
   Never run `volume move`/`undo` for real in tests or experiments; use `--dry-run`.
8. Shared test helpers live in `uni-plat-kit-testing`, not in local `conftest.py` files. New commands
   need dry-run tests and a simulated-other-platform check.
9. Conventional Commits with package scopes (`feat(core): …`, `fix(cli): …`). Never edit versions,
   `.release-please-manifest.json` or package changelogs by hand: release-please owns them.
10. Run the hooks (`scripts/install-hooks.sh`); never commit with `--no-verify`.

## Commands
- Setup: `uv sync && scripts/install-hooks.sh`
- Check: `uv run ruff check && uv run ruff format --check && uv run mypy`
- Test: `uv run pytest` and `uv run pytest --simulate-platform x86_64_linux`
- Repo checks: `python3 scripts/check_versions.py && python3 scripts/check_skill.py`
- Build: `uv build --all-packages && python3 scripts/check_dist.py dist && scripts/smoke-wheels.sh dist`
- Public check: `scripts/check-public.sh --all` (tree) / `--history` (all commits)
