# GitHub settings to apply after creating the repository

None of this is applied by the files in the repo; apply it once, by hand or with the `gh` commands below
(`OWNER=ejlevin1 REPO=uni-plat-kit`). Re-check it after renaming the repo, a package or a workflow.

## 1. Create and push

```sh
gh repo create ejlevin1/uni-plat-kit --public --source . --remote origin \
  --description "Universal Platform Kit: platform detection, a sudo privilege model, a dry-run step runner, a pytest plugin and a host-utilities CLI"
git push -u origin main
```

Then replace the "placeholder" note in README.md (the URL is real now) in a `docs:` PR.

## 2. General

- Features: Issues on; Wiki and Projects off (unless wanted); Discussions optional.
- Pull requests: allow **squash merging only**, default commit message **"Pull request title"** (the title is
  checked as a Conventional Commit and drives release-please); turn on "Always suggest updating pull request
  branches", "Automatically delete head branches" and auto-merge if wanted.

```sh
gh repo edit ejlevin1/uni-plat-kit --enable-wiki=false --enable-projects=false \
  --enable-squash-merge --enable-merge-commit=false --enable-rebase-merge=false \
  --delete-branch-on-merge --allow-update-branch
gh api -X PATCH repos/ejlevin1/uni-plat-kit \
  -f squash_merge_commit_title=PR_TITLE -f squash_merge_commit_message=PR_BODY
```

## 3. Actions

- Settings → Actions → General: **Workflow permissions: "Read repository contents"** (the default `GITHUB_TOKEN`
  is read-only; `release.yml` asks for `contents: write` only in its release job, `release-please.yml` for
  `actions: write` only to dispatch `release.yml`). **Do not** allow Actions to create or approve pull requests:
  release-please opens its PR with the GitHub App below.
- Allowed actions: "Allow ejlevin1, and select non-ejlevin1, actions" with `actions/*`, `astral-sh/setup-uv@*`,
  `googleapis/release-please-action@*`, `pypa/gh-action-pypi-publish@*` (all pinned by commit SHA in the workflows).
- Fork PR workflows: require approval for first-time contributors (or all outside collaborators).

```sh
gh api -X PUT repos/ejlevin1/uni-plat-kit/actions/permissions/workflow \
  -f default_workflow_permissions=read -F can_approve_pull_request_reviews=false
```

### Release GitHub App (for release-please)

release-please must open its release PR and create tags with an identity other than `GITHUB_TOKEN`:
PRs opened with `GITHUB_TOKEN` do not trigger CI (so the required check would never report), and using it
would need "Allow GitHub Actions to create pull requests".

1. Create a GitHub App owned by your account (Settings → Developer settings → GitHub Apps → New): name e.g.
   `uni-plat-kit-release`, no webhook, **Repository permissions: Contents read & write, Pull requests read &
   write, Metadata read**. Install it on `ejlevin1/uni-plat-kit` only.
2. Generate a private key. Store the App ID and key:
   ```sh
   gh variable set RELEASE_APP_ID --body <app-id> --repo ejlevin1/uni-plat-kit
   gh secret set RELEASE_APP_PRIVATE_KEY < path/to/private-key.pem --repo ejlevin1/uni-plat-kit
   ```
   Delete the downloaded key file afterwards. Until `RELEASE_APP_ID` is set, the release-please job is
   skipped and releases are tagged by hand (CONTRIBUTING.md → Releases).
3. Add the App to the bypass list of the tag ruleset (section 5) so it may create release tags.

## 4. Branch ruleset for `main`

Settings → Rules → Rulesets → New branch ruleset, target the default branch, enforcement **Active**:

- Restrict deletions; block force pushes; require linear history.
- Require a pull request before merging (1 approval if there are other maintainers; 0 for a solo owner with
  "Require conversation resolution" on). Dismiss stale approvals on new commits.
- **Require status checks to pass**, branches up to date, with these checks:
  - `all-checks` (ci.yml: the aggregator of lint, per-package tests, builds + smoke tests and actionlint; it
    passes when each of them passed or was skipped by the path filter, so it reports on every PR)
  - `public-check`
  - `conventional-commits`
  Do **not** require the individual matrix jobs (`test (…)`, `build (…)`): path filters skip them, and a
  skipped required job would block the PR.
- Optionally require signed commits.
- Bypass list: none (or the owner only, for emergencies).

## 5. Tag ruleset for the package tags

New tag ruleset `release tags`, enforcement **Active**, targets (include by pattern):

- `refs/tags/uni-plat-kit-core-v*`
- `refs/tags/uni-plat-kit-testing-v*`
- `refs/tags/uni-plat-kit-v*`

Rules: restrict creations, updates and deletions; block force pushes. Bypass list: Repository admin role
and the release GitHub App (section 3), so only maintainers and release-please create release tags.

Published tags are never moved or reused. The release workflow refuses tags that are not a strict
`<package>-vMAJOR.MINOR.PATCH` of a workspace package, not on main, or not equal to the package's
`__version__` and built version.

## 6. Security (Settings → Code security)

- **Private vulnerability reporting: on** (SECURITY.md points to it).
- **Dependency graph: on; Dependabot alerts: on; Dependabot security updates: on.**
  (Version updates come from `.github/dependabot.yml`: GitHub Actions and the uv workspace lock.)
- **Secret scanning: on; Push protection: on.** (In addition to gitleaks in the hooks and the `public-check`
  workflow.)
- Code scanning (CodeQL default setup for Python and GitHub Actions): recommended.

```sh
gh api -X PUT repos/ejlevin1/uni-plat-kit/private-vulnerability-reporting
gh api -X PUT repos/ejlevin1/uni-plat-kit/vulnerability-alerts
gh api -X PUT repos/ejlevin1/uni-plat-kit/automated-security-fixes
gh api -X PATCH repos/ejlevin1/uni-plat-kit --input - <<'JSON'
{"security_and_analysis": {"secret_scanning": {"status": "enabled"},
                           "secret_scanning_push_protection": {"status": "enabled"}}}
JSON
```

## 7. Releases and PyPI (optional)

GitHub releases work with no extra setup (beyond the App for automatic release PRs). To also publish to PyPI
with Trusted Publishing (no token), each package needs its own trusted publisher **and its own GitHub
environment**: PyPI allows only one pending publisher per (repository, workflow, environment), and the
`publish-pypi` job deploys to `pypi-<package>`.

1. On PyPI (Account → Publishing → Add a new pending publisher → GitHub), add **three** pending trusted
   publishers, all with owner `ejlevin1`, repository `uni-plat-kit`, workflow `release.yml`:

   | PyPI project | environment | built from | release tag |
   |---|---|---|---|
   | `uni-plat-kit-core` | `pypi-uni-plat-kit-core` | `packages/uni-plat-kit-core` | `uni-plat-kit-core-vX.Y.Z` |
   | `uni-plat-kit-testing` | `pypi-uni-plat-kit-testing` | `packages/uni-plat-kit-testing` | `uni-plat-kit-testing-vX.Y.Z` |
   | `uni-plat-kit` | `pypi-uni-plat-kit` | `packages/uni-plat-kit` | `uni-plat-kit-vX.Y.Z` |

   A pending publisher does **not** reserve the project name; only the first upload does. Check the names are
   free on PyPI first. Publish core first (the others depend on it): tag/merge so `uni-plat-kit-core` is
   released before or together with its dependents.
2. In GitHub (Settings → Environments), create the three environments above. No required reviewers needed.
   Give each a deployment **tag** rule for its own package (`uni-plat-kit-core-v*`, `uni-plat-kit-testing-v*`,
   `uni-plat-kit-v*`) and a deployment **branch** rule `main` (release-please dispatches `release.yml` on
   `main` with the tag as input).
3. Set the repository variable `PUBLISH_PYPI=true`:
   `gh variable set PUBLISH_PYPI --body true --repo ejlevin1/uni-plat-kit`.

The `release` workflow builds and uploads only the tagged package, so each run uses exactly one environment
and one publisher.

> **Status 2026-12-20: published.** `uni-plat-kit-core` 0.1.0, `uni-plat-kit-testing` 0.1.0 and `uni-plat-kit`
> 0.1.0 are on PyPI (https://pypi.org/project/uni-plat-kit-core/, https://pypi.org/project/uni-plat-kit-testing/,
> https://pypi.org/project/uni-plat-kit/), uploaded by `release.yml` through the three trusted publishers and
> environments above, from tags pushed by hand in dependency order (core, then testing, then the CLI). The
> publishers are now active (no longer pending), so the names are taken. release-please, once its App is set up,
> starts from these tags and the manifest (0.1.0): a `fix` proposes 0.1.1 and a `feat` 0.2.0
> (`bump-minor-pre-major`).

## 8. Checklist

- [ ] repo created public, `main` pushed, first CI green
- [ ] squash-only merges with the PR title as the commit
- [ ] Actions: read-only token default, no PR creation/approval by Actions, allowed-actions list
- [ ] release GitHub App created, installed, `RELEASE_APP_ID` + `RELEASE_APP_PRIVATE_KEY` set
- [ ] `main` ruleset requiring `all-checks`, `public-check`, `conventional-commits`
- [ ] tag ruleset for the three package tag patterns (App + admins may bypass)
- [ ] private vulnerability reporting, Dependabot alerts + security updates, secret scanning + push protection
- [ ] README placeholder note removed
- [x] (optional) three PyPI trusted publishers + three `pypi-<package>` environments + `PUBLISH_PYPI=true`
- [x] first releases `uni-plat-kit-core-v0.1.0`, `uni-plat-kit-testing-v0.1.0`, `uni-plat-kit-v0.1.0`
      tagged per CONTRIBUTING.md → Releases
