"""uni_plat_kit_core.run: the dry-run step runner, the executor hook and subprocess helpers."""

from __future__ import annotations

import os
import plistlib
import pwd
import subprocess
import sys
from typing import Any

import pytest

from uni_plat_kit_core import privilege, run
from uni_plat_kit_core.run import Ctx, ExecRequest, PlainOutput, StepError


class Fake:
    def __init__(self, returncode: int = 0, stdout: Any = "", stderr: Any = "") -> None:
        self.requests: list[ExecRequest] = []
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr

    def __call__(self, request: ExecRequest) -> subprocess.CompletedProcess[Any]:
        self.requests.append(request)
        return subprocess.CompletedProcess(list(request.argv), self.returncode, self.stdout, self.stderr)


def test_dry_run_records_and_executes_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    fake = Fake()
    ran: list[str] = []
    ctx = Ctx(dry_run=True)
    with run.use_executor(fake):
        assert ctx.mut(["diskutil", "apfs", "addVolume", "disk3", "APFS", "my cache"], root=True) is None
        ctx.act("rename a -> b", lambda: ran.append("x"))
        ctx.note("verify: compare trees")
        ctx.say("hello")
    assert fake.requests == [] and ran == []
    assert ctx.recorded == [
        "(root) diskutil apfs addVolume disk3 APFS 'my cache'",
        "# rename a -> b",
        "# verify: compare trees",
    ]
    out = capsys.readouterr().out
    assert "[dry-run] $ (root) diskutil apfs addVolume disk3 APFS 'my cache'" in out
    assert "hello" in out


def test_quiet_records_without_output(capsys: pytest.CaptureFixture[str]) -> None:
    ctx = Ctx(dry_run=True, quiet=True)
    ctx.mut(["touch", "x"])
    ctx.say("nothing")
    assert ctx.recorded == ["touch x"] and capsys.readouterr().out == ""


def test_mut_runs_and_checks_exit_code() -> None:
    fake = Fake(returncode=1, stderr="nope")
    with run.use_executor(fake), pytest.raises(StepError, match=r"make thing failed \(exit 1\): nope"):
        Ctx(quiet=True).mut(["false"], what="make thing")
    req = fake.requests[0]
    assert req.mutating and not req.root and req.run_as is None
    with run.use_executor(Fake(returncode=3)):
        proc = Ctx(quiet=True).mut(["false"], check=False)
    assert proc is not None and proc.returncode == 3


def test_mut_root_needs_root() -> None:
    with privilege.simulate_identity(uid=501), pytest.raises(privilege.PrivilegeError):
        Ctx(quiet=True).mut(["true"], root=True)


def test_mut_under_sudo_runs_children_as_the_invoking_user(monkeypatch: pytest.MonkeyPatch) -> None:
    pw = pwd.getpwuid(os.getuid())
    monkeypatch.setenv("SUDO_USER", pw.pw_name)
    monkeypatch.setenv("SUDO_UID", str(pw.pw_uid))
    monkeypatch.setenv("SUDO_GID", str(pw.pw_gid))
    fake = Fake()
    with privilege.simulate_identity(uid=0), run.use_executor(fake):
        Ctx(quiet=True).mut(["ditto", "a", "b"])
        Ctx(quiet=True).mut(["diskutil", "mount", "disk9s1"], root=True)
    as_user, as_root = fake.requests
    assert as_user.run_as is not None and as_user.run_as.uid == pw.pw_uid
    assert as_user.run_as.env["HOME"] == pw.pw_dir
    assert as_root.root and as_root.run_as is None


def test_mut_inside_dropped_privileges_is_refused() -> None:
    with privilege.simulate_identity(uid=0, euid=501), pytest.raises(privilege.PrivilegeError):
        Ctx(quiet=True).mut(["ditto", "a", "b"])


def test_act_runs_when_not_dry_run() -> None:
    assert Ctx(quiet=True).act("compute", lambda: 42) == 42


@pytest.mark.parametrize("bad", ["rm -rf /", b"ls", [], ["ls", 1]])
def test_argv_must_be_a_list_of_str(bad: Any) -> None:
    with pytest.raises(TypeError):
        run.run_ro(bad)
    with pytest.raises(TypeError):
        Ctx(dry_run=True).mut(bad)


def test_run_ro_real_subprocess_never_raises_on_exit_code() -> None:
    proc = run.run_ro([sys.executable, "-c", "import sys; print('out'); sys.exit(4)"])
    assert proc.returncode == 4 and proc.stdout == "out\n"
    assert Ctx.ro([sys.executable, "-c", "print(1)"], binary=True).stdout == b"1\n"


def test_executor_hook_nests_and_restores() -> None:
    outer, inner = Fake(stdout="outer"), Fake(stdout="inner")
    with run.use_executor(outer):
        with run.use_executor(inner):
            assert run.run_ro(["x"]).stdout == "inner"
        assert run.run_ro(["x"]).stdout == "outer"
    assert run.run_ro([sys.executable, "-c", "print(2)"]).stdout == "2\n"


def test_plist_cmd() -> None:
    good = plistlib.dumps({"MountPoint": "/Volumes/x"})
    with run.use_executor(Fake(stdout=good)):
        assert run.plist_cmd(["diskutil", "info", "-plist", "disk9"]) == {"MountPoint": "/Volumes/x"}
    for fake in (
        Fake(returncode=1, stdout=good),
        Fake(stdout=b""),
        Fake(stdout=b"not a plist"),
        Fake(stdout=plistlib.dumps({"Error": True})),
        Fake(stdout=plistlib.dumps(["a list"])),
    ):
        with run.use_executor(fake):
            assert run.plist_cmd(["diskutil"]) is None
    assert run.plist_cmd(["/nonexistent/uni-plat-kit-test-binary"]) is None


def test_plain_output_format(capsys: pytest.CaptureFixture[str]) -> None:
    out = PlainOutput()
    out.step("ls", dry_run=False)
    out.command_output("a\nb")
    assert capsys.readouterr().out == "$ ls\n  a\n  b\n"


def test_which() -> None:
    assert run.which("sh") is not None
    assert run.which("uni-plat-kit-no-such-program") is None


def test_mut_clamps_child_groups_to_ngroups_max(monkeypatch: pytest.MonkeyPatch) -> None:
    pw = pwd.getpwuid(os.getuid())
    monkeypatch.setenv("SUDO_USER", pw.pw_name)
    monkeypatch.setenv("SUDO_UID", str(pw.pw_uid))
    monkeypatch.setenv("SUDO_GID", str(pw.pw_gid))
    monkeypatch.setattr(privilege.os, "getgrouplist", lambda name, gid: list(range(100, 117)))  # 17 groups
    monkeypatch.setattr(privilege.os, "sysconf", lambda name: 16)
    fake = Fake()
    with privilege.simulate_identity(uid=0), run.use_executor(fake):
        Ctx(quiet=True).mut(["ditto", "a", "b"])
    (req,) = fake.requests
    assert req.run_as is not None and len(req.run_as.groups) == 16
