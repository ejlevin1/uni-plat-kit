# uni-plat-kit-testing

A pytest plugin for platform-aware host tools, from [Universal Platform Kit](https://github.com/ejlevin1/uni-plat-kit).
Install it and pytest loads it automatically (`pytest11` entry point).

```sh
uv add --dev uni-plat-kit-testing
```

**Markers** (all registered, so `--strict-markers` passes). On a mismatch the test is *skipped*
with a reason such as `requires arm64_darwin (this is x86_64_linux)`, never failed.

| marker | runs when |
|---|---|
| `@pytest.mark.platform("arm64_darwin", ...)` | the platform key matches |
| `@pytest.mark.os_only("darwin" \| "linux", ...)` | `sys.platform` matches |
| `@pytest.mark.arch_only("arm64" \| "x86_64", ...)` | the CPU architecture matches (`aarch64` = `arm64`) |
| `@pytest.mark.requires_tool("diskutil", ...)` | every program is on `PATH` |
| `@pytest.mark.requires_root` | the tests run as root |
| `@pytest.mark.integration` / `@pytest.mark.slow` | `--run-integration` / `--run-slow` is given |

**Folder conventions.** Tests in `tests/arch/<key>/`, `tests/os/<os>/` and `tests/root/` get the
matching marker automatically. On a mismatch the directory is **not imported** (neither its test
modules nor its `conftest.py`, which may import platform-only modules); each test file is
reported as one skipped test, and the terminal summary lists the directories left out and why.

**Fixtures**

- `fake_platform("x86_64_linux")`: code asking `uni_plat_kit_core.platforms` sees that platform.
- `fake_root`, `fake_sudo_user`, `fake_user`: exercise `@privileged` / `@requires_root` paths without real root.
- `command_recorder`: records every command `uni_plat_kit_core.run` would execute and answers it
  (`command_recorder.respond(["diskutil", "info"], stdout=...)`); nothing runs.
- `temp_tree({"a/b.txt": "hi", "empty/": None})`, `isolated_home`: temporary trees, always removed.

**Options:** `--simulate-platform KEY` runs the whole session as if on another platform (markers,
folder conventions and `uni_plat_kit_core.platforms`), e.g. to check that a Linux CI run skips the
macOS tests cleanly. Ini `upk_test_dirs` changes the directory name that starts a convention
(default `tests`).

```python
import pytest


@pytest.mark.os_only("darwin")
@pytest.mark.requires_tool("diskutil")
def test_plan_records_diskutil(command_recorder, fake_sudo_user): ...
```

MIT licensed.
