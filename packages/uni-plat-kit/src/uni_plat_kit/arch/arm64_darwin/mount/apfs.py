"""APFS volume mechanics on macOS, shelling out to diskutil, mdutil, tmutil, lsof, du, df.

Queries (``find_volume``, ``mount_point`` ...) are read-only and always run. Mutations go
through ``Ctx.mut(root=True)`` and the functions are ``@requires_root``: they only run inside a
``@privileged`` (sudo) command, or print in dry-run. Python-level steps (mkdir, symlink) run as
the invoking user via ``Ctx.act``.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from uni_plat_kit.lib.common import Ctx
from uni_plat_kit_core.privilege import InvokingUser, requires_root
from uni_plat_kit_core.run import StepError, plist_cmd


@dataclass
class Vol:
    name: str
    dev: str = "<dev>"  # placeholders are used in dry-run before the volume exists
    uuid: str = "<uuid>"

    @property
    def default_mp(self) -> str:
        return f"/Volumes/{self.name}"

    @property
    def placeholder(self) -> bool:
        return self.dev == "<dev>"


# -- queries ----------------------------------------------------------------------------------
def containers() -> list[dict[str, Any]]:
    data = plist_cmd(["diskutil", "apfs", "list", "-plist"]) or {}
    return list(data.get("Containers", []))


def find_volume(name: str | None = None, uuid: str | None = None) -> dict[str, Any] | None:
    for c in containers():
        for v in c.get("Volumes", []):
            if (name and v.get("Name") == name) or (uuid and v.get("APFSVolumeUUID") == uuid):
                return {**v, "ContainerReference": c.get("ContainerReference")}
    return None


def container_free(ref: str) -> int | None:
    for c in containers():
        if c.get("ContainerReference") == ref:
            return c.get("CapacityFree")
    return None


def volume_info(dev: str) -> dict[str, Any]:
    return plist_cmd(["diskutil", "info", "-plist", dev]) or {}


def mount_point(dev: str) -> str:
    return volume_info(dev).get("MountPoint", "") or ""


def path_volume_info(path: Path) -> dict[str, Any]:
    """diskutil info for the volume holding ``path`` (diskutil itself only takes mount points)."""
    proc = Ctx.ro(["df", "-P", str(path)])
    lines = proc.stdout.strip().splitlines()
    if proc.returncode != 0 or len(lines) < 2:
        return {}
    return volume_info(lines[-1].split()[0])


def open_files(path: Path, timeout: float) -> list[tuple[int, str]] | None:
    """(pid, command name) of processes with files open under ``path``; None on timeout.

    Only ``lsof -F pc`` fields are read: never command lines or environments. Without root
    lsof sees only the caller's own processes (under sudo it sees all).
    """
    try:
        proc = Ctx.ro(["lsof", "-n", "-P", "-w", "-F", "pc", "+D", str(path)], timeout=timeout)
    except Exception:
        return None
    found: dict[int, str] = {}
    pid = None
    for line in proc.stdout.splitlines():
        if line.startswith("p"):
            pid = int(line[1:])
            found.setdefault(pid, "?")
        elif line.startswith("c") and pid is not None:
            found[pid] = line[1:]
    return sorted(found.items())


def du_bytes(path: Path, timeout: float = 600) -> int | None:
    try:
        proc = Ctx.ro(["du", "-skx", str(path)], timeout=timeout)
        return int(proc.stdout.split()[0]) * 1024
    except Exception:
        return None


def no_log_present(mp: str) -> bool | None:
    """True/False, or None when .fseventsd is unreadable (not root)."""
    try:
        return (Path(mp) / ".fseventsd" / "no_log").exists()
    except PermissionError:
        return None


def indexing_off(mp: str) -> bool | None:
    proc = Ctx.ro(["mdutil", "-s", mp])
    out = (proc.stdout + proc.stderr).lower()
    if "indexing disabled" in out:
        return True
    if "indexing enabled" in out:
        return False
    return None


def tm_excluded(path: str) -> bool | None:
    """``tmutil isexcluded``: True if Time Machine skips ``path``, False if it backs it up, None
    when tmutil is missing, fails or prints something else."""
    try:
        proc = Ctx.ro(["tmutil", "isexcluded", path], timeout=30)
    except Exception:
        return None
    if proc.returncode != 0:
        return None
    if "[Excluded]" in proc.stdout:
        return True
    if "[Included]" in proc.stdout:
        return False
    return None


def dissenter(output: str) -> str:
    """'pid N (name)' from a diskutil 'dissented by PID' message (basename only)."""
    m = re.search(r"dissented by PID (\d+)(?: \(([^)]*)\))?", output)
    if not m:
        return ""
    return f"pid {m.group(1)} ({os.path.basename(m.group(2) or '?')})"


# -- mutations --------------------------------------------------------------------------------
@requires_root
def create_volume(ctx: Ctx, container: str, name: str, quota_arg: str) -> Vol:
    ctx.mut(
        ["diskutil", "apfs", "addVolume", container, "APFS", name, "-quota", quota_arg],
        root=True,
        what="create APFS volume",
    )
    vol = Vol(name)
    if not ctx.dry_run:
        v = find_volume(name=name)
        if not v:
            raise StepError(f"volume {name} not found after addVolume")
        vol.dev, vol.uuid = v["DeviceIdentifier"], v["APFSVolumeUUID"]
    return vol


@requires_root
def ensure_mounted(ctx: Ctx, vol: Vol) -> str:
    if vol.placeholder:
        return vol.default_mp
    mp = mount_point(vol.dev)
    if not mp:
        ctx.mut(["diskutil", "mount", vol.dev], root=True, what="mount volume")
        mp = vol.default_mp if ctx.dry_run else mount_point(vol.dev)
    if not mp:
        raise StepError(f"could not mount {vol.dev}")
    return mp


@requires_root
def unmount(ctx: Ctx, vol: Vol) -> None:
    proc = ctx.mut(["diskutil", "unmount", vol.dev], root=True, check=False)
    if proc is not None and proc.returncode != 0:
        out = proc.stdout + proc.stderr
        raise StepError(
            f"unmount of {vol.dev} refused {dissenter(out)}: {out.strip()}", hint="stop that process and re-run"
        )


@requires_root
def mount(ctx: Ctx, vol: Vol) -> None:
    ctx.mut(["diskutil", "mount", vol.dev], root=True, what="mount volume")


@requires_root
def remount(ctx: Ctx, vol: Vol, at: Path | None = None) -> None:
    """Unmount, then mount (at ``at`` via -mountPoint, else wherever DiskArbitration/fstab puts
    it). A refused unmount names the dissenting process (pid + name only)."""
    proc = ctx.mut(["diskutil", "unmount", vol.dev], root=True, check=False)
    if proc is not None and proc.returncode != 0:
        out = proc.stdout + proc.stderr
        who = dissenter(out)
        if not who:
            mp = mount_point(vol.dev)
            procs = open_files(Path(mp), 60) if mp else None
            who = ", ".join(f"pid {p} ({n})" for p, n in procs or [])
        raise StepError(
            f"unmount of {vol.dev} refused{': ' + who if who else ''}: {out.strip()}",
            hint="stop that process and re-run the same command (it resumes)",
        )
    argv = ["diskutil", "mount", *(["-mountPoint", str(at)] if at else []), vol.dev]
    ctx.mut(argv, root=True, what="mount volume")


@requires_root
def quiet_volume(ctx: Ctx, vol: Vol, owner: InvokingUser) -> None:
    """no_log + Spotlight off + owner, then remount: no_log is only read at mount time
    (a volume keeps logging until it is remounted)."""
    mp = ensure_mounted(ctx, vol)
    info = {} if vol.placeholder else volume_info(vol.dev)
    if info.get("GlobalPermissionsEnabled") is False:  # "Owners: Disabled"
        ctx.mut(["diskutil", "enableOwnership", vol.dev], root=True, what="enable ownership")
    ctx.mut(["mkdir", "-p", f"{mp}/.fseventsd"], root=True)
    ctx.mut(["touch", f"{mp}/.fseventsd/no_log"], root=True)
    ctx.mut(["mdutil", "-i", "off", mp], root=True, what="disable Spotlight indexing")
    ctx.mut(["chown", f"{owner.uid}:{owner.gid}", mp], root=True)
    remount(ctx, vol)


def _tm_change(ctx: Ctx, verb: str, mp: str, done_msg: str) -> bool:
    """Run ``tmutil <verb> -v <mp>``; a failure (no tmutil, not permitted) only warns."""
    argv = ["tmutil", verb, "-v", mp]
    try:
        proc = ctx.mut(argv, root=True, check=False)
    except OSError as exc:
        ctx.say(f"[yellow]warning:[/yellow] {argv[0]} could not run ({exc}); fix by hand: sudo {' '.join(argv)}")
        return False
    if proc is not None and proc.returncode != 0:
        out = (proc.stdout + proc.stderr).strip()
        ctx.say(
            f"[yellow]warning:[/yellow] tmutil {verb} failed (exit {proc.returncode}){': ' + out if out else ''}; "
            f"the move itself is fine. Fix by hand: sudo {' '.join(argv)}"
        )
        return False
    if proc is not None:
        ctx.say(f"[green]✓[/green] {done_msg}")
    return True


@requires_root
def tm_exclude(ctx: Ctx, mp: str) -> bool:
    """Exclude the whole volume mounted at ``mp`` from Time Machine (``tmutil addexclusion
    -v``: sticky, it follows the volume across remounts and mount points). Skips a volume that
    is already excluded. Never raises on a tmutil failure: it warns and returns False."""
    if not ctx.dry_run and tm_excluded(mp):
        ctx.say(f"[green]✓[/green] Time Machine already excludes {mp}")
        return True
    return _tm_change(ctx, "addexclusion", mp, f"Time Machine excludes the volume at {mp}")


@requires_root
def tm_unexclude(ctx: Ctx, mp: str) -> bool:
    """Remove the volume exclusion added by :func:`tm_exclude`. Tolerates it already being gone;
    a tmutil failure only warns."""
    if not ctx.dry_run and tm_excluded(mp) is False:
        ctx.say(f"[green]✓[/green] no Time Machine exclusion on {mp}")
        return True
    return _tm_change(ctx, "removeexclusion", mp, f"Time Machine exclusion removed from {mp}")


@requires_root
def make_mountpoint(ctx: Ctx, at: Path, like: Path) -> None:
    """Empty dir at ``at`` with the mode (and owner) of ``like``."""

    def mk() -> None:
        os.mkdir(at)
        os.chmod(at, os.stat(like).st_mode & 0o7777)

    ctx.act(f"mkdir {at} (mode of {like.name})", mk)
    if not ctx.dry_run:
        st = os.stat(like)
        if st.st_uid != os.getuid():
            ctx.mut(["chown", f"{st.st_uid}:{st.st_gid}", str(at)], root=True)


@requires_root
def mount_at(ctx: Ctx, vol: Vol, at: Path) -> None:
    current = "" if vol.placeholder else mount_point(vol.dev)
    if current == str(at):
        return
    remount(ctx, vol, at)
    if not ctx.dry_run and mount_point(vol.dev) != str(at):
        raise StepError(f"volume {vol.dev} did not mount at {at}")


@requires_root
def check_fstab_honoured(ctx: Ctx, vol: Vol, at: Path) -> None:
    """Plain ``diskutil mount <dev>`` (no mount point) must land at ``at``."""
    remount(ctx, vol)
    if ctx.dry_run:
        return
    got = mount_point(vol.dev)
    if got != str(at):
        raise StepError(
            f"fstab not honoured: plain `diskutil mount {vol.dev}` mounted at {got or '-'}",
            hint=f"mount by hand: sudo diskutil unmount {vol.dev} && sudo diskutil mount "
            f"-mountPoint {at} {vol.dev}, or check /etc/fstab",
        )


@requires_root
def link_to(ctx: Ctx, vol: Vol, at: Path) -> None:
    """Symlink ``at`` -> /Volumes/<NAME> (replacing an empty dir at ``at``)."""
    if at.is_symlink() and os.readlink(at) == vol.default_mp:
        return
    mp = ensure_mounted(ctx, vol)
    if not ctx.dry_run and mp != vol.default_mp:
        raise StepError(f"volume is mounted at {mp}, expected {vol.default_mp}")
    if at.is_dir() and not at.is_symlink():
        ctx.act(f"rmdir empty {at}", lambda: os.rmdir(at))
    ctx.act(f"symlink {at} -> {vol.default_mp}", lambda: os.symlink(vol.default_mp, at))


@requires_root
def delete_volume(ctx: Ctx, vol: Vol) -> None:
    ctx.mut(["diskutil", "apfs", "deleteVolume", vol.dev], root=True, what="delete volume")
