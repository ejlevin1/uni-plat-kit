# Universal Platform Kit (uni-plat-kit)

Building blocks and a CLI for **platform-aware host tooling**: tools that change a machine
(volumes, mounts, kernel settings, services) and must know which platform they run on, when they
need root, and what they would do before they do it. Three packages, one uv workspace:

| package | import | use it when |
|---|---|---|
| [`uni-plat-kit-core`](packages/uni-plat-kit-core) | `uni_plat_kit_core` | you write a host tool in Python and want platform detection, a sudo privilege model and a dry-run step runner. Stdlib only, typed. |
| [`uni-plat-kit-testing`](packages/uni-plat-kit-testing) | `uni_plat_kit_testing` | you test such a tool with pytest: platform/OS/arch/tool/root markers, `tests/arch/<key>/` folder conventions, and fakes for platform, root, sudo and subprocesses. |
| [`uni-plat-kit`](packages/uni-plat-kit) | `uni_plat_kit` | you want the ready-made CLI (`uni-plat-kit`, short `upk`): host utilities for build machines. |

> **Repository URL:** `https://github.com/ejlevin1/uni-plat-kit` is a placeholder until the
> repository is created; the PyPI names are not published yet either.

## Install

Needs [uv](https://docs.astral.sh/uv/) and Python 3.12+ (uv fetches one if missing).

```sh
# the CLI, once on PyPI
uvx upk --help                                   # run once, no install
uv tool install uni-plat-kit                     # puts uni-plat-kit and upk in ~/.local/bin

# the CLI straight from git (works before PyPI: core comes from the same checkout)
uvx --from "git+https://github.com/ejlevin1/uni-plat-kit#subdirectory=packages/uni-plat-kit" uni-plat-kit --help
uv tool install "git+https://github.com/ejlevin1/uni-plat-kit@uni-plat-kit-v0.1.0#subdirectory=packages/uni-plat-kit"

# a released wheel (attached to each GitHub release)
uvx --from ./uni_plat_kit-0.1.0-py3-none-any.whl --with ./uni_plat_kit_core-0.1.0-py3-none-any.whl upk --help

# the libraries, in your own project
uv add uni-plat-kit-core
uv add --dev uni-plat-kit-testing
uv add "uni-plat-kit-core @ git+https://github.com/ejlevin1/uni-plat-kit#subdirectory=packages/uni-plat-kit-core"
```

From a checkout: `./uni-plat-kit …` (optional wrapper; handles `sudo`), or `uv run upk …`.

## The CLI

One command group per topic. First group: **`volume`** (macOS, Apple silicon). It moves a folder
onto its own APFS volume with fseventsd logging and Spotlight off, so heavy build churn stops
loading fseventsd. The folder's path does not change.

```sh
upk --help                                       # also shows which platform dirs loaded
upk volume plan ~/work-dir.noindex --name work-dir --quota 200g
sudo ~/.local/bin/upk volume move ~/work-dir.noindex --name work-dir --quota 200g
upk volume verify ~/work-dir.noindex
upk volume probe ~/work-dir.noindex              # FSEvents + kqueue still fire?
upk volume status [--json]
sudo ~/.local/bin/upk volume undo ~/work-dir.noindex [--delete-volume]
```

Every command takes `--dry-run`. Read-only checks still run, and mutating commands are printed
instead of run. `plan`, `verify` and `status` also take `--json`.

### What `volume move` does

1. **Preflight.** Refuses if SRC is not a real directory, if any process has files open under it
   (unless `--force-open`), if the name is taken, if space is short, or if SRC is larger than the
   quota (it warns above 80%).
2. **Create the volume.** Runs `diskutil apfs addVolume <container> APFS <NAME> -quota <SIZE>`,
   writes `.fseventsd/no_log`, runs `mdutil -i off` and chowns the volume to you.
3. **Remount.** `no_log` is only read at mount time.
4. **Copy.** Uses `ditto`, or Homebrew rsync 3 with `--copier rsync`. A sha256 tree compare must
   then show 0 differences.
5. **Rename** SRC to `_<basename>`. That copy is kept; you delete it yourself.
6. **Connect.**
   - `--mode mount` (default) mounts the volume at SRC. It adds an `/etc/fstab` line by volume
     UUID, tagged `# uni-plat-kit:<NAME>`, after backing up the file. It then checks that a
     plain `diskutil mount` lands at SRC.
   - `--mode symlink` links SRC to `/Volumes/<NAME>` instead.
7. **Exclude the volume from Time Machine** (on by default; `--no-tm-exclude` skips it). After
   the final mount it runs `tmutil addexclusion -v <mount>`. These are cache and work volumes
   that can be rebuilt; backing them up makes Time Machine copy gigabytes of churn every hour.
   The exclusion lives with the volume (by volume, not by path), so it survives remounts and
   mount-point changes. A volume that is already excluded is skipped. If `tmutil` fails or is
   not permitted, `move` prints a warning and the command to run by hand; the move still succeeds.
8. **Re-verify** through SRC and run the watch probe.
9. **Save state** in `~/.config/uni-plat-kit/volume-state.json`.

If a step fails, the error says how to resume (re-run the same command) or undo.

### Safety notes for `volume move`

- **Run `plan` (or `move --dry-run`) first** and read every step. Nothing is changed by either.
- **Stop everything that writes to the folder** (build agents, IDEs, file watchers). `move`
  refuses while files are open under it unless `--force-open`; don't use that flag casually.
- **The original is kept** as `_<basename>` next to the folder. The tool never deletes it;
  delete it yourself once `verify` passes and you have used the new volume for a while.
- **It edits `/etc/fstab`** (mount mode). The file is backed up first and only lines tagged
  `# uni-plat-kit:<NAME>` are ever touched; `undo` removes them.
- **The volume shares the container's free space;** the quota is the only bound. Pick one
  that leaves room for the rest of the disk.
- **FileVault/encryption, Time Machine and backups:** `plan` reports encryption. The new volume
  is **excluded from Time Machine by default**; pass `--no-tm-exclude` if its content must be
  backed up. `verify` and `status` show the state (✓ excluded, or ⚠ included with the
  `sudo tmutil addexclusion -v <mount>` fix). Content on the new volume is not in Spotlight.
- **Undo:** `sudo … volume undo <SRC>` removes the Time Machine exclusion (fine if it is already
  gone), unmounts, drops the fstab line and restores `_<basename>`; the volume is kept unless
  `--delete-volume`.

## The privileged-command model

Commands that need root carry `@privileged(reason=...)` (core; the CLI's version adds the Typer
help text), placed under `@app.command()`. The whole command runs under `sudo`: you enter the
password once, and the code inside never calls `sudo`.

- **Without root,** the command exits with code 2 and prints the exact re-run line,
  `sudo <same program> <same args>` (the wrapper path from a checkout, or the installed script's
  full path). `--dry-run` is exempt, so it shows the plan as your normal user.
- **A real root login** (no `SUDO_USER`) is refused, so `~`, file ownership and the state file
  always resolve to the person who ran sudo.
- **Help text** for these commands starts with `[requires sudo]` and gives the reason.
- **Root-only helpers** carry `@requires_root`: called outside a privileged run they raise
  `PrivilegeError`; dry runs are allowed. `Ctx.mut(argv, root=True)` checks the same thing.
- **The static audit** (`uni_plat_kit_core.privilege.audit`, run by the CLI's tests) fails if any
  Typer command can reach a `@requires_root` helper without being `@privileged`. A command that
  reaches root helpers only through a dry-run `Ctx` is marked `@dry_run_only`, as `plan` is.

Inside a privileged command only the root-only primitives run as root (`diskutil`, the
`.fseventsd/no_log` write, `mdutil`, `chown`, `tmutil addexclusion/removeexclusion -v`, the `/etc/fstab` backup
and install, and `lsof`, which as root sees every process). Everything else runs as the invoking
user: `Ctx.mut` without `root=True` spawns children with the user's uid/gid/groups (the `ditto`
copy, unless `--sudo-copy`); renames, mkdir and symlinks go through `Ctx.act`; the sha256
verification, the watch probe and state writes run inside `as_invoking_user()` (it switches
groups with `initgroups`, never `setgroups(getgroups())`, which fails on macOS for users in more
than 16 groups).

**Installed tool.** Run the script by its full path under sudo, `sudo ~/.local/bin/upk volume
move …` (sudo's `PATH` usually lacks `~/.local/bin`); the missing-sudo error prints that line.
**From a checkout,** the `./uni-plat-kit` wrapper finds `uv` by absolute path, syncs the venv as
the invoking user (`sudo -u $SUDO_USER uv sync --frozen --inexact --package uni-plat-kit`) and
runs the venv's script as root with `PYTHONDONTWRITEBYTECODE=1`, so no root-owned files land in
the project, `.venv` or `~/.cache/uv`.

```python
from uni_plat_kit_core.privilege import requires_root
from uni_plat_kit.lib.common import Ctx
from uni_plat_kit.lib.privilege import privileged


@requires_root
def set_sysctl(ctx: Ctx, key: str, value: str) -> None:
    ctx.mut(["sysctl", f"{key}={value}"], root=True)


@app.command()
@privileged(reason="changes a kernel sysctl")
def tune(dry_run: bool = False) -> None:
    """Tune the kernel for builds."""
    set_sysctl(Ctx(dry_run=dry_run), "kern.maxfiles", "524288")
```

## Platform layout

`uni_plat_kit_core.platforms.current_key()` gives the platform key `<arch>_<os>`, for example
`arm64_darwin` or `x86_64_linux` (`aarch64` → `arm64`, `amd64`/`x64` → `x86_64`). It is the
**only** place that reads the platform; a ruff `banned-api` rule (TID251) rejects
`platform.machine`, `platform.system`, `platform.uname`, `sys.platform` and `os.uname` anywhere
else in the workspace.

Platform code lives in `packages/uni-plat-kit/src/uni_plat_kit/arch/<key>/`, normal packages
with plain imports (`from uni_plat_kit.arch.arm64_darwin.mount import apfs`). `cli.build_app`
registers each platform's groups behind a platform check, so other platforms never import them:

```python
if platform_key == "arm64_darwin":
    from uni_plat_kit.arch.arm64_darwin.cmds import volume

    root.add_typer(volume.app, name="volume")
```

The wheels are pure (`py3-none-any`); `pyobjc-framework-FSEvents` is pulled in only on macOS
through an environment marker. Only the `uni_plat_kit*` packages are installed.

## Testing conventions (for this repo and for consumers)

```sh
uv add --dev uni-plat-kit-testing      # the plugin loads itself (pytest11 entry point)
```

- **Folder conventions:** tests in `tests/arch/<key>/`, `tests/os/<os>/` and `tests/root/` are
  marked automatically. On another platform (or without root) the directory is **not imported**
  (neither modules nor `conftest.py`); each file is reported as one skip, e.g.
  `SKIPPED tests/arch/arm64_darwin/test_volume_cli.py: requires arm64_darwin (this is x86_64_linux)`,
  and the summary lists what was left out. CI on Ubuntu checks for that line.
- **Markers:** `platform(...)`, `os_only(...)`, `arch_only(...)`, `requires_tool(...)`,
  `requires_root`, `integration` / `slow` (opt-in with `--run-integration` / `--run-slow`). All
  registered; `--strict-markers` is on here.
- **Fixtures:** `fake_platform`, `fake_root`, `fake_sudo_user`, `fake_user`, `command_recorder`,
  `temp_tree`, `isolated_home`.
- **Simulating another platform:** `uv run pytest --simulate-platform x86_64_linux`.

## Layout

```
pyproject.toml, uv.lock             # uv workspace root (not published); shared ruff/mypy/pytest config
release-please-config.json          # per-package releases (+ .release-please-manifest.json)
packages/uni-plat-kit-core/         # platforms.py, privilege.py, run.py
packages/uni-plat-kit-testing/      # plugin.py (pytest11), markers.py, layout.py, fixtures.py; pytester tests
packages/uni-plat-kit/              # cli.py, cmds/, lib/, arch/arm64_darwin/{cmds,mount,watch}/; tests/arch/arm64_darwin/
uni-plat-kit                        # optional checkout wrapper (handles sudo)
scripts/                            # hooks and checks: commit messages, versions, dists, skill, public check, wheel smoke tests
tests/                              # repo-level tests
.claude/skills/uni-plat-kit-dev/    # coding standards (AGENTS.md / CLAUDE.md require it)
```

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md) (hooks, commit scopes, releases) and the coding standards in
[`.claude/skills/uni-plat-kit-dev/SKILL.md`](.claude/skills/uni-plat-kit-dev/SKILL.md).

```sh
uv sync && scripts/install-hooks.sh
uv run ruff check && uv run ruff format --check && uv run mypy
uv run pytest && uv run pytest --simulate-platform x86_64_linux
uv build --all-packages && scripts/smoke-wheels.sh dist
```

## License

MIT, see [LICENSE](LICENSE).
