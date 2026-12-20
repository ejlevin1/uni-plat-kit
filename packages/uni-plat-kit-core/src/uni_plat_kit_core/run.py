"""The dry-run aware step runner and safe subprocess helpers.

- :class:`Ctx` runs a command's steps. Read-only commands (:meth:`Ctx.ro`) always run, even
  in a dry run. Mutating commands (:meth:`Ctx.mut`) and Python-level actions
  (:meth:`Ctx.act`) are announced as ``$ cmd`` / ``# description`` and executed only when
  not in a dry run. Every announced step is also kept in :attr:`Ctx.recorded`, so a plan
  is the list a dry run records.
- ``mut(argv, root=True)`` needs euid 0 (a ``@privileged`` command). Without ``root`` the
  child runs as the invoking user even when the tool itself runs under sudo.
- Subprocesses always get an argument list (never a shell string), are never run through a
  shell and never raise on a non-zero exit unless asked to (``check=True`` in ``mut``).
- All execution goes through one function, replaceable in tests with :func:`use_executor`
  (the ``command_recorder`` fixture of ``uni-plat-kit-testing``).
- Output goes through an :class:`Output`; :class:`PlainOutput` (the default) prints plain
  text. A CLI passes its own (e.g. a rich console) for colour.

Nothing here calls ``sudo`` or touches a password.
"""

from __future__ import annotations

import os
import plistlib
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Protocol, cast

from uni_plat_kit_core import privilege

__all__ = [
    "Ctx",
    "ExecRequest",
    "Executor",
    "Output",
    "PlainOutput",
    "RunAs",
    "StepError",
    "execute",
    "plist_cmd",
    "run_ro",
    "use_executor",
    "which",
]


class StepError(Exception):
    """A step failed. ``hint`` tells the user how to resume or undo (may be empty)."""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.hint = hint


# ---------------------------------------------------------------------------------------------
# execution (one replaceable function)
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class RunAs:
    """Run a child process as this user (real and effective ids)."""

    uid: int
    gid: int
    groups: tuple[int, ...]
    env: dict[str, str]


@dataclass(frozen=True)
class ExecRequest:
    """One subprocess to run: what :func:`execute` receives and an executor handles."""

    argv: tuple[str, ...]
    mutating: bool = False
    root: bool = False
    text: bool = True
    timeout: float | None = None
    run_as: RunAs | None = None

    def __str__(self) -> str:
        return shlex.join(self.argv)


class Executor(Protocol):
    """Runs an :class:`ExecRequest` and returns the completed process."""

    def __call__(self, request: ExecRequest) -> subprocess.CompletedProcess[Any]: ...


def _subprocess_executor(request: ExecRequest) -> subprocess.CompletedProcess[Any]:
    kwargs: dict[str, Any] = {}
    if request.run_as is not None and not privilege.is_simulated():
        ra = request.run_as
        kwargs = {"user": ra.uid, "group": ra.gid, "extra_groups": list(ra.groups), "env": ra.env}
    return subprocess.run(
        list(request.argv),
        capture_output=True,
        text=request.text,
        timeout=request.timeout,
        check=False,
        **kwargs,
    )


_executors: list[Executor] = []


def execute(request: ExecRequest) -> subprocess.CompletedProcess[Any]:
    """Run ``request`` with the active executor (a real subprocess unless a test replaced it)."""
    return (_executors[-1] if _executors else _subprocess_executor)(request)


@contextmanager
def use_executor(executor: Executor) -> Iterator[None]:
    """Test hook: route every subprocess of this module through ``executor`` inside the block."""
    _executors.append(executor)
    try:
        yield
    finally:
        for i in range(len(_executors) - 1, -1, -1):
            if _executors[i] is executor:
                del _executors[i]
                break


def _argv(argv: Sequence[str]) -> tuple[str, ...]:
    if isinstance(argv, str | bytes):
        raise TypeError("pass the command as a list of arguments, not a string (no shell is used)")
    out = tuple(argv)
    if not out or not all(isinstance(a, str) for a in out):
        raise TypeError(f"argv must be a non-empty list of str, got {argv!r}")
    return out


def run_ro(
    argv: Sequence[str], *, timeout: float | None = None, binary: bool = False
) -> subprocess.CompletedProcess[Any]:
    """Run a read-only command and return it; never raises on a non-zero exit.

    ``binary=True`` returns bytes (e.g. for plists). A timeout raises
    ``subprocess.TimeoutExpired`` and a missing program raises ``FileNotFoundError``, as
    ``subprocess.run`` does.
    """
    return execute(ExecRequest(_argv(argv), text=not binary, timeout=timeout))


def which(program: str) -> str | None:
    """Full path of ``program`` on ``PATH``, or None."""
    return shutil.which(program)


def plist_cmd(argv: Sequence[str], timeout: float | None = 60) -> dict[str, Any] | None:
    """Run a command that prints a plist (e.g. ``diskutil info -plist``); None on any failure."""
    try:
        proc = run_ro(argv, timeout=timeout, binary=True)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0 or not proc.stdout:
        return None
    try:
        data = plistlib.loads(proc.stdout)
    except (plistlib.InvalidFileException, ValueError):
        return None
    if not isinstance(data, dict) or data.get("Error"):
        return None
    return cast(dict[str, Any], data)


# ---------------------------------------------------------------------------------------------
# output
# ---------------------------------------------------------------------------------------------
class Output(Protocol):
    """Where a :class:`Ctx` reports progress. Text is passed through unchanged."""

    def message(self, text: str) -> None:
        """A progress line (``Ctx.say``)."""

    def step(self, text: str, *, dry_run: bool) -> None:
        """An announced step: a command (``mut``) or a ``# description`` (``act``/``note``)."""

    def command_output(self, text: str) -> None:
        """What an executed mutating command printed."""


@dataclass
class PlainOutput:
    """Plain-text :class:`Output` to stdout: ``$ cmd`` and ``[dry-run] $ cmd``."""

    def message(self, text: str) -> None:
        """Print ``text``."""
        sys.stdout.write(text + "\n")

    def step(self, text: str, *, dry_run: bool) -> None:
        """Print ``$ text`` (prefixed ``[dry-run]`` in a dry run)."""
        sys.stdout.write(("[dry-run] " if dry_run else "") + f"$ {text}\n")

    def command_output(self, text: str) -> None:
        """Print the command's output indented."""
        sys.stdout.write("".join(f"  {line}\n" for line in text.splitlines()))


# ---------------------------------------------------------------------------------------------
# the runner
# ---------------------------------------------------------------------------------------------
@dataclass
class Ctx:
    """A command's step runner. ``dry_run`` announces mutating steps without running them;
    ``quiet`` suppresses output (the steps are still recorded)."""

    dry_run: bool = False
    quiet: bool = False
    recorded: list[str] = field(default_factory=list)
    output: Output = field(default_factory=PlainOutput)

    def say(self, msg: str) -> None:
        """Report progress (suppressed when quiet)."""
        if not self.quiet:
            self.output.message(msg)

    def _announce(self, text: str) -> None:
        self.recorded.append(text)
        if not self.quiet:
            self.output.step(text, dry_run=self.dry_run)

    def note(self, text: str) -> None:
        """Record a non-command step (e.g. a verification) as ``# text``."""
        self._announce(f"# {text}")

    @staticmethod
    def ro(
        argv: Sequence[str], *, timeout: float | None = None, binary: bool = False
    ) -> subprocess.CompletedProcess[Any]:
        """Run a read-only command (always runs, even in a dry run); see :func:`run_ro`."""
        return run_ro(argv, timeout=timeout, binary=binary)

    def mut(
        self,
        argv: Sequence[str],
        *,
        root: bool = False,
        check: bool = True,
        what: str = "",
    ) -> subprocess.CompletedProcess[str] | None:
        """Announce, then (unless a dry run) run a mutating command. Returns None in a dry run.

        ``root=True`` needs euid 0 (else :class:`~uni_plat_kit_core.privilege.PrivilegeError`).
        Without it, when the tool runs as root the child runs as the invoking user.
        ``check=True`` raises :class:`StepError` on a non-zero exit, naming ``what``.
        """
        args = _argv(argv)
        self._announce(("(root) " if root else "") + shlex.join(args))
        if self.dry_run:
            return None
        run_as: RunAs | None = None
        if root:
            if not privilege.is_root():
                raise privilege.PrivilegeError(f"{args[0]} needs root; run the command with sudo")
        elif privilege.real_uid() == 0:
            if privilege.effective_uid() != 0:
                raise privilege.PrivilegeError("Ctx.mut called inside as_invoking_user(); spawn outside it")
            u = privilege.invoking_user()
            run_as = RunAs(
                uid=u.uid,
                gid=u.gid,
                groups=tuple(u.groups[: privilege.ngroups_max()]),  # setgroups(2) limit
                env={**os.environ, "HOME": str(u.home), "USER": u.name, "LOGNAME": u.name},
            )
        proc = execute(ExecRequest(args, mutating=True, root=root, run_as=run_as))
        out = ((proc.stdout or "") + (proc.stderr or "")).strip()
        if out and not self.quiet:
            self.output.command_output(out)
        if check and proc.returncode != 0:
            raise StepError(f"{what or shlex.join(args)} failed (exit {proc.returncode}): {out[-800:]}")
        return cast(subprocess.CompletedProcess[str], proc)

    def act(self, description: str, fn: Callable[[], Any]) -> Any:
        """A mutating Python-level action (rename, mkdir, symlink): announced as
        ``# description`` and, unless a dry run, run as the invoking user."""
        self._announce(f"# {description}")
        if self.dry_run:
            return None
        with privilege.as_invoking_user():
            return fn()
