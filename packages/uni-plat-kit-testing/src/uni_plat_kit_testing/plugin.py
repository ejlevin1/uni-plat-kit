"""The pytest plugin (auto-loaded through the ``pytest11`` entry point).

- Registers the markers in :data:`uni_plat_kit_testing.markers.MARKERS` (``--strict-markers``
  safe) and turns them into skips with a reason such as
  ``requires arm64_darwin (this is x86_64_linux)``. Tests are skipped, never failed, on the
  wrong platform.
- Applies the folder conventions of :mod:`uni_plat_kit_testing.layout`. A directory for
  another platform (or ``tests/root/`` without root) is not imported; each of its test files
  is reported as one skipped test, and the terminal summary lists the directories left out.
- Options: ``--simulate-platform KEY`` (pretend to be another platform for the whole run,
  through ``uni_plat_kit_core.platforms.simulate``), ``--run-integration``, ``--run-slow``.
  Ini option ``upk_test_dirs``: directory names that start a convention (default ``tests``).
- Provides the fixtures of :mod:`uni_plat_kit_testing.fixtures`.
"""

from __future__ import annotations

import fnmatch
from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import pytest

from uni_plat_kit_core import platforms, privilege
from uni_plat_kit_testing.fixtures import (
    command_recorder,
    fake_platform,
    fake_root,
    fake_sudo_user,
    fake_user,
    isolated_home,
    temp_tree,
)
from uni_plat_kit_testing.layout import DEFAULT_TEST_DIRS, Convention, classify, classify_dir
from uni_plat_kit_testing.markers import (
    MARKERS,
    RunEnv,
    skip_reason_arch,
    skip_reason_integration,
    skip_reason_os,
    skip_reason_platform,
    skip_reason_root,
    skip_reason_slow,
    skip_reason_tools,
)

__all__ = [
    "command_recorder",
    "fake_platform",
    "fake_root",
    "fake_sudo_user",
    "fake_user",
    "isolated_home",
    "run_env",
    "temp_tree",
]

_STATE = pytest.StashKey["_PluginState"]()


class _PluginState:
    def __init__(self, env: RunEnv, test_dirs: tuple[str, ...], stack: ExitStack) -> None:
        self.env = env
        self.test_dirs = test_dirs
        self.stack = stack
        self.left_out: dict[str, str] = {}  # convention label -> reason


def _state(config: pytest.Config) -> _PluginState:
    return config.stash[_STATE]


def run_env(config: pytest.Config) -> RunEnv:
    """The platform, euid and options the skip rules use for this run."""
    return _state(config).env


# ---------------------------------------------------------------------------------------------
# options and setup
# ---------------------------------------------------------------------------------------------
def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("uni-plat-kit", "uni-plat-kit platform-aware testing")
    group.addoption(
        "--simulate-platform",
        metavar="KEY",
        default=None,
        help="pretend to run on platform KEY (e.g. x86_64_linux) for markers, folder conventions "
        "and uni_plat_kit_core.platforms",
    )
    group.addoption("--run-integration", action="store_true", default=False, help="run tests marked integration")
    group.addoption("--run-slow", action="store_true", default=False, help="run tests marked slow")
    parser.addini(
        "upk_test_dirs",
        type="linelist",
        default=list(DEFAULT_TEST_DIRS),
        help="directory names that start a folder convention (<name>/arch/<key>/, <name>/os/<os>/, <name>/root/)",
    )


def pytest_configure(config: pytest.Config) -> None:
    for name, help_text in MARKERS.items():
        config.addinivalue_line("markers", help_text if help_text.startswith(name) else f"{name}: {help_text}")
    stack = ExitStack()
    key = config.getoption("--simulate-platform")
    if key:
        try:
            stack.enter_context(platforms.simulate(key))
        except ValueError as exc:
            raise pytest.UsageError(f"--simulate-platform: {exc}") from None
    env = RunEnv(
        platform=platforms.current(),
        euid=privilege.effective_uid(),
        run_integration=bool(config.getoption("--run-integration")),
        run_slow=bool(config.getoption("--run-slow")),
    )
    config.stash[_STATE] = _PluginState(env, tuple(config.getini("upk_test_dirs")), stack)


def pytest_unconfigure(config: pytest.Config) -> None:
    state = config.stash.get(_STATE, None)
    if state is not None:
        state.stack.close()


def pytest_report_header(config: pytest.Config) -> str:
    env = run_env(config)
    simulated = " (simulated)" if config.getoption("--simulate-platform") else ""
    return f"uni-plat-kit-testing: platform {env.platform.key}{simulated}, euid {env.euid}"


# ---------------------------------------------------------------------------------------------
# folder conventions: never import a directory meant for another platform
# ---------------------------------------------------------------------------------------------
class _Anchored:
    """Mixin: resolve hooks/conftests from outside the skipped directory, so its conftest.py
    is never imported either."""

    _upk_anchor: Path
    session: pytest.Session

    @property
    def ihook(self) -> Any:
        return self.session.gethookproxy(self._upk_anchor)


class _SkippedItem(_Anchored, pytest.Item):
    def __init__(self, *, reason: str, anchor: Path, **kwargs: Any) -> None:
        self._upk_anchor = anchor
        super().__init__(**kwargs)
        self.add_marker(pytest.mark.skip(reason=reason))

    def runtest(self) -> None:  # pragma: no cover - always skipped
        raise AssertionError("unreachable: this item is always skipped")

    def reportinfo(self) -> tuple[Path, int, str]:
        return self.path, 0, self.name


class _SkippedFile(_Anchored, pytest.File):
    """Stands in for a test file of another platform without importing it."""

    upk_reason: str
    upk_convention: Convention

    def collect(self) -> Iterator[pytest.Item]:
        item = _SkippedItem.from_parent(self, name=self.path.name, reason=self.upk_reason, anchor=self._upk_anchor)
        _add_convention_marker(item, self.upk_convention)
        yield item


class _SkippedDir(_Anchored, pytest.File):
    """Stands in for a whole directory of another platform. Deliberately *not* a
    ``pytest.Directory``: pytest imports a Directory's conftest.py before collecting it."""

    upk_reason: str
    upk_convention: Convention

    def collect(self) -> Iterator[pytest.Collector]:
        patterns = self.config.getini("python_files")
        for path in sorted(self.path.rglob("*.py")):
            if "__pycache__" in path.parts or not any(fnmatch.fnmatch(path.name, p) for p in patterns):
                continue
            node = _SkippedFile.from_parent(self, path=path)
            node._upk_anchor = self._upk_anchor
            node.upk_reason = self.upk_reason
            node.upk_convention = self.upk_convention
            yield node


@pytest.hookimpl(tryfirst=True)
def pytest_collect_directory(path: Path, parent: pytest.Collector) -> pytest.Collector | None:
    state = _state(parent.config)
    conv = classify_dir(path, state.test_dirs)
    if conv is None:
        return None
    reason = conv.skip_reason(state.env)
    if reason is None:
        return None
    state.left_out[conv.label] = reason
    node = _SkippedDir.from_parent(parent, path=path)
    node._upk_anchor = path.parent
    node.upk_reason = reason
    node.upk_convention = conv
    return node


def _add_convention_marker(item: pytest.Item, conv: Convention) -> None:
    if conv.kind == "arch":
        item.add_marker(pytest.mark.platform(conv.value))
    elif conv.kind == "os":
        item.add_marker(pytest.mark.os_only(conv.value))
    else:
        item.add_marker(pytest.mark.requires_root)


# ---------------------------------------------------------------------------------------------
# markers -> skips
# ---------------------------------------------------------------------------------------------
def _skip_reason(item: pytest.Item, env: RunEnv) -> str | None:
    for marker in item.iter_markers("platform"):
        if reason := skip_reason_platform(marker.args, env):
            return reason
    for marker in item.iter_markers("os_only"):
        if reason := skip_reason_os(marker.args, env):
            return reason
    for marker in item.iter_markers("arch_only"):
        if reason := skip_reason_arch(marker.args, env):
            return reason
    for marker in item.iter_markers("requires_tool"):
        if reason := skip_reason_tools(marker.args, env):
            return reason
    if item.get_closest_marker("requires_root") and (reason := skip_reason_root(env)):
        return reason
    if item.get_closest_marker("integration") and (reason := skip_reason_integration(env)):
        return reason
    if item.get_closest_marker("slow") and (reason := skip_reason_slow(env)):
        return reason
    return None


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    state = _state(config)
    for item in items:
        if isinstance(item, _SkippedItem):
            continue
        conv = classify(item.path, state.test_dirs)
        if conv is not None:
            _add_convention_marker(item, conv)
        try:
            reason = _skip_reason(item, state.env)
        except ValueError as exc:
            raise pytest.UsageError(f"{item.nodeid}: {exc}") from None
        if reason:
            item.add_marker(pytest.mark.skip(reason=reason))


def pytest_terminal_summary(terminalreporter: Any, exitstatus: int, config: pytest.Config) -> None:
    state = _state(config)
    if state.left_out:
        parts = [f"{label} ({reason})" for label, reason in sorted(state.left_out.items())]
        terminalreporter.write_line(
            f"uni-plat-kit-testing: platform {state.env.platform.key}: not imported, reported as skipped: "
            + ", ".join(parts),
            yellow=True,
        )
