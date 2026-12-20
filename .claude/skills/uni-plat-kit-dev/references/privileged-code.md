# Privileged code

The model (core `uni_plat_kit_core.privilege`): a command that needs root runs **as a whole**
under `sudo` — one password prompt — and nothing inside ever calls `sudo`.

## Decorators

```python
from uni_plat_kit_core.privilege import dry_run_only, requires_root
from uni_plat_kit.lib.common import Ctx
from uni_plat_kit.lib.privilege import privileged  # core's @privileged + "[requires sudo]" Typer help


@requires_root
def set_sysctl(ctx: Ctx, key: str, value: str) -> None:
    ctx.mut(["sysctl", f"{key}={value}"], root=True)


@app.command()
@privileged(reason="changes a kernel sysctl")  # under @app.command()
def tune(dry_run: DryRun = False) -> None:
    """Tune the kernel for builds."""
    set_sysctl(Ctx(dry_run=dry_run), "kern.maxfiles", "524288")
```

- `@privileged(reason=…)`: without root → exit 2 and the exact `sudo <program> <same args>`
  line (`$UNI_PLAT_KIT_WRAPPER` or `sys.argv[0]`); `--dry-run` is exempt and runs as the user;
  a real root login (no `SUDO_USER`/`SUDO_UID`) is refused so `~` and ownership resolve to a
  person. Outside the CLI use core's `privileged` (framework-neutral; no help text).
- `@requires_root`: helper may only run inside a privileged run with euid 0, or with a dry-run
  `ctx` as first argument (then it only prints). Raises `PrivilegeError` otherwise.
- `@dry_run_only`: an unprivileged command (like `volume plan`) that reaches root helpers only
  through `Ctx(dry_run=True)`.
- `privilege.audit(src)` (test `test_audit_no_unprivileged_path_to_root_helpers`) fails when a
  Typer command can reach a `@requires_root` helper without `@privileged`/`@dry_run_only`.

## Who runs what

| runs as root | runs as the invoking user |
|---|---|
| `ctx.mut(argv, root=True)`: diskutil, `.fseventsd/no_log`, mdutil, chown, `tmutil -v`, `/etc/fstab` backup + install, `lsof` (sees all processes) | `ctx.mut(argv)` without `root` (spawned with the user's uid/gid/groups/HOME), e.g. `ditto`; `ctx.act(...)` (renames, mkdir, symlinks); code inside `with as_invoking_user():` (verification, probe, state writes) |

- `invoking_user()` resolves the person from `SUDO_UID`/`SUDO_GID` via the password database —
  never from `HOME` or `SUDO_USER` alone.
- Never call `Ctx.mut` inside `as_invoking_user()` (it refuses: it would spawn with a dropped
  euid but root real uid).
- Root-owned files must not land in the project, `.venv` or `~/.cache/uv`: the checkout wrapper
  syncs as the user and runs with `PYTHONDONTWRITEBYTECODE=1`.

## Testing privileged code (never with real root)

- `fake_user`: a normal run → `@privileged` exits 2 with the re-run line.
- `fake_root`: a real root login → refused by `@privileged`; root helpers see euid 0.
- `fake_sudo_user`: sudo by the current account → the full privileged path, with
  `command_recorder` so no command really runs.
- Real-root tests go in `tests/root/` (or `@pytest.mark.requires_root`) and must still be
  harmless; they are skipped unless the run is root.
