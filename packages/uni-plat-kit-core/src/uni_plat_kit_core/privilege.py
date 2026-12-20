"""The privilege model: one ``sudo`` up front, root only where it is needed.

A command that needs root runs *as a whole* under ``sudo`` (one password prompt); nothing
inside ever shells out to ``sudo``. This module is framework-neutral: it knows nothing about
Typer or any other CLI library (``uni_plat_kit`` adds the Typer help text on top).

``@privileged(reason=...)`` on a command function:
  - records it in :data:`PRIVILEGED`;
  - before any work: a dry run (``dry_run=True`` keyword) runs as the normal user; otherwise
    the effective uid must be 0, else it reports the exact ``sudo <program> <same args>``
    re-run line and exits with code 2; a real root login (no ``SUDO_USER``/``SUDO_UID``) is
    refused, so ``~`` and file ownership always resolve to a real person;
  - marks the run as privileged for ``@requires_root``.

``@requires_root`` on helpers that call root-only primitives. At call time it raises
:class:`PrivilegeError` unless the call is a dry run (a first argument with a truthy
``dry_run`` attribute, such as :class:`uni_plat_kit_core.run.Ctx`) or happens inside a
``@privileged`` command with euid 0. :func:`audit` checks the same rule statically.

``@dry_run_only`` marks an unprivileged command that reaches root helpers only through a
dry-run context, so they print and never execute.

Running as the invoking user inside a privileged command:
  - :func:`invoking_user` resolves name/uid/gid/home from ``SUDO_UID``/``SUDO_GID``;
  - :func:`as_invoking_user` drops the *effective* uid/gid around Python-level work and puts
    root back afterwards;
  - ``Ctx.mut(argv)`` without ``root=True`` spawns children fully as the invoking user.

Tests simulate root with :func:`simulate_identity` (the ``fake_root`` / ``fake_sudo_user``
fixtures of ``uni-plat-kit-testing``); no test needs real root.
"""

from __future__ import annotations

import ast
import contextvars
import functools
import grp
import os
import pwd
import shlex
import sys
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

__all__ = [
    "DRY_RUN_ONLY",
    "EXIT_PRIVILEGE",
    "PRIVILEGED",
    "ROOT_HELPERS",
    "WRAPPER_ENV",
    "InvokingUser",
    "PrivilegeError",
    "as_invoking_user",
    "audit",
    "check_privilege",
    "dry_run_only",
    "effective_uid",
    "invoking_user",
    "is_root",
    "is_simulated",
    "ngroups_max",
    "privilege_reason",
    "privileged",
    "real_uid",
    "requires_root",
    "rerun_command",
    "set_reporter",
    "simulate_identity",
    "wrapper_path",
]

F = TypeVar("F", bound=Callable[..., Any])

PRIVILEGED: dict[str, str] = {}
"""``"module.function"`` -> reason, for every ``@privileged`` command."""
ROOT_HELPERS: set[str] = set()
"""``"module.function"`` of every ``@requires_root`` helper."""
DRY_RUN_ONLY: set[str] = set()
"""``"module.function"`` of every ``@dry_run_only`` command."""

EXIT_PRIVILEGE = 2
"""Exit code when a privileged command runs without sudo or from a real root login."""

WRAPPER_ENV = "UNI_PLAT_KIT_WRAPPER"
"""Environment variable naming the program to show in the ``sudo ...`` re-run line (set by a
checkout wrapper script); defaults to ``sys.argv[0]``."""

_ACTIVE: contextvars.ContextVar[bool] = contextvars.ContextVar("uni_plat_kit_privileged", default=False)


class PrivilegeError(RuntimeError):
    """A root-only helper was called outside a privileged (root) command."""


# ---------------------------------------------------------------------------------------------
# identity (with a test hook)
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class _Identity:
    uid: int
    euid: int


_simulated: list[_Identity] = []


def real_uid() -> int:
    """The real uid (``os.getuid()``, or the simulated one in tests)."""
    return _simulated[-1].uid if _simulated else os.getuid()


def effective_uid() -> int:
    """The effective uid (``os.geteuid()``, or the simulated one in tests)."""
    return _simulated[-1].euid if _simulated else os.geteuid()


def is_root() -> bool:
    """True when the effective uid is 0."""
    return effective_uid() == 0


def is_simulated() -> bool:
    """True while :func:`simulate_identity` is active (no real uid switching happens then)."""
    return bool(_simulated)


@contextmanager
def simulate_identity(*, uid: int, euid: int | None = None) -> Iterator[None]:
    """Test hook: report ``uid``/``euid`` instead of the process's real ids.

    While active, :func:`as_invoking_user` does not call ``seteuid`` and ``Ctx.mut`` does not
    switch users for children (the process is not really root). Production code must never
    call it; use the ``fake_root`` / ``fake_sudo_user`` fixtures in tests.
    """
    ident = _Identity(uid=uid, euid=uid if euid is None else euid)
    _simulated.append(ident)
    try:
        yield
    finally:
        for i in range(len(_simulated) - 1, -1, -1):
            if _simulated[i] is ident:
                del _simulated[i]
                break


@dataclass(frozen=True)
class InvokingUser:
    """The human behind a command: the ``sudo`` caller, or the current user."""

    name: str
    uid: int
    gid: int
    home: Path

    @property
    def groups(self) -> list[int]:
        """Supplementary group ids of the user (``getgrouplist``)."""
        return os.getgrouplist(self.name, self.gid)

    @property
    def group_name(self) -> str:
        """Name of the primary group (the gid as text when it has no name)."""
        try:
            return grp.getgrgid(self.gid).gr_name
        except KeyError:
            return str(self.gid)


def invoking_user() -> InvokingUser:
    """The human behind the command: ``SUDO_UID``/``SUDO_GID`` under sudo, else the current user.

    The account is looked up by uid in the password database (never trusting ``SUDO_USER``
    or ``HOME`` for the home directory), so ``~`` resolves to the real person under sudo.
    """
    sudo_uid = os.environ.get("SUDO_UID", "")
    if real_uid() == 0 and sudo_uid.isdigit() and sudo_uid != "0":
        pw = pwd.getpwuid(int(sudo_uid))
        sudo_gid = os.environ.get("SUDO_GID", "")
        gid = int(sudo_gid) if sudo_gid.isdigit() else pw.pw_gid
    else:
        pw = pwd.getpwuid(real_uid())
        gid = pw.pw_gid
    return InvokingUser(pw.pw_name, pw.pw_uid, gid, Path(pw.pw_dir))


def ngroups_max() -> int:
    """How many supplementary groups ``setgroups(2)`` accepts (``SC_NGROUPS_MAX``; 16 on macOS).

    Anything that hands a group list to ``setgroups`` (directly or through
    ``subprocess``'s ``extra_groups``) must clamp to this: on macOS ``getgroups()`` and
    ``getgrouplist()`` can return more groups than ``setgroups`` takes (dynamic group
    membership), and ``setgroups`` then fails with ``ValueError: too many groups``.
    """
    try:
        limit = os.sysconf("SC_NGROUPS_MAX")
    except (ValueError, OSError):
        limit = -1
    return limit if limit > 0 else 16


def _restore_root(egid: int, root_name: str) -> None:
    """Put euid 0, ``egid`` and root's groups back, in that order, attempting every step.

    euid comes first because the other two need it. Every step is tried even if an earlier
    one failed, and the first error is raised only after all attempts, so a failing group
    restore can never leave the process with a dropped euid/egid.
    """
    first: BaseException | None = None
    steps: tuple[Callable[[], None], ...] = (
        lambda: os.seteuid(0),
        lambda: os.setegid(egid),
        lambda: os.initgroups(root_name, egid),
    )
    for step in steps:
        try:
            step()
        except (OSError, ValueError) as exc:
            first = first or exc
    if first is not None:
        raise first


@contextmanager
def as_invoking_user() -> Iterator[InvokingUser]:
    """Drop the effective uid/gid to the invoking user for the block, then restore root.

    A no-op when not root, when the invoking user is root, under :func:`simulate_identity`,
    and when already dropped (nested use).

    Groups are switched with ``initgroups(3)``, never by saving ``getgroups()`` and handing it
    back to ``setgroups()``: on macOS ``getgroups()`` reports the dynamic membership list,
    which can be longer than ``setgroups`` accepts (``ValueError: too many groups``) and is
    not what ``setgroups`` set anyway. ``initgroups`` is what ``login`` and ``sudo`` use: the
    block gets the user's full group set (macOS resolves more than 16 dynamically) and the
    restore gives root its standard groups from the group database, which is also what
    ``sudo`` started the command with (unless sudoers sets ``preserve_groups``).

    Restore order is euid, egid, groups; every step is attempted and an error is re-raised
    only afterwards, so the process is never left half-switched.
    """
    user = invoking_user()
    if not is_root() or user.uid == 0 or is_simulated():
        yield user
        return
    saved_egid = os.getegid()
    root_name = pwd.getpwuid(0).pw_name
    try:
        os.initgroups(user.name, user.gid)
        os.setegid(user.gid)
        os.seteuid(user.uid)
    except BaseException:
        _restore_root(saved_egid, root_name)
        raise
    try:
        yield user
    finally:
        _restore_root(saved_egid, root_name)


# ---------------------------------------------------------------------------------------------
# the gate
# ---------------------------------------------------------------------------------------------
def _plain_reporter(message: str) -> None:
    print(message, file=sys.stderr)


_reporter: Callable[[str], None] = _plain_reporter


def set_reporter(reporter: Callable[[str], None] | None) -> None:
    """Route the gate's error messages (plain text, first line starts with ``error:``).

    The default prints to ``sys.stderr``; a CLI can pass a function that adds colour.
    ``None`` restores the default.
    """
    global _reporter
    _reporter = reporter or _plain_reporter


def wrapper_path() -> str:
    """The program to re-run under sudo: ``$UNI_PLAT_KIT_WRAPPER`` or ``sys.argv[0]``."""
    return os.environ.get(WRAPPER_ENV) or sys.argv[0]


def rerun_command(argv: Iterable[str] | None = None) -> str:
    """``sudo <program> <args>`` as a shell-quoted line (``argv`` defaults to ``sys.argv[1:]``)."""
    args = list(sys.argv[1:] if argv is None else argv)
    return shlex.join(["sudo", wrapper_path(), *args])


def check_privilege(reason: str, dry_run: bool) -> None:
    """The ``@privileged`` gate. Returns when the run may proceed; else reports and exits 2.

    Raises ``SystemExit(EXIT_PRIVILEGE)`` when not root (the message names the exact re-run
    line) and when root came from a real root login rather than ``sudo``.
    """
    if dry_run:
        return
    if not is_root():
        _reporter(
            f"error: this command requires sudo ({reason}).\n"
            f"re-run: {rerun_command()}\n"
            "or add --dry-run to see the plan without root."
        )
        raise SystemExit(EXIT_PRIVILEGE)
    sudo_uid = os.environ.get("SUDO_UID", "")
    if not os.environ.get("SUDO_USER") or not sudo_uid or sudo_uid == "0":
        _reporter(
            "error: refusing to run from a real root login: run it with sudo from "
            "your own account so files and ~ resolve to you."
        )
        raise SystemExit(EXIT_PRIVILEGE)


def _qualname(fn: Callable[..., Any]) -> str:
    return f"{fn.__module__}.{fn.__name__}"


def privileged(reason: str, *, dry_run_param: str = "dry_run") -> Callable[[F], F]:
    """Mark a command that needs root; see the module docstring.

    ``dry_run_param`` names the keyword argument that exempts a dry run from the gate. The
    wrapped function keeps its signature and docstring and gets ``__privileged__ = reason``.
    """

    def deco(fn: F) -> F:
        PRIVILEGED[_qualname(fn)] = reason

        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            dry = bool(kwargs.get(dry_run_param))
            check_privilege(reason, dry)
            token = _ACTIVE.set(not dry)
            try:
                return fn(*args, **kwargs)
            finally:
                _ACTIVE.reset(token)

        wrapper.__privileged__ = reason  # type: ignore[attr-defined]
        return wrapper  # type: ignore[return-value]

    return deco


def privilege_reason(fn: Callable[..., Any]) -> str | None:
    """The ``reason`` of a ``@privileged`` function, or None."""
    reason = getattr(fn, "__privileged__", None)
    return reason if isinstance(reason, str) else None


def dry_run_only[F: Callable[..., Any]](fn: F) -> F:
    """Mark an unprivileged command that reaches root helpers only through a dry-run context."""
    DRY_RUN_ONLY.add(_qualname(fn))
    return fn


def requires_root[F: Callable[..., Any]](fn: F) -> F:
    """Guard a helper that runs root-only primitives (see the module docstring)."""
    ROOT_HELPERS.add(_qualname(fn))

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        ctx = args[0] if args else kwargs.get("ctx")
        if getattr(ctx, "dry_run", False):
            return fn(*args, **kwargs)
        if not is_root():
            raise PrivilegeError(f"{_qualname(fn)} needs root (euid {effective_uid()}); run the command with sudo")
        if not _ACTIVE.get():
            raise PrivilegeError(f"{_qualname(fn)} called outside a @privileged command")
        return fn(*args, **kwargs)

    return wrapper  # type: ignore[return-value]


# ---------------------------------------------------------------------------------------------
# static audit
# ---------------------------------------------------------------------------------------------
def _decorator_names(node: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    names = set()
    for d in node.decorator_list:
        target = d.func if isinstance(d, ast.Call) else d
        if isinstance(target, ast.Attribute):
            names.add(target.attr)
        elif isinstance(target, ast.Name):
            names.add(target.id)
    return names


def audit(root: Path, *, command_decorators: Iterable[str] = ("command",)) -> list[str]:
    """Commands under ``root`` that can reach a ``@requires_root`` helper unguarded.

    A command is a function decorated with one of ``command_decorators`` (``@app.command()``
    for Typer). It must be ``@privileged`` or ``@dry_run_only`` if any call chain from it
    reaches a ``@requires_root`` function. Calls are resolved by bare function name across all
    modules, which over-approximates: name collisions can only add findings. Returns one
    readable line per problem (empty list = clean).
    """
    command_names = set(command_decorators)
    calls: dict[str, set[str]] = {}
    root_helpers: set[str] = set()
    commands: dict[str, set[str]] = {}
    for path in sorted(root.rglob("*.py")):
        if any(part in {".venv", "tests", "__pycache__"} for part in path.parts):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            decos = _decorator_names(node)
            called = calls.setdefault(node.name, set())
            for sub in ast.walk(node):
                if isinstance(sub, ast.Call):
                    f = sub.func
                    if isinstance(f, ast.Name):
                        called.add(f.id)
                    elif isinstance(f, ast.Attribute):
                        called.add(f.attr)
            if "requires_root" in decos:
                root_helpers.add(node.name)
            if decos & command_names:
                commands[f"{path.relative_to(root)}:{node.name}"] = decos
    problems = []
    for cmd, decos in commands.items():
        if decos & {"privileged", "dry_run_only"}:
            continue
        seen: set[str] = set()
        stack = [cmd.rsplit(":", 1)[1]]
        while stack:
            name = stack.pop()
            if name in seen:
                continue
            seen.add(name)
            if name in root_helpers:
                problems.append(f"{cmd} reaches @requires_root helper {name}() but is not @privileged")
                break
            stack.extend(calls.get(name, ()))
    return problems
