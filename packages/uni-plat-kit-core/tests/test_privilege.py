"""uni_plat_kit_core.privilege: the gate, the runtime guard, identity and the static audit.

Root is simulated through simulate_identity(); no test needs or uses real root.
"""

from __future__ import annotations

import os
import pwd
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from uni_plat_kit_core import privilege
from uni_plat_kit_core.privilege import PrivilegeError, check_privilege
from uni_plat_kit_core.run import Ctx


@pytest.fixture
def messages() -> Iterator[list[str]]:
    got: list[str] = []
    privilege.set_reporter(got.append)
    try:
        yield got
    finally:
        privilege.set_reporter(None)


@pytest.fixture
def no_sudo_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("SUDO_USER", "SUDO_UID", "SUDO_GID"):
        monkeypatch.delenv(var, raising=False)


def _as_sudo(monkeypatch: pytest.MonkeyPatch) -> pwd.struct_passwd:
    pw = pwd.getpwuid(os.getuid())
    monkeypatch.setenv("SUDO_USER", pw.pw_name)
    monkeypatch.setenv("SUDO_UID", str(pw.pw_uid))
    monkeypatch.setenv("SUDO_GID", str(pw.pw_gid))
    return pw


def test_not_root_exits_2_with_rerun_line(monkeypatch: pytest.MonkeyPatch, messages: list[str]) -> None:
    monkeypatch.setenv(privilege.WRAPPER_ENV, "/x/uni-plat-kit")
    monkeypatch.setattr(sys, "argv", ["prog", "volume", "move", "/tmp/a b", "--name", "a"])
    with privilege.simulate_identity(uid=501), pytest.raises(SystemExit) as exc:
        check_privilege("does root things", dry_run=False)
    assert exc.value.code == privilege.EXIT_PRIVILEGE
    assert messages[0].startswith("error: this command requires sudo (does root things).")
    assert "re-run: sudo /x/uni-plat-kit volume move '/tmp/a b' --name a" in messages[0]


def test_default_reporter_writes_stderr(capsys: pytest.CaptureFixture[str]) -> None:
    with privilege.simulate_identity(uid=501), pytest.raises(SystemExit):
        check_privilege("x", dry_run=False)
    assert "requires sudo" in capsys.readouterr().err


def test_dry_run_is_exempt() -> None:
    with privilege.simulate_identity(uid=501):
        check_privilege("x", dry_run=True)


def test_real_root_login_is_refused(no_sudo_env: None, messages: list[str]) -> None:
    with privilege.simulate_identity(uid=0), pytest.raises(SystemExit) as exc:
        check_privilege("x", dry_run=False)
    assert exc.value.code == 2
    assert "real root login" in messages[0]


def test_ok_under_sudo(monkeypatch: pytest.MonkeyPatch) -> None:
    _as_sudo(monkeypatch)
    with privilege.simulate_identity(uid=0):
        check_privilege("x", dry_run=False)


def test_invoking_user_resolves_sudo_caller(monkeypatch: pytest.MonkeyPatch) -> None:
    pw = _as_sudo(monkeypatch)
    monkeypatch.setenv("HOME", "/var/root")  # never trusted for the home dir
    with privilege.simulate_identity(uid=0):
        user = privilege.invoking_user()
        assert (user.name, user.uid, user.home) == (pw.pw_name, pw.pw_uid, Path(pw.pw_dir))
        with privilege.as_invoking_user() as dropped:  # simulated: no seteuid, still yields the user
            assert dropped == user
        assert privilege.is_root()


def test_invoking_user_without_sudo_is_current_user(no_sudo_env: None) -> None:
    assert privilege.invoking_user().uid == os.getuid()
    assert privilege.invoking_user().group_name


def test_privileged_decorator_gates_and_marks_active(monkeypatch: pytest.MonkeyPatch, messages: list[str]) -> None:
    calls: list[str] = []

    @privilege.requires_root
    def root_helper(ctx: Ctx) -> None:
        calls.append("helper")

    @privilege.privileged(reason="needs root for tests")
    def cmd(*, dry_run: bool = False) -> None:
        root_helper(Ctx(dry_run=dry_run, quiet=True))

    assert privilege.privilege_reason(cmd) == "needs root for tests"
    assert f"{__name__}.cmd" in privilege.PRIVILEGED
    with privilege.simulate_identity(uid=501):
        cmd(dry_run=True)  # dry run: gate skipped, helper allowed
        with pytest.raises(SystemExit):
            cmd()
    _as_sudo(monkeypatch)
    with privilege.simulate_identity(uid=0):
        cmd()
    assert calls == ["helper", "helper"]


def test_requires_root_runtime_guard() -> None:
    calls: list[bool] = []

    @privilege.requires_root
    def root_thing(ctx: Ctx) -> None:
        calls.append(ctx.dry_run)

    root_thing(Ctx(dry_run=True, quiet=True))
    with privilege.simulate_identity(uid=501), pytest.raises(PrivilegeError, match="needs root"):
        root_thing(Ctx(dry_run=False))
    with privilege.simulate_identity(uid=0), pytest.raises(PrivilegeError, match="outside a @privileged"):
        root_thing(Ctx(dry_run=False))
    assert calls == [True]


def test_dry_run_only_is_recorded() -> None:
    @privilege.dry_run_only
    def plan() -> None:
        pass

    assert f"{__name__}.plan" in privilege.DRY_RUN_ONLY


def test_simulate_identity_restores() -> None:
    real = (os.getuid(), os.geteuid())
    with privilege.simulate_identity(uid=0, euid=501):
        assert (privilege.real_uid(), privilege.effective_uid()) == (0, 501)
        assert privilege.is_simulated()
    assert (privilege.real_uid(), privilege.effective_uid()) == real
    assert not privilege.is_simulated()


AUDIT_SRC = (
    "from uni_plat_kit_core.privilege import requires_root\n"
    "@requires_root\ndef make_volume(ctx): pass\n"
    "def helper(ctx): make_volume(ctx)\n"
    "@app.command()\ndef bad(): helper(None)\n"
    "@app.command()\n@privileged(reason='x')\ndef good(): helper(None)\n"
    "@app.command()\n@dry_run_only\ndef plan(): helper(None)\n"
    "@app.command()\ndef harmless(): print('hi')\n"
)


def test_audit_flags_only_the_unprivileged_command(tmp_path: Path) -> None:
    (tmp_path / "m.py").write_text(AUDIT_SRC)
    problems = privilege.audit(tmp_path)
    assert problems == ["m.py:bad reaches @requires_root helper make_volume() but is not @privileged"]


def test_audit_command_decorators_are_configurable(tmp_path: Path) -> None:
    (tmp_path / "m.py").write_text(AUDIT_SRC.replace("@app.command()", "@cli.subcommand"))
    assert privilege.audit(tmp_path) == []
    assert len(privilege.audit(tmp_path, command_decorators=["subcommand"])) == 1


def test_core_audits_clean() -> None:
    assert privilege.audit(Path(privilege.__file__).parent) == []


# ---------------------------------------------------------------------------------------------
# as_invoking_user with "real" switching: the id syscalls are faked, nothing really changes
# ---------------------------------------------------------------------------------------------
class FakeIds:
    """Stands in for the process ids and the id syscalls ``as_invoking_user`` uses.

    It models a sudo run on macOS where the user is in more groups than ``setgroups`` takes:
    ``getgroups()`` returns 17 groups while ``SC_NGROUPS_MAX`` is 16, and ``setgroups`` raises
    like the real one for a longer list. ``fail`` makes one syscall raise ``OSError``.
    """

    NGROUPS = 16

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, fail: str = "") -> None:
        self.euid = 0
        self.egid = 0
        self.groups: list[int] = list(range(100, 117))  # 17: the dynamic macOS list
        self.calls: list[tuple[str, object]] = []
        self.fail = fail
        for name in ("getuid", "geteuid", "getegid", "getgroups", "seteuid", "setegid", "setgroups", "initgroups"):
            monkeypatch.setattr(privilege.os, name, getattr(self, name))
        monkeypatch.setattr(privilege.os, "sysconf", self.sysconf)

    def _call(self, name: str, arg: object) -> None:
        self.calls.append((name, arg))
        if self.fail == name:
            raise OSError(1, f"{name} failed (test)")

    def sysconf(self, name: str) -> int:
        assert name == "SC_NGROUPS_MAX"
        return self.NGROUPS

    def getuid(self) -> int:
        return 0

    def geteuid(self) -> int:
        return self.euid

    def getegid(self) -> int:
        return self.egid

    def getgroups(self) -> list[int]:
        return list(self.groups)

    def setgroups(self, groups: list[int]) -> None:
        self._call("setgroups", list(groups))
        if len(groups) > self.NGROUPS:
            raise ValueError("too many groups")
        self.groups = list(groups)

    def initgroups(self, name: str, gid: int) -> None:
        self._call("initgroups", (name, gid))

    def setegid(self, gid: int) -> None:
        self._call("setegid", gid)
        if self.euid != 0 and gid != self.egid:
            raise PermissionError(1, "setegid needs root")
        self.egid = gid

    def seteuid(self, uid: int) -> None:
        self._call("seteuid", uid)
        self.euid = uid


def _skip_if_root() -> None:
    if os.getuid() == 0:
        pytest.skip("needs a non-root account to stand for the sudo caller")


@pytest.mark.parametrize("platform_key", ["arm64_darwin", "x86_64_linux"])
def test_as_invoking_user_never_hands_setgroups_an_oversized_list(
    monkeypatch: pytest.MonkeyPatch, fake_platform: Any, platform_key: str
) -> None:
    _skip_if_root()
    fake_platform(platform_key)
    pw = _as_sudo(monkeypatch)
    ids = FakeIds(monkeypatch)
    with privilege.as_invoking_user() as user:
        assert (ids.euid, ids.egid) == (pw.pw_uid, pw.pw_gid)
        assert user.uid == pw.pw_uid
    assert (ids.euid, ids.egid) == (0, 0)
    assert all(len(arg) <= FakeIds.NGROUPS for name, arg in ids.calls if name == "setgroups" and isinstance(arg, list))
    assert ids.calls == [
        ("initgroups", (pw.pw_name, pw.pw_gid)),
        ("setegid", pw.pw_gid),
        ("seteuid", pw.pw_uid),
        ("seteuid", 0),
        ("setegid", 0),
        ("initgroups", (pwd.getpwuid(0).pw_name, 0)),
    ]


def test_as_invoking_user_restores_ids_when_the_body_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    _skip_if_root()
    _as_sudo(monkeypatch)
    ids = FakeIds(monkeypatch)
    with pytest.raises(RuntimeError, match="body"), privilege.as_invoking_user():
        raise RuntimeError("body")
    assert (ids.euid, ids.egid) == (0, 0)


def test_failed_group_restore_raises_only_after_euid_and_egid_are_root(monkeypatch: pytest.MonkeyPatch) -> None:
    _skip_if_root()
    pw = _as_sudo(monkeypatch)
    ids = FakeIds(monkeypatch)
    real_initgroups = ids.initgroups

    def initgroups(name: str, gid: int) -> None:
        real_initgroups(name, gid)
        if gid == 0:  # the restore, not the drop
            raise OSError(1, "initgroups failed (test)")

    monkeypatch.setattr(privilege.os, "initgroups", initgroups)
    with pytest.raises(OSError, match="initgroups failed"), privilege.as_invoking_user():
        assert ids.euid == pw.pw_uid
    assert (ids.euid, ids.egid) == (0, 0)
    assert [name for name, _ in ids.calls][-3:] == ["seteuid", "setegid", "initgroups"]


def test_failed_euid_restore_still_attempts_every_step(monkeypatch: pytest.MonkeyPatch) -> None:
    _skip_if_root()
    _as_sudo(monkeypatch)
    ids = FakeIds(monkeypatch)
    with pytest.raises(OSError, match="seteuid failed"), privilege.as_invoking_user():
        ids.fail = "seteuid"
        mark = len(ids.calls)
    # the first error (seteuid) surfaces, but only after egid and groups were attempted too
    assert [name for name, _ in ids.calls[mark:]] == ["seteuid", "setegid", "initgroups"]


@pytest.mark.parametrize("step", ["initgroups", "setegid", "seteuid"])
def test_failed_drop_puts_root_back_before_raising(monkeypatch: pytest.MonkeyPatch, step: str) -> None:
    _skip_if_root()
    _as_sudo(monkeypatch)
    ids = FakeIds(monkeypatch, fail=step)
    entered = False
    with pytest.raises(OSError, match=f"{step} failed"), privilege.as_invoking_user():
        entered = True
    assert not entered
    ids.fail = ""
    assert (ids.euid, ids.egid) == (0, 0)
    assert ids.calls[-3:] == [("seteuid", 0), ("setegid", 0), ("initgroups", (pwd.getpwuid(0).pw_name, 0))]


def test_ngroups_max_reads_sysconf_with_a_safe_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(privilege.os, "sysconf", lambda name: 16)
    assert privilege.ngroups_max() == 16

    def broken(name: str) -> int:
        raise ValueError(name)

    monkeypatch.setattr(privilege.os, "sysconf", broken)
    assert privilege.ngroups_max() == 16
