# uni-plat-kit-core

Stdlib-only building blocks for host tools, from [Universal Platform Kit](https://github.com/ejlevin1/uni-plat-kit).
No third-party dependencies, fully typed (mypy strict, `py.typed`).

```sh
uv add uni-plat-kit-core
```

| module | what it gives you |
|---|---|
| `uni_plat_kit_core.platforms` | The **only** reader of the host platform: `current_key()` (`arm64_darwin`, `x86_64_linux` ...), `os_name()`, `arch()`, `is_macos()`, `is_linux()`, the alias map (`aarch64` -> `arm64`, `amd64`/`x64` -> `x86_64`) and a test hook, `simulate("x86_64_linux")`. |
| `uni_plat_kit_core.privilege` | The sudo model: `@privileged(reason=...)` commands run whole under `sudo` (dry runs exempt), `@requires_root` guards root-only helpers, `invoking_user()` resolves the person behind `sudo`, `as_invoking_user()` drops privileges for user work, `audit()` checks statically that no unprivileged command reaches a root helper. Framework-neutral. |
| `uni_plat_kit_core.run` | `Ctx`, a dry-run aware step runner: read-only commands always run, mutating commands and actions are announced and only run when not in a dry run, and every step is recorded (a plan is what a dry run records). Safe subprocess helpers: argv lists only, never a shell. |

```python
from uni_plat_kit_core import platforms
from uni_plat_kit_core.privilege import privileged, requires_root
from uni_plat_kit_core.run import Ctx


@requires_root
def set_sysctl(ctx: Ctx, key: str, value: str) -> None:
    ctx.mut(["sysctl", f"{key}={value}"], root=True)


@privileged(reason="changes a kernel sysctl")
def tune(*, dry_run: bool = False) -> None:
    ctx = Ctx(dry_run=dry_run)
    if platforms.is_macos():
        set_sysctl(ctx, "kern.maxfiles", "524288")
```

Without root, `tune()` exits with code 2 and prints the exact `sudo …` line to re-run;
`tune(dry_run=True)` prints `[dry-run] $ (root) sysctl kern.maxfiles=524288` and changes nothing.

Test code with [`uni-plat-kit-testing`](https://pypi.org/project/uni-plat-kit-testing/)
(`fake_platform`, `fake_root`, `fake_sudo_user`, `command_recorder`). MIT licensed.
