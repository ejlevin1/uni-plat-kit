"""Fixtures: simulate another platform, root or a sudo caller, record subprocesses, and make
temporary trees that are always cleaned up.

All of them work through core's test hooks (``platforms.simulate``,
``privilege.simulate_identity``, ``run.use_executor``), so code under test needs no changes
and nothing real is touched: no test needs real root or another machine.
"""

from __future__ import annotations

import os
import pwd
import shutil
import stat
import subprocess
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from uni_plat_kit_core import platforms, privilege, run
from uni_plat_kit_core.platforms import PlatformInfo
from uni_plat_kit_core.privilege import InvokingUser
from uni_plat_kit_core.run import ExecRequest

__all__ = [
    "CommandRecorder",
    "FakePlatform",
    "Response",
    "TreeFactory",
    "command_recorder",
    "fake_platform",
    "fake_root",
    "fake_sudo_user",
    "fake_user",
    "isolated_home",
    "temp_tree",
]


# ---------------------------------------------------------------------------------------------
# platform
# ---------------------------------------------------------------------------------------------
class FakePlatform:
    """Callable returned by the ``fake_platform`` fixture.

    ``fake_platform("x86_64_linux")`` or ``fake_platform(os="linux")`` makes
    :mod:`uni_plat_kit_core.platforms` report that platform until the test ends (or until
    :meth:`reset`). Calls stack; the last one wins.
    """

    def __init__(self) -> None:
        self._stack = ExitStack()

    def __call__(self, key: str | None = None, *, os: str | None = None, arch: str | None = None) -> PlatformInfo:
        """Simulate ``key`` (or the given ``os``/``arch``) and return the simulated platform."""
        return self._stack.enter_context(platforms.simulate(key, os=os, arch=arch))

    def reset(self) -> None:
        """Back to the real platform (or to what ``--simulate-platform`` set)."""
        self._stack.close()


@pytest.fixture
def fake_platform() -> Iterator[FakePlatform]:
    """Simulate another OS/arch for this test: ``fake_platform("x86_64_linux")``.

    Affects code that asks :mod:`uni_plat_kit_core.platforms` at call time. Skip markers and
    folder conventions are decided at collection, before fixtures run: use
    ``--simulate-platform`` for those.
    """
    fake = FakePlatform()
    try:
        yield fake
    finally:
        fake.reset()


# ---------------------------------------------------------------------------------------------
# identity
# ---------------------------------------------------------------------------------------------
_SUDO_VARS = ("SUDO_USER", "SUDO_UID", "SUDO_GID", "SUDO_COMMAND")


@pytest.fixture
def fake_root(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Simulate euid/uid 0 from a *real root login* (no ``SUDO_*`` variables).

    ``@privileged`` refuses this (use ``fake_sudo_user`` for "ran with sudo");
    ``@requires_root`` and ``Ctx.mut(root=True)`` see root. No real uid switching happens.
    """
    for var in _SUDO_VARS:
        monkeypatch.delenv(var, raising=False)
    with privilege.simulate_identity(uid=0, euid=0):
        yield


@pytest.fixture
def fake_sudo_user(fake_root: None, monkeypatch: pytest.MonkeyPatch) -> InvokingUser:
    """Simulate ``sudo`` run by the current account: root plus ``SUDO_USER/UID/GID``.

    Returns the :class:`~uni_plat_kit_core.privilege.InvokingUser` that
    ``invoking_user()`` now resolves (the real account running the tests).
    """
    pw = pwd.getpwuid(os.getuid())
    monkeypatch.setenv("SUDO_USER", pw.pw_name)
    monkeypatch.setenv("SUDO_UID", str(pw.pw_uid))
    monkeypatch.setenv("SUDO_GID", str(pw.pw_gid))
    return privilege.invoking_user()


@pytest.fixture
def fake_user(monkeypatch: pytest.MonkeyPatch) -> Iterator[InvokingUser]:
    """Simulate a normal (non-root) run, even when the tests themselves run as root."""
    for var in _SUDO_VARS:
        monkeypatch.delenv(var, raising=False)
    uid = os.getuid() or pwd.getpwnam("nobody").pw_uid
    with privilege.simulate_identity(uid=uid, euid=uid):
        yield privilege.invoking_user()


# ---------------------------------------------------------------------------------------------
# subprocesses
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Response:
    """A canned result for commands starting with ``prefix``."""

    prefix: tuple[str, ...]
    stdout: str | bytes = ""
    stderr: str | bytes = ""
    returncode: int = 0


def _coerce(value: str | bytes, text: bool) -> str | bytes:
    if text:
        return value.decode() if isinstance(value, bytes) else value
    return value.encode() if isinstance(value, str) else value


@dataclass
class CommandRecorder:
    """Captures every subprocess :mod:`uni_plat_kit_core.run` would start, and answers it.

    Unknown commands succeed with empty output unless ``strict`` is set (then they fail the
    test). Register answers with :meth:`respond`; the longest matching prefix wins.
    Nothing is executed.
    """

    strict: bool = False
    requests: list[ExecRequest] = field(default_factory=list)
    _responses: list[Response] = field(default_factory=list)

    def respond(
        self,
        prefix: Sequence[str],
        *,
        stdout: str | bytes = "",
        stderr: str | bytes = "",
        returncode: int = 0,
    ) -> None:
        """Answer commands whose argv starts with ``prefix``."""
        self._responses.append(Response(tuple(prefix), stdout, stderr, returncode))

    def __call__(self, request: ExecRequest) -> subprocess.CompletedProcess[Any]:
        """The executor hook: record ``request`` and return the canned answer."""
        self.requests.append(request)
        matches = [r for r in self._responses if request.argv[: len(r.prefix)] == r.prefix]
        if not matches:
            if self.strict:
                raise AssertionError(f"unexpected command (strict command_recorder): {request}")
            resp = Response(request.argv)
        else:
            resp = max(matches, key=lambda r: len(r.prefix))
        return subprocess.CompletedProcess(
            list(request.argv),
            resp.returncode,
            _coerce(resp.stdout, request.text),
            _coerce(resp.stderr, request.text),
        )

    @property
    def argvs(self) -> list[list[str]]:
        """Every recorded command as an argv list, in order."""
        return [list(r.argv) for r in self.requests]

    @property
    def mutations(self) -> list[ExecRequest]:
        """Only the mutating commands (``Ctx.mut``) that would have run."""
        return [r for r in self.requests if r.mutating]

    def ran(self, *prefix: str) -> bool:
        """True if some recorded command starts with ``prefix``."""
        return any(r.argv[: len(prefix)] == prefix for r in self.requests)


@pytest.fixture
def command_recorder() -> Iterator[CommandRecorder]:
    """Record (and fake) every command run through ``uni_plat_kit_core.run`` in this test.

    ``command_recorder.respond(["diskutil", "info"], stdout=plist_bytes)`` sets an answer;
    ``command_recorder.argvs`` / ``.mutations`` / ``.ran("diskutil", "apfs")`` inspect.
    """
    recorder = CommandRecorder()
    with run.use_executor(recorder):
        yield recorder


# ---------------------------------------------------------------------------------------------
# temporary trees
# ---------------------------------------------------------------------------------------------
TreeSpec = Mapping[str, str | bytes | None]


def _force_rmtree(root: Path) -> None:
    def onexc(fn: Callable[..., Any], path: str, _exc: BaseException) -> None:
        os.chmod(path, stat.S_IRWXU)
        fn(path)

    if root.exists():
        for p in [root, *root.rglob("*")]:
            if p.is_dir() and not p.is_symlink():
                os.chmod(p, stat.S_IRWXU)
        shutil.rmtree(root, onexc=onexc)


class TreeFactory:
    """Callable returned by ``temp_tree``: builds trees and removes them at teardown."""

    def __init__(self, base: Path) -> None:
        self._base = base
        self._count = 0

    def __call__(self, spec: TreeSpec | None = None, *, name: str | None = None) -> Path:
        """Create a fresh directory with ``spec`` inside and return it.

        Keys are relative paths. A ``str``/``bytes`` value writes a file; ``None`` or a key
        ending in ``/`` makes a directory; a value starting with ``"->"`` makes a symlink
        (``{"link": "-> target"}``).
        """
        self._count += 1
        root = self._base / (name or f"tree{self._count}")
        root.mkdir(parents=True)
        for rel, value in (spec or {}).items():
            path = root / rel
            if rel.endswith("/") or value is None:
                path.mkdir(parents=True, exist_ok=True)
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(value, str) and value.startswith("->"):
                path.symlink_to(value[2:].strip())
            elif isinstance(value, bytes):
                path.write_bytes(value)
            else:
                path.write_text(value)
        return root

    def cleanup(self) -> None:
        """Remove everything this factory made (also read-only dirs and files)."""
        _force_rmtree(self._base)


@pytest.fixture
def temp_tree(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TreeFactory]:
    """Build file trees for a test: ``root = temp_tree({"a/b.txt": "hi", "empty/": None})``.

    Everything is removed when the test ends, read-only parts included.
    """
    factory = TreeFactory(tmp_path_factory.mktemp("upk-tree"))
    try:
        yield factory
    finally:
        factory.cleanup()


@pytest.fixture
def isolated_home(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A fresh empty ``$HOME`` (and ``$XDG_CONFIG_HOME``) for the test, removed afterwards.

    Note: code that resolves the home through the password database (such as
    ``invoking_user().home``) still sees the real home; point such code at a temp path
    through its own override.
    """
    home = tmp_path_factory.mktemp("upk-home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    try:
        yield home
    finally:
        _force_rmtree(home)
