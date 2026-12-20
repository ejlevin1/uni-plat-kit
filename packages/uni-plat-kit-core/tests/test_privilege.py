"""uni_plat_kit_core.privilege: the gate, the runtime guard, identity and the static audit.

Root is simulated through simulate_identity(); no test needs or uses real root.
"""

from __future__ import annotations

import os
import pwd
import sys
from collections.abc import Iterator
from pathlib import Path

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
