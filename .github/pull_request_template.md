## What and why

Package(s): <!-- core / testing / cli / repo -->

## How it was tested
- [ ] `uv run pytest` and `uv run pytest --simulate-platform x86_64_linux` (darwin tests skipped, none failing)
- [ ] `uv run ruff check`, `uv run ruff format --check`, `uv run mypy`, `python3 scripts/check_versions.py`
- [ ] privileged commands: only `--dry-run` was run unless stated otherwise

## Checklist
- [ ] The PR title is a Conventional Commit with the package scope (`feat(core): …`, `fix(cli): …`); it becomes the squash commit and drives release-please
- [ ] No hand-edited versions or CHANGELOG entries (release-please owns them)
- [ ] New root-only helpers carry `@requires_root`; commands that reach them are `@privileged` (the audit test passes)
- [ ] New commands have dry-run tests and a simulated-other-platform check
- [ ] No host names, home paths or personal data (the public check passes)
- [ ] README / CONTRIBUTING / the `uni-plat-kit-dev` skill updated if behaviour or rules changed
