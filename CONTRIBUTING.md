# Contributing

The coding, testing and release standards are in the
[`uni-plat-kit-dev` skill](.claude/skills/uni-plat-kit-dev/SKILL.md) (human-readable; AI agents are
required to load it through [AGENTS.md](AGENTS.md) / [CLAUDE.md](CLAUDE.md)). This file covers
setup, hooks, commits and releases.

## Workspace setup

```sh
brew install gitleaks lefthook uv   # or your platform's equivalent
uv sync                             # all three packages (editable) + dev tools, from uv.lock
scripts/install-hooks.sh            # runs `lefthook install` (unsets an old core.hooksPath=.githooks first)
```

The repo is a [uv workspace](https://docs.astral.sh/uv/concepts/projects/workspaces/): the root
`pyproject.toml` is not a package; it lists `packages/*` as members, holds the shared dev group
and the ruff/mypy/pytest configuration, and there is one `uv.lock`. Members depend on each other
through compatible ranges plus `[tool.uv.sources] … = { workspace = true }`, so local development
always uses the checkout.

| hook (lefthook.yml) | runs |
|---|---|
| pre-commit | `scripts/check-public.sh --staged`, `ruff format --check`, `ruff check`, `scripts/check_versions.py`, `scripts/check_skill.py`, `actionlint` (if installed), `pytest -q -x` (the whole workspace; fast, no root) |
| commit-msg | `scripts/check_commit_msg.py` (Conventional Commits) |
| pre-push | `scripts/check-push.sh`: re-runs the public check on every pushed commit |

## Checks

```sh
uv run pytest                                      # every package; no root, no real volumes
uv run pytest packages/uni-plat-kit-core/tests     # one package
uv run pytest --simulate-platform x86_64_linux     # how Linux sees the suite (darwin tests skipped)
uv run ruff check && uv run ruff format --check
uv run mypy                                        # strict on the three src/ trees
python3 scripts/check_versions.py                  # versions == manifest; internal pins admit current versions
python3 scripts/check_skill.py                     # skill frontmatter + links; AGENTS.md / CLAUDE.md wiring
uv build --all-packages && python3 scripts/check_dist.py dist && scripts/smoke-wheels.sh dist
```

CI (`.github/workflows/ci.yml`) runs lint/format/mypy on Ubuntu and macOS (arm64), the tests of each
affected package on both for Python 3.12–3.14 (path filters skip packages a change cannot affect;
a core change re-tests its dependents), checks that the macOS-only tests are reported as skipped on
Ubuntu and under `--simulate-platform x86_64_linux`, builds all wheels and smoke-tests them in clean
environments, and runs actionlint. The one required check is `all-checks`.

## Public-repo guard

Every commit and push runs `scripts/check-public.sh` through lefthook:

- **gitleaks** for secrets;
- **generic system-info patterns** (home paths, private and CGNAT IPs, email addresses other than
  example.com / GitHub noreply, Cloudflare Access domains);
- **your personal patterns**, read from `~/.config/public-check/patterns` (or `$PUBLIC_CHECK_PATTERNS`).
  Put your own names, domains and host names there, one extended regex per line. That file is never
  committed: a committed deny-list would itself be the leak.

It covers every tracked file, including `.claude/skills/`, `AGENTS.md` and `CLAUDE.md`. The pre-push
hook re-checks every pushed commit, so a commit made with `--no-verify` is still caught. The
`public-check` workflow runs the same checks over the tree and the full history (on PRs, on main and
weekly). A false positive goes in `.public-check-allow` as a narrow regex with a comment explaining it.
Use generic examples in docs and tests: `~/work-dir`, `my-cache`, `example.com`.

## Commits

Commit messages follow [Conventional Commits 1.0](https://www.conventionalcommits.org/en/v1.0.0/):

```
type(scope)!: description

optional body

BREAKING CHANGE: optional footer
```

- **Types** (lowercase): `feat`, `fix`, `perf`, `refactor`, `docs`, `test`, `build`, `ci`, `chore`, `revert`.
- **Scopes:** use the package you change.

  | scope | package / area |
  |---|---|
  | `core` | `packages/uni-plat-kit-core` |
  | `testing` | `packages/uni-plat-kit-testing` |
  | `cli` (or the command group, e.g. `volume`) | `packages/uni-plat-kit` |
  | `ci`, `deps`, `release`, `repo` | workflows, dependency bumps, release PRs, root files |

  Examples: `feat(core): add platforms.is_linux`, `fix(volume): handle a missing state file`,
  `test(testing): cover --simulate-platform`. The scope is for readers: **release-please assigns a
  commit to every package whose files it changes**, whatever the scope says. Keep one package per
  commit where you can, so changelogs stay clean.
- **Description**: exactly one space after the colon, not empty. A blank line separates the header from the body.
- **Breaking changes**: `!` before the colon (`feat(cli)!: rename the root group`) or a `BREAKING CHANGE:` footer.
- Always allowed: merge commits, `fixup!` / `squash!` / `amend!` commits and git's own `Revert "..."` message.
- Dependabot uses `build(deps):`; release-please's release PR is `chore: release main` (or
  `chore(main): release <package> X.Y.Z` for a single package).
- Check by hand: `python3 scripts/check_commit_msg.py --title "feat(core): x"` (or pass a message file, `-` for stdin).

Enforced in three places: the lefthook `commit-msg` hook; the `commits` workflow, which checks every
commit of a pull request **and the pull-request title** (squash merges use the title as the commit);
and this document. The checker is a stdlib-only script (no Node), shared with cli-svckit.

Author with your GitHub noreply address (`git config user.email <id>+<login>@users.noreply.github.com`).

## Versioning

Each package has its **own** [Semantic Version](https://semver.org/) and its own tag:

| package | tag | changelog |
|---|---|---|
| uni-plat-kit-core | `uni-plat-kit-core-vX.Y.Z` | `packages/uni-plat-kit-core/CHANGELOG.md` |
| uni-plat-kit-testing | `uni-plat-kit-testing-vX.Y.Z` | `packages/uni-plat-kit-testing/CHANGELOG.md` |
| uni-plat-kit | `uni-plat-kit-vX.Y.Z` | `packages/uni-plat-kit/CHANGELOG.md` |

Tags are `<PyPI name>-v<version>` (release-please's component-tag format), so a tag names exactly
one distribution and `uni-plat-kit-v*` never matches `uni-plat-kit-core-v*`.

The **only** place a version is written is `__version__` in each package's `src/<package>/__init__.py`;
hatchling reads it at build time (`dynamic = ["version"]`), and `.release-please-manifest.json`
mirrors it. **[release-please](https://github.com/googleapis/release-please)** (manifest mode,
`release-please-config.json`) bumps all three in its release PR; never edit them by hand
(`scripts/check_versions.py` fails when they disagree). Because member versions are dynamic,
`uv.lock` does not record them and a release never touches the lockfile.

| commits since the package's last tag (touching its files) | 1.x and later | while 0.x (`bump-minor-pre-major`) |
|---|---|---|
| `fix`, `perf` | patch | patch |
| `feat` | minor | minor |
| `!` or `BREAKING CHANGE:` | major | **minor** (0.x allows breaking changes in a minor) |
| only `docs`/`test`/`build`/`ci`/`chore`/`refactor` | no release | no release |

Why release-please and not commitizen (used before the split): commitizen versions one project per
config, has no notion of which package a commit touched, and would need three configs plus
hand-written path filtering and tag patterns. release-please's manifest mode does exactly this
monorepo case: per-path commit attribution, per-package versions, changelogs and component tags,
and one release PR to review. The commit-message rules stay as they were.

### Internal dependencies

`uni-plat-kit` and `uni-plat-kit-testing` depend on `uni-plat-kit-core>=0.1,<0.2`: the compatible
range of core's release line (`>=X.Y,<X.(Y+1)` while 0.x, `>=X.Y,<(X+1)` from 1.0). release-please
does not rewrite these ranges. When a release PR moves core to a new line (e.g. 0.2.0), the
ranges no longer admit it and CI on the release PR fails in `scripts/check_versions.py` (uv itself
does not check a workspace member's dynamic version against the range, so this script is the gate).
Then, on main:

```sh
python3 scripts/check_versions.py --fix     # rewrites to uni-plat-kit-core>=0.2,<0.3
uv lock                                     # refreshes the recorded requirement, if any
git commit -am "fix(cli): support uni-plat-kit-core 0.2"   # and/or fix(testing): …
```

release-please adds the dependents' patch releases to the same release PR, so the new core and the
dependents that accept it are released together. Patch releases of core need nothing.

## Releases

A release is a package tag on main, created by release-please. Only maintainers merge release PRs.

1. Commits land on main as Conventional Commits (squash merges with a Conventional PR title).
2. The `release-please` workflow keeps one release PR open ("chore: release main") with the version
   bumps and changelog entries of every package that has releasable commits. Review it like any PR;
   CI must be green (see *Internal dependencies*).
3. Squash-merge it. release-please then tags each bumped package (`<package>-vX.Y.Z`) and creates its
   GitHub release with the changelog section, and dispatches the `release` workflow once per tag.
4. The `release` workflow runs the **tag guard** — the tag must be a strict `<package>-vMAJOR.MINOR.PATCH`
   of a workspace package, be on main, and equal that package's `__version__` at the tag — builds
   **only that package's** sdist and pure wheel, checks they carry the tag's version, smoke-tests the
   wheel in a clean environment, and attaches both to the GitHub release. PyPI publishing (Trusted
   Publishing, OIDC, no stored token) runs only when the repository variable `PUBLISH_PYPI` is `true`
   (see docs/repo-settings.md).
5. Never move or reuse a published tag. To roll back, release a fix; on PyPI, yank the bad version.

**First release / manual release.** The initial versions are 0.1.0 in the manifest. Tag the first
release by hand after the first green CI on main (release-please picks up from these tags):

```sh
git switch main && git pull --ff-only
for p in uni-plat-kit-core uni-plat-kit-testing uni-plat-kit; do git tag -a "$p-v0.1.0" -m "$p v0.1.0"; done
git push origin uni-plat-kit-core-v0.1.0      # wait for its release run (and PyPI) to succeed, then
git push origin uni-plat-kit-testing-v0.1.0   # the dependents, so PyPI never serves one whose core is missing
git push origin uni-plat-kit-v0.1.0
```

The 0.1.0 releases were cut this way on 2026-12-20; later releases go through release-please.

Each pushed tag runs the `release` workflow for its package (it creates the GitHub release from the
package's CHANGELOG section). A failed release run can be repeated with *Run workflow* on `release`
and the tag as input; re-runs are idempotent (assets are replaced, PyPI skips existing files).
