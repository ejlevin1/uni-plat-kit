"""arm64_darwin: the volume CLI. The uni-plat-kit-testing plugin marks this directory
platform("arm64_darwin") and does not import it on other platforms.

Nothing here changes the host: privileged commands run only with --dry-run, and the
command_recorder fixture fakes diskutil, df, du and lsof where a test needs exact facts."""

from __future__ import annotations

import json
import plistlib
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from uni_plat_kit_core.privilege import InvokingUser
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
