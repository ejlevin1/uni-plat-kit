# Workflow: commands, commits, versions, releases

## Setup and checks

```sh
brew install gitleaks lefthook uv      # or your platform's equivalent
uv sync                                 # whole workspace (root dev group lists all members)
scripts/install-hooks.sh                # lefthook: pre-commit, commit-msg, pre-push

uv run ruff check && uv run ruff format --check
uv run mypy
uv run pytest && uv run pytest --simulate-platform x86_64_linux
python3 scripts/check_versions.py && python3 scripts/check_skill.py
uv build --all-packages && python3 scripts/check_dist.py dist && scripts/smoke-wheels.sh dist
```

Hooks run the public check, ruff, the version and skill checks, actionlint (if installed) and the
fast test suite on every commit. Never bypass them (`--no-verify`); pre-push re-checks anyway.

## Conventional Commits with package scopes

`type(scope)!: description` — types `feat fix perf refactor docs test build ci chore revert`.

| scope | for changes in |
|---|---|
| `core` | `packages/uni-plat-kit-core/` |
| `testing` | `packages/uni-plat-kit-testing/` |
| `cli` (or a group: `volume`) | `packages/uni-plat-kit/` |
| `ci`, `deps`, `release`, `repo` | workflows, dependency bumps, release PRs, root files |

The scope is for humans; **release-please assigns a commit to the package(s) whose files it
changes**. One commit touching two packages releases both. Squash merges use the PR title, which
CI checks. Breaking change: `!` or a `BREAKING CHANGE:` footer.

## Versions and releases (release-please, manifest mode)

- Each package has its **own** semver and tag: `uni-plat-kit-core-vX.Y.Z`,
  `uni-plat-kit-testing-vX.Y.Z`, `uni-plat-kit-vX.Y.Z`.
- The only version in the tree is `__version__` in each package's `__init__.py` (hatchling reads
  it). release-please bumps it, the manifest and the package `CHANGELOG.md` in its release PR.
  **Never edit them by hand**; `check_versions.py` fails when they disagree.
- Bumps: `fix`/`perf` → patch; `feat` → minor; breaking → major (minor while 0.x);
  `docs/test/build/ci/chore/refactor` alone → no release.
- Merging the release PR tags each bumped package; `release.yml` builds only that package,
  checks tag == built version, attaches sdist + wheel to its GitHub release and (if enabled)
  publishes to PyPI.
- **Internal pins:** when core's release line moves (0.1 → 0.2), the dependents' range
  `uni-plat-kit-core>=0.1,<0.2` no longer admits it and `check_versions.py` fails CI on the
  release PR (uv does not check this for workspace members, so the script is the gate). Fix with
  `python3 scripts/check_versions.py --fix`, commit as `fix(cli): support uni-plat-kit-core 0.2`
  (and `fix(testing): …`) — that also releases the dependents in the same release PR.
