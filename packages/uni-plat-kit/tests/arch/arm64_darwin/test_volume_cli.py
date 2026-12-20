"""arm64_darwin: the volume CLI. The uni-plat-kit-testing plugin marks this directory
platform("arm64_darwin") and does not import it on other platforms.

Nothing here changes the host: privileged commands run only with --dry-run, and the
command_recorder fixture fakes diskutil, df, du and lsof where a test needs exact facts."""

from __future__ import annotations

import json
import plistlib
import re
from pathlib import Path
from typing import Any

import pytest
import typer
from typer.testing import CliRunner

from uni_plat_kit_core.privilege import InvokingUser, privileged
from uni_plat_kit_testing import CommandRecorder, TreeFactory


def _app() -> typer.Typer:
    from uni_plat_kit.cli import app

    return app


@pytest.fixture
def state_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "state.json"
    monkeypatch.setenv("UNI_PLAT_KIT_VOLUME_STATE", str(path))
    return path


@pytest.fixture
def fake_disks(command_recorder: CommandRecorder) -> CommandRecorder:
    """A data volume disk3s5 in container disk3 with 500 GB free; SRC is 100 MB; no open files."""
    data = {
        "FilesystemType": "apfs",
        "APFSContainerReference": "disk3",
        "VolumeName": "Data",
        "DeviceIdentifier": "disk3s5",
        "FileVault": True,
        "Encryption": True,
    }
    command_recorder.respond(
        ["df", "-P"],
        stdout="Filesystem 512-blocks Used Available Capacity Mounted on\n/dev/disk3s5 1 1 1 1% /System/Volumes/Data\n",
    )
    command_recorder.respond(["diskutil", "info", "-plist", "/dev/disk3s5"], stdout=plistlib.dumps(data))
    command_recorder.respond(
        ["diskutil", "apfs", "list", "-plist"],
        stdout=plistlib.dumps(
            {"Containers": [{"ContainerReference": "disk3", "CapacityFree": 500 * 10**9, "Volumes": []}]}
        ),
    )
    command_recorder.respond(["du", "-skx"], stdout="102400\t/x\n")
    command_recorder.respond(["lsof"], stdout="")
    command_recorder.strict = True
    return command_recorder


def test_help_marks_privileged_commands() -> None:
    res = CliRunner().invoke(_app(), ["volume", "--help"])
    assert res.exit_code == 0
    assert res.output.count("[requires sudo]") == 2  # move, undo


def test_move_without_root_exits_2_with_rerun_line(fake_user: InvokingUser, tmp_path: Path) -> None:
    res = CliRunner().invoke(_app(), ["volume", "move", str(tmp_path), "--name", "x", "--quota", "1g"])
    assert res.exit_code == 2
    assert "requires sudo" in res.output and "re-run: sudo" in res.output


def test_undo_without_root_exits_2(fake_user: InvokingUser, tmp_path: Path) -> None:
    res = CliRunner().invoke(_app(), ["volume", "undo", str(tmp_path)])
    assert res.exit_code == 2 and "requires sudo" in res.output


def test_plan_json_with_faked_disks(
    fake_user: InvokingUser, fake_disks: CommandRecorder, temp_tree: TreeFactory, state_file: Path
) -> None:
    src = temp_tree({"d/f.txt": "hi"}, name="work")
    res = CliRunner().invoke(_app(), ["volume", "plan", str(src), "--name", "work-test", "--quota", "1g", "--json"])
    assert res.exit_code == 0, res.output
    out = json.loads(res.output)
    assert out["errors"] == [] and out["container"] == "disk3" and out["src_bytes"] == 102400 * 1024
    assert out["open_files"] == []
    assert "(root) diskutil apfs addVolume disk3 APFS work-test -quota 1g" in out["steps"]
    assert any(s.startswith("# rename ") for s in out["steps"])
    assert fake_disks.mutations == []  # a plan never executes a mutating command
    assert not state_file.exists()


def test_plan_refuses_quota_too_small(
    fake_user: InvokingUser, fake_disks: CommandRecorder, temp_tree: TreeFactory, state_file: Path
) -> None:
    src = temp_tree({"f": "x"})
    res = CliRunner().invoke(_app(), ["volume", "plan", str(src), "--name", "w", "--quota", "10m", "--json"])
    assert res.exit_code == 1
    assert any("more than the quota" in e for e in json.loads(res.output)["errors"])


@pytest.mark.parametrize("path", ["/", "/System/Library", "~", "~/Development"])
def test_plan_refuses_system_paths(
    fake_user: InvokingUser, fake_disks: CommandRecorder, path: str, state_file: Path
) -> None:
    res = CliRunner().invoke(_app(), ["volume", "plan", path, "--name", "w", "--quota", "1g", "--json"])
    assert res.exit_code == 1
    assert json.loads(res.output)["errors"][0].startswith("refusing")


def test_move_dry_run_with_faked_disks(
    fake_user: InvokingUser, fake_disks: CommandRecorder, temp_tree: TreeFactory, state_file: Path
) -> None:
    src = temp_tree({"d/f.txt": "hi"}, name="work")
    res = CliRunner().invoke(
        _app(), ["volume", "move", str(src), "--name", "work-test", "--quota", "1g", "--dry-run", "--yes"]
    )
    assert res.exit_code == 0, res.output
    assert "[dry-run] $ (root) diskutil apfs addVolume" in res.output
    assert "/etc/fstab" in res.output and "uni-plat-kit:work-test" in res.output
    assert fake_disks.mutations == []
    assert src.is_dir() and not (src.parent / "_work").exists() and not state_file.exists()


@pytest.mark.requires_tool("diskutil", "lsof", "du", "df")
def test_move_dry_run_against_the_real_host(fake_user: InvokingUser, temp_tree: TreeFactory, state_file: Path) -> None:
    """Read-only commands really run here; mutating ones are only printed."""
    src = temp_tree({"d/f.txt": "hi"}, name="work")
    res = CliRunner().invoke(
        _app(), ["volume", "move", str(src), "--name", "upk-test-dry", "--quota", "1g", "--dry-run", "--yes"]
    )
    assert res.exit_code == 0, res.output
    assert "(root) diskutil apfs addVolume" in res.output
    assert src.is_dir() and not (src.parent / "_work").exists() and not state_file.exists()


def test_verify_and_undo_without_state(fake_user: InvokingUser, tmp_path: Path, state_file: Path) -> None:
    for args in (["verify", str(tmp_path)], ["undo", str(tmp_path), "--dry-run"]):
        res = CliRunner().invoke(_app(), ["volume", *args])
        assert res.exit_code == 1
        assert "no managed volume" in res.output


def test_status_json_empty(state_file: Path, command_recorder: CommandRecorder) -> None:
    res = CliRunner().invoke(_app(), ["volume", "status", "--json"])
    assert res.exit_code == 0
    assert json.loads(res.output) == {"state_file": str(state_file), "volumes": []}


def test_probe_dry_run_creates_nothing(tmp_path: Path) -> None:
    res = CliRunner().invoke(_app(), ["volume", "probe", str(tmp_path), "--dry-run"])
    assert res.exit_code == 0 and "would create" in res.output
    assert list(tmp_path.iterdir()) == []


def test_state_path_default() -> None:
    from uni_plat_kit.arch.arm64_darwin.cmds import volume

    assert volume.state_path().parts[-3:] == (".config", "uni-plat-kit", "volume-state.json")


def test_fstab_text_functions() -> None:
    from uni_plat_kit.arch.arm64_darwin.mount import fstab

    base = "UUID=AAA none apfs rw,noauto\n"
    line = fstab.line_for("BBB", Path("/Volumes/data/work"), "work")
    assert line == "UUID=BBB /Volumes/data/work apfs rw 0 0 # uni-plat-kit:work"
    new = fstab.add(base, line)
    assert new == base + line + "\n"
    assert fstab.ours(new, "work") == [line]
    assert fstab.ours(new, "wor") == []
    assert fstab.conflicts(new, "BBB", Path("/Volumes/data/work"), "work") == []
    assert fstab.conflicts(base, "AAA", Path("/x"), "work") == ["UUID=AAA none apfs rw,noauto"]
    assert fstab.remove(new, "work") == base
    fstab.validate(new)


def test_step_volume_reuses_a_created_volume_and_keeps_phase_created(
    fake_sudo_user: InvokingUser, command_recorder: CommandRecorder, state_file: Path, tmp_path: Path
) -> None:
    """A move that stopped after the volume was created resumes on it: no second addVolume,
    and the phase stays ``created`` so move_flow still runs quiet_volume (no_log + indexing)."""
    from uni_plat_kit.arch.arm64_darwin.cmds.volume import Facts, load_state, save_entry, step_volume
    from uni_plat_kit.lib.common import Ctx

    ctx = Ctx(quiet=True)
    save_entry(ctx, "work-test", uuid="UUID-1", dev="disk3s9", phase="created")
    f = Facts(
        src=tmp_path / "work",
        backup=tmp_path / "_work",
        name="work-test",
        quota_bytes=10**9,
        quota_arg="1g",
        mode="mount",
        container="disk3",
        existing_volume={"DeviceIdentifier": "disk3s9", "APFSVolumeUUID": "UUID-1", "Name": "work-test"},
    )
    vol = step_volume(ctx, f)
    assert (vol.dev, vol.uuid) == ("disk3s9", "UUID-1")
    assert command_recorder.mutations == []
    assert load_state()["volumes"]["work-test"]["phase"] == "created"


# -- Time Machine exclusion --------------------------------------------------------------------
@privileged(reason="test: call a @requires_root helper as a privileged command would")
def _in_privileged(fn: Any, *args: Any) -> Any:
    return fn(*args)


def _volume_list(command_recorder: CommandRecorder, mount_point: Path) -> None:
    """One managed volume work-test (disk3s9, UUID-1) mounted at ``mount_point``."""
    vol = {"Name": "work-test", "DeviceIdentifier": "disk3s9", "APFSVolumeUUID": "UUID-1"}
    command_recorder.respond(
        ["diskutil", "apfs", "list", "-plist"],
        stdout=plistlib.dumps({"Containers": [{"ContainerReference": "disk3", "Volumes": [vol]}]}),
    )
    command_recorder.respond(
        ["diskutil", "info", "-plist", "disk3s9"], stdout=plistlib.dumps({"MountPoint": str(mount_point)})
    )


def test_plan_shows_tm_exclusion_after_the_final_mount(
    fake_user: InvokingUser, fake_disks: CommandRecorder, temp_tree: TreeFactory, state_file: Path
) -> None:
    src = temp_tree({"d/f.txt": "hi"}, name="work")
    res = CliRunner().invoke(_app(), ["volume", "plan", str(src), "--name", "work-test", "--quota", "1g", "--json"])
    assert res.exit_code == 0, res.output
    steps = json.loads(res.output)["steps"]
    tm = f"(root) tmutil addexclusion -v {src}"
    assert tm in steps
    fstab_check = max(i for i, s in enumerate(steps) if s.startswith("(root) diskutil mount"))
    assert steps.index(tm) > fstab_check  # after the last mount, so it lands on the final mount
    assert fake_disks.mutations == []


def test_plan_symlink_mode_excludes_the_volumes_mount(
    fake_user: InvokingUser, fake_disks: CommandRecorder, temp_tree: TreeFactory, state_file: Path
) -> None:
    src = temp_tree({"f": "x"}, name="work")
    args = ["volume", "plan", str(src), "--name", "work-test", "--quota", "1g", "--mode", "symlink", "--json"]
    res = CliRunner().invoke(_app(), args)
    assert "(root) tmutil addexclusion -v /Volumes/work-test" in json.loads(res.output)["steps"]


def test_move_dry_run_shows_tm_step_and_no_tm_exclude_skips_it(
    fake_user: InvokingUser, fake_disks: CommandRecorder, temp_tree: TreeFactory, state_file: Path
) -> None:
    src = temp_tree({"f": "x"}, name="work")
    base = ["volume", "move", str(src), "--name", "work-test", "--quota", "1g", "--dry-run", "--yes"]
    res = CliRunner().invoke(_app(), base)
    assert res.exit_code == 0, res.output
    assert f"[dry-run] $ (root) tmutil addexclusion -v {src}" in res.output
    res = CliRunner().invoke(_app(), [*base, "--no-tm-exclude"])
    assert res.exit_code == 0, res.output
    assert "tmutil" not in res.output
    assert fake_disks.mutations == []


def test_help_shows_tm_exclude_on_by_default() -> None:
    res = CliRunner().invoke(_app(), ["volume", "move", "--help"], env={"COLUMNS": "200"})
    assert res.exit_code == 0
    text = re.sub(r"\x1b\[[0-9;]*m", "", res.output)  # CI may force colour (FORCE_COLOR)
    assert "--tm-exclude" in text and "--no-tm-exclude" in text
    assert "default: tm-exclude" in text


@pytest.mark.parametrize(
    ("isexcluded", "expect_mutation"),
    [("[Included]    /x\n", True), ("[Excluded]    /x\n", False), ("", True)],
)
def test_tm_exclude_is_idempotent(
    fake_sudo_user: InvokingUser, command_recorder: CommandRecorder, isexcluded: str, expect_mutation: bool
) -> None:
    from uni_plat_kit.arch.arm64_darwin.mount import apfs
    from uni_plat_kit.lib.common import Ctx

    command_recorder.respond(["tmutil", "isexcluded"], stdout=isexcluded)
    assert _in_privileged(apfs.tm_exclude, Ctx(quiet=True), "/x") is True
    assert [list(r.argv) for r in command_recorder.mutations] == (
        [["tmutil", "addexclusion", "-v", "/x"]] if expect_mutation else []
    )


def test_tm_exclude_failure_only_warns(fake_sudo_user: InvokingUser, command_recorder: CommandRecorder) -> None:
    from uni_plat_kit.arch.arm64_darwin.mount import apfs
    from uni_plat_kit.lib.common import Ctx

    command_recorder.respond(["tmutil", "isexcluded"], stdout="[Included]    /x\n")
    command_recorder.respond(["tmutil", "addexclusion"], stderr="Operation not permitted", returncode=1)
    said: list[str] = []
    ctx = Ctx()
    ctx.say = said.append  # type: ignore[method-assign]
    assert _in_privileged(apfs.tm_exclude, ctx, "/x") is False  # no StepError: the move goes on
    assert any("warning" in s and "sudo tmutil addexclusion -v /x" in s for s in said)


@pytest.mark.parametrize(
    ("isexcluded", "expect_mutation"), [("[Excluded]    /x\n", True), ("[Included]    /x\n", False)]
)
def test_tm_unexclude_tolerates_a_missing_exclusion(
    fake_sudo_user: InvokingUser, command_recorder: CommandRecorder, isexcluded: str, expect_mutation: bool
) -> None:
    from uni_plat_kit.arch.arm64_darwin.mount import apfs
    from uni_plat_kit.lib.common import Ctx

    command_recorder.respond(["tmutil", "isexcluded"], stdout=isexcluded)
    assert _in_privileged(apfs.tm_unexclude, Ctx(quiet=True), "/x") is True
    assert [list(r.argv) for r in command_recorder.mutations] == (
        [["tmutil", "removeexclusion", "-v", "/x"]] if expect_mutation else []
    )


def test_undo_dry_run_removes_tm_exclusion_before_unmount(
    fake_user: InvokingUser, command_recorder: CommandRecorder, temp_tree: TreeFactory, state_file: Path
) -> None:
    from uni_plat_kit.arch.arm64_darwin.cmds.volume import save_entry
    from uni_plat_kit.lib.common import Ctx

    root = temp_tree({"work/f": "x", "_work/f": "x"})
    src, backup = root / "work", root / "_work"
    save_entry(Ctx(quiet=True), "work-test", uuid="UUID-1", src=str(src), backup=str(backup), mode="mount")
    _volume_list(command_recorder, src)
    res = CliRunner().invoke(_app(), ["volume", "undo", str(src), "--dry-run", "--delete-volume"])
    assert res.exit_code == 0, res.output
    out = res.output
    tm = out.index(f"(root) tmutil removeexclusion -v {src}")
    assert tm < out.index("(root) diskutil unmount disk3s9") < out.index("(root) diskutil apfs deleteVolume")
    assert out.count("tmutil removeexclusion") == 1
    assert command_recorder.mutations == []


@pytest.mark.parametrize(
    ("isexcluded", "mark", "warn"),
    [("[Excluded]    /v\n", "✓ Time Machine excluded", False), ("[Included]    /v\n", "⚠ Time Machine excluded", True)],
)
def test_verify_reports_tm_state(
    fake_user: InvokingUser,
    command_recorder: CommandRecorder,
    temp_tree: TreeFactory,
    state_file: Path,
    isexcluded: str,
    mark: str,
    warn: bool,
) -> None:
    from uni_plat_kit.arch.arm64_darwin.cmds.volume import save_entry
    from uni_plat_kit.lib.common import Ctx

    root = temp_tree({"vol/.fseventsd/no_log": "", "vol/f": "x"})
    mp, src = root / "vol", root / "work"
    src.symlink_to(mp)
    save_entry(Ctx(quiet=True), "work-test", uuid="UUID-1", src=str(src), backup=str(root / "_work"), mode="symlink")
    _volume_list(command_recorder, mp)
    command_recorder.respond(["mdutil", "-s"], stdout=f"{mp}:\n\tIndexing disabled.\n")
    command_recorder.respond(["tmutil", "isexcluded"], stdout=isexcluded)
    command_recorder.strict = True
    res = CliRunner().invoke(_app(), ["volume", "verify", str(src), "--no-content"], env={"COLUMNS": "300"})
    assert res.exit_code == 0, res.output  # included is a warning, not a failed verify
    assert mark in res.output
    assert (f"sudo tmutil addexclusion -v {mp}" in res.output) is warn
    res = CliRunner().invoke(_app(), ["volume", "verify", str(src), "--no-content", "--json"])
    tm = next(c for c in json.loads(res.output)["checks"] if c["check"] == "Time Machine excluded")
    assert tm["ok"] is not warn and tm.get("warn", False) is warn


def test_status_reports_tm_state(
    fake_user: InvokingUser, command_recorder: CommandRecorder, tmp_path: Path, state_file: Path
) -> None:
    from uni_plat_kit.arch.arm64_darwin.cmds.volume import save_entry
    from uni_plat_kit.lib.common import Ctx

    save_entry(Ctx(quiet=True), "work-test", uuid="UUID-1", src=str(tmp_path), mode="symlink")
    _volume_list(command_recorder, tmp_path)
    command_recorder.respond(["tmutil", "isexcluded"], stdout=f"[Included]    {tmp_path}\n")
    res = CliRunner().invoke(_app(), ["volume", "status", "--json"])
    assert json.loads(res.output)["volumes"][0]["tm_excluded"] is False
    res = CliRunner().invoke(_app(), ["volume", "status"], env={"COLUMNS": "300"})
    assert res.exit_code == 0, res.output
    assert "⚠ included" in res.output and f"sudo tmutil addexclusion -v {tmp_path}" in res.output
