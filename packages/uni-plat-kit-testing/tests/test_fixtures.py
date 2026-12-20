"""The fixtures, used directly (the plugin is loaded in this test run too)."""

from __future__ import annotations

import os
import pwd
import stat
from pathlib import Path

import pytest

from uni_plat_kit_core import platforms, privilege
from uni_plat_kit_core.run import Ctx, run_ro
from uni_plat_kit_testing import CommandRecorder, FakePlatform, TreeFactory


def test_fake_platform(fake_platform: FakePlatform) -> None:
    info = fake_platform("x86_64_linux")
    assert info.key == platforms.current_key() == "x86_64_linux"
    assert platforms.is_linux()
    fake_platform(os="darwin", arch="aarch64")
    assert platforms.current_key() == "arm64_darwin"
    fake_platform.reset()
    assert not platforms.is_simulated() or platforms.current_key() != "arm64_darwin"


def test_fake_root_is_a_real_root_login(fake_root: None, monkeypatch: pytest.MonkeyPatch) -> None:
    assert privilege.is_root() and privilege.real_uid() == 0
    with pytest.raises(SystemExit):
        privilege.check_privilege("x", dry_run=False)  # no SUDO_USER: refused


def test_fake_sudo_user(fake_sudo_user: privilege.InvokingUser) -> None:
    pw = pwd.getpwuid(os.getuid())
    assert fake_sudo_user.name == pw.pw_name and privilege.is_root()
    privilege.check_privilege("x", dry_run=False)  # accepted
    calls: list[str] = []

    @privilege.privileged(reason="test")
    def cmd(*, dry_run: bool = False) -> None:
        helper(Ctx(dry_run=dry_run, quiet=True))

    @privilege.requires_root
    def helper(ctx: Ctx) -> None:
        calls.append("ran")

    cmd()
    assert calls == ["ran"]


def test_fake_user_is_not_root(fake_user: privilege.InvokingUser) -> None:
    assert not privilege.is_root()
    with pytest.raises(SystemExit):
        privilege.check_privilege("x", dry_run=False)


def test_command_recorder(command_recorder: CommandRecorder) -> None:
    command_recorder.respond(["diskutil", "info"], stdout="generic")
    command_recorder.respond(["diskutil", "info", "-plist"], stdout="specific", returncode=0)
    command_recorder.respond(["lsof"], returncode=1, stderr="busy")
    assert run_ro(["diskutil", "info", "-plist", "disk3"], binary=True).stdout == b"specific"
    assert run_ro(["diskutil", "info", "disk3"]).stdout == "generic"
    assert run_ro(["lsof", "+D", "/x"]).returncode == 1
    assert run_ro(["anything"]).returncode == 0
    Ctx(quiet=True).mut(["touch", "/nonexistent/never-created"])
    assert not Path("/nonexistent/never-created").exists()
    assert command_recorder.ran("diskutil", "info")
    assert not command_recorder.ran("diskutil", "apfs")
    assert [r.argv for r in command_recorder.mutations] == [("touch", "/nonexistent/never-created")]
    assert command_recorder.argvs[0] == ["diskutil", "info", "-plist", "disk3"]


def test_command_recorder_strict(command_recorder: CommandRecorder) -> None:
    command_recorder.strict = True
    with pytest.raises(AssertionError, match="unexpected command"):
        run_ro(["rm", "-rf", "x"])


def test_temp_tree_builds_and_cleans(temp_tree: TreeFactory) -> None:
    root = temp_tree({"a/b.txt": "hi", "bin.dat": b"\x00\x01", "empty/": None, "link": "-> a/b.txt"})
    assert (root / "a/b.txt").read_text() == "hi"
    assert (root / "bin.dat").read_bytes() == b"\x00\x01"
    assert (root / "empty").is_dir()
    assert (root / "link").is_symlink() and (root / "link").read_text() == "hi"
    ro = temp_tree({"locked/f": "x"}, name="ro")
    os.chmod(ro / "locked", stat.S_IRUSR | stat.S_IXUSR)  # read-only dir: cleanup must still work
    temp_tree.cleanup()
    assert not root.exists() and not ro.exists()


def test_isolated_home(isolated_home: Path) -> None:
    assert os.environ["HOME"] == str(isolated_home)
    assert Path("~").expanduser() == isolated_home
    assert list(isolated_home.iterdir()) == []
