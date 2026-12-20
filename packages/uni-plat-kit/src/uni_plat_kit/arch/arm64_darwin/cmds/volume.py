"""``volume``: "move" a folder onto its own APFS volume without changing its path.

Why: heavy build churn (per-attempt checkouts, test temp files, job dirs) loads fseventsd,
which journals every change on the Data volume. A dedicated APFS volume (same container, so no
partitioning; space is shared, bounded by a quota) with ``.fseventsd/no_log`` and Spotlight
indexing off takes that churn off fseventsd. Example: a build-cache volume (quota 120g, no_log,
``mdutil -i off``) cut fseventsd CPU for a 20k-file churn from 1.92 s to 0.46 s.

Flow of ``move`` (each step checks itself; failures say how to resume or undo):
1. preflight: SRC is a real dir (not a symlink/mount), nothing has files open under it, the
   name is free, the container has space, SRC fits the quota (warn > 80%).
2. ``diskutil apfs addVolume <container> APFS <NAME> -quota <SIZE>``; ``no_log``; ``mdutil -i
   off``; chown; 3. remount (no_log is only read at mount: a volume keeps logging until remounted).
4. copy with ``ditto`` (xattrs, ACLs, resource forks, flags; or Homebrew rsync 3 via
   ``--copier rsync``), then a sha256 tree compare that must show 0 differences.
5. rename SRC -> ``_<basename>`` (kept; this tool never deletes it).
6. connect: ``--mode mount`` (default) mounts the volume *at* SRC and adds an fstab line by
   volume UUID (``# uni-plat-kit:<NAME>``), then checks a plain ``diskutil mount <dev>``
   lands at SRC; ``--mode symlink`` links SRC -> /Volumes/<NAME>.
7. Time Machine exclusion of the whole volume (default; ``--no-tm-exclude`` skips it):
   ``tmutil addexclusion -v <mount>`` after the final mount. It is sticky: it lives with the
   volume across remounts. Skipped if already excluded; a tmutil failure only warns.
8. re-verify content through SRC and run the watch probe there. 9. state + summary.

``move`` and ``undo`` are ``@privileged``: run them with ``sudo`` (``--dry-run`` works without).
Root runs only the root-only primitives (diskutil, .fseventsd, mdutil, fstab, chown, tmutil);
the copy (``ditto``, unless ``--sudo-copy``), renames, mkdir/symlink, verification, the probe and
state writes run as the invoking user (``SUDO_USER``).

Resume checks reality (volume exists and is ours/empty, ``_<basename>`` exists, mounted at
SRC, fstab line present) and skips what is done. Managed volumes are tagged
in ``~/.config/uni-plat-kit/volume-state.json``.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, cast

import typer
from rich.table import Table

from uni_plat_kit.arch.arm64_darwin.mount import apfs, fstab
from uni_plat_kit.arch.arm64_darwin.mount.apfs import Vol
from uni_plat_kit.arch.arm64_darwin.watch import probe as watch_probe
from uni_plat_kit.lib import tree as _tree
from uni_plat_kit.lib.common import Ctx, StepError, console, fail, human_bytes, require_macos, user_path
from uni_plat_kit.lib.privilege import privileged
from uni_plat_kit_core.privilege import as_invoking_user, dry_run_only, invoking_user

app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    help="Move a folder onto its own APFS volume (no fseventsd log, no Spotlight).",
)


def state_path() -> Path:
    """~/.config/uni-plat-kit/volume-state.json of the *invoking* user (also under sudo)."""
    override = os.environ.get("UNI_PLAT_KIT_VOLUME_STATE")
    if override:
        return Path(override)
    return invoking_user().home / ".config" / "uni-plat-kit" / "volume-state.json"


QUOTA_WARN_RATIO = 0.8
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
SIZE_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*([kmgtp]?)b?$", re.IGNORECASE)
SIZE_MULT = {"": 1, "k": 10**3, "m": 10**6, "g": 10**9, "t": 10**12, "p": 10**15}


# ---------------------------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------------------------
def parse_size(text: str) -> tuple[int, str]:
    """'120g' -> (120_000_000_000, '120g'). diskutil sizes are decimal (powers of 10)."""
    m = SIZE_RE.match(text.strip())
    if not m:
        raise typer.BadParameter(f"bad size {text!r}; use e.g. 120g, 500m, 1t")
    num, unit = m.group(1), m.group(2).lower()
    return int(float(num) * SIZE_MULT[unit]), f"{num}{unit}"


def norm_src(src: Path) -> Path:
    """Absolute SRC with the parent resolved but the leaf kept (it may be a symlink/mount)."""
    src = user_path(src)
    return src.parent.resolve() / src.name


def backup_path(src: Path) -> Path:
    return src.parent / f"_{src.name}"


def check_safe_path(src: Path) -> None:
    home = invoking_user().home.resolve()
    exact = {
        Path("/"),
        Path("/Users"),
        home,
        home / "Library",
        Path("/Library"),
        Path("/Applications"),
        Path("/private"),
        Path("/private/var"),
        Path("/private/tmp"),
        Path("/private/etc"),
        Path("/tmp"),
        Path("/var"),
        Path("/etc"),
        Path("/opt"),
        Path("/usr"),
        Path("/usr/local"),
        Path("/Volumes"),
        Path("/System/Volumes/Data"),
        home / "Development",
    }
    prefixes = [
        Path("/System"),
        Path("/bin"),
        Path("/sbin"),
        Path("/usr"),
        Path("/dev"),
        Path("/cores"),
        Path("/Applications"),
        Path("/Library"),
    ]
    if src in exact:
        raise StepError(f"refusing system path {src}")
    for p in prefixes:
        if src.is_relative_to(p) and not src.is_relative_to(Path("/usr/local")):
            raise StepError(f"refusing path under {p}: {src}")
    if home.is_relative_to(src):
        raise StepError(f"refusing {src}: it contains your home folder")


def validate_name(name: str) -> None:
    if not NAME_RE.match(name):
        raise StepError(f"bad volume name {name!r}: use letters, digits, . _ - (max 63)")


# ---------------------------------------------------------------------------------------------
# state file
# ---------------------------------------------------------------------------------------------
def load_state() -> dict[str, Any]:
    try:
        state: dict[str, Any] = json.loads(state_path().read_text())
        return state
    except FileNotFoundError:
        return {"volumes": {}}


def _write_state(state: dict[str, Any]) -> None:
    with as_invoking_user():  # the state file belongs to the user, not root
        path = state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")
        tmp.replace(path)


def save_entry(ctx: Ctx, name: str, **fields: Any) -> None:
    if ctx.dry_run:
        return
    state = load_state()
    entry = state["volumes"].setdefault(name, {"name": name})
    entry.update(fields, updated_at=datetime.now(UTC).isoformat(timespec="seconds"))
    _write_state(state)


def drop_entry(name: str) -> None:
    state = load_state()
    if state["volumes"].pop(name, None) is not None:
        _write_state(state)


def entry_for_src(src: Path) -> dict[str, Any] | None:
    for e in load_state()["volumes"].values():
        if e.get("src") == str(src):
            return cast(dict[str, Any], e)
    return None


def vol_from_entry(e: dict[str, Any]) -> Vol | None:
    v = apfs.find_volume(uuid=e.get("uuid"))
    return Vol(e["name"], v["DeviceIdentifier"], v["APFSVolumeUUID"]) if v else None


# ---------------------------------------------------------------------------------------------
# preflight (shared by plan and move)
# ---------------------------------------------------------------------------------------------
@dataclass
class Facts:
    src: Path
    backup: Path
    name: str
    quota_bytes: int
    quota_arg: str
    mode: str
    resumed: bool = False  # _<basename> already exists: copy + rename are done
    container: str | None = None
    container_free: int | None = None
    src_bytes: int | None = None
    open_files: list[tuple[int, str]] | None = None
    src_volume: dict[str, Any] = field(default_factory=dict)
    existing_volume: dict[str, Any] | None = None
    fstab_ours: list[str] = field(default_factory=list)
    fstab_conflicts: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def new_volume_encryption(self) -> str:
        base = "no FileVault passphrase (mounts at boot without a login)"
        if self.src_volume.get("AESHardware"):
            base += "; on Apple silicon still hardware-encrypted at rest (SEP-bound key)"
        return base

    def as_dict(self) -> dict[str, Any]:
        sv, ev = self.src_volume, self.existing_volume or {}
        return {
            "src": str(self.src),
            "backup": str(self.backup),
            "name": self.name,
            "mode": self.mode,
            "quota": self.quota_arg,
            "quota_bytes": self.quota_bytes,
            "resumed": self.resumed,
            "container": self.container,
            "container_free_bytes": self.container_free,
            "src_bytes": self.src_bytes,
            "open_files": None if self.open_files is None else [{"pid": p, "name": n} for p, n in self.open_files],
            "src_volume": {
                k: sv.get(k)
                for k in ("VolumeName", "DeviceIdentifier", "FileVault", "Encryption", "EncryptionThisVolumeProper")
            },
            "new_volume_encryption": self.new_volume_encryption,
            "existing_volume": {k: ev.get(k) for k in ("Name", "DeviceIdentifier", "APFSVolumeUUID", "CapacityQuota")}
            if ev
            else None,
            "fstab_ours": self.fstab_ours,
            "fstab_conflicts": self.fstab_conflicts,
            "warnings": self.warnings,
            "errors": self.errors,
        }


def _check_src(f: Facts, state_entry: dict[str, Any] | None) -> None:
    src = f.src
    if f.backup.exists() or f.backup.is_symlink():
        f.resumed = True
        if not f.backup.is_dir() or f.backup.is_symlink():
            f.errors.append(f"{f.backup} exists but is not a real directory")
        if not state_entry or state_entry.get("src") != str(src):
            f.errors.append(
                f"{f.backup} exists but there is no state for volume {f.name!r} at "
                f"{src}; resolve by hand (rename it away or back)"
            )
        if (src.exists() or src.is_symlink()) and not (
            src.is_symlink() or os.path.ismount(src) or (src.is_dir() and not any(src.iterdir()))
        ):
            f.errors.append(f"both {src} and {f.backup} exist and {src} is not empty")
        return
    if src.is_symlink():
        f.errors.append(f"{src} is a symlink; already moved?")
    elif not src.exists():
        f.errors.append(f"{src} does not exist")
    elif not src.is_dir():
        f.errors.append(f"{src} is not a directory")
    elif os.path.ismount(src):
        f.errors.append(f"{src} is already a mount point")
    else:
        clash = sorted({p.name for p in src.iterdir()} & _tree.VOLUME_SYSTEM_NAMES)
        if clash:
            f.warnings.append(f"SRC has volume-system names {clash} at its root; not copied")


def preflight(
    src: Path,
    name: str,
    quota: str,
    mode: str,
    container: str | None,
    force_open: bool,
    lsof_timeout: float,
) -> Facts:
    quota_bytes, quota_arg = parse_size(quota)
    f = Facts(src=src, backup=backup_path(src), name=name, quota_bytes=quota_bytes, quota_arg=quota_arg, mode=mode)
    try:
        check_safe_path(src)
        validate_name(name)
    except StepError as exc:
        f.errors.append(str(exc))
        return f
    if mode == "mount" and re.search(r"\s", str(src)):
        f.errors.append("mount mode needs a SRC path without whitespace (fstab field)")
    state_entry = load_state()["volumes"].get(name)
    _check_src(f, state_entry)
    if f.errors:
        return f
    data = f.backup if f.resumed else src

    f.src_volume = apfs.path_volume_info(data)
    if f.src_volume.get("FilesystemType") != "apfs":
        f.errors.append(f"{data} is not on APFS ({f.src_volume.get('FilesystemType')})")
    f.container = container or f.src_volume.get("APFSContainerReference")
    if not f.container:
        f.errors.append("could not determine the APFS container; pass --container diskN")
    else:
        f.container_free = apfs.container_free(f.container)
        if f.container_free is None:
            f.errors.append(f"{f.container} is not an APFS container")

    f.existing_volume = apfs.find_volume(name=name)
    if f.existing_volume:
        ours = bool(state_entry) and state_entry.get("uuid") == f.existing_volume.get("APFSVolumeUUID")
        mp = apfs.mount_point(f.existing_volume["DeviceIdentifier"])
        empty = bool(mp) and not ({p.name for p in Path(mp).iterdir()} - _tree.VOLUME_SYSTEM_NAMES)
        if not ours and not empty:
            f.errors.append(f"APFS volume {name!r} already exists, is not managed by this tool and is not empty")
        elif not ours:
            f.warnings.append(f"volume {name!r} exists and is empty: it will be adopted")
    elif Path("/Volumes", name).exists():
        f.errors.append(f"/Volumes/{name} already exists")

    if not f.resumed:
        f.src_bytes = apfs.du_bytes(src)
        if f.src_bytes is None:
            f.warnings.append("could not measure SRC size (du failed or timed out)")
        else:
            if f.src_bytes > quota_bytes:
                f.errors.append(f"SRC is {human_bytes(f.src_bytes)}, more than the quota {human_bytes(quota_bytes)}")
            elif f.src_bytes > QUOTA_WARN_RATIO * quota_bytes:
                f.warnings.append(
                    f"SRC is {human_bytes(f.src_bytes)}, over 80% of the quota {human_bytes(quota_bytes)}"
                )
            need = int(f.src_bytes * 1.1) + 2 * 10**9
            if f.container_free is not None and f.container_free < need:
                f.errors.append(
                    f"container free {human_bytes(f.container_free)} < needed {human_bytes(need)} (SRC + 10% + 2 GB)"
                )

    f.open_files = apfs.open_files(data, lsof_timeout)
    sink = f.warnings if force_open else f.errors
    if f.open_files is None:
        sink.append(
            f"lsof +D did not finish in {lsof_timeout:.0f}s; open files unknown"
            + ("" if force_open else " (raise --lsof-timeout)")
        )
    elif f.open_files:
        procs = ", ".join(f"{p} ({n})" for p, n in f.open_files)
        sink.append(
            f"processes have files open under {data}: {procs}"
            + ("" if force_open else "; stop them or pass --force-open")
        )

    text = fstab.read()
    uuid = f.existing_volume.get("APFSVolumeUUID") if f.existing_volume else None
    f.fstab_ours = fstab.ours(text, name)
    f.fstab_conflicts = fstab.conflicts(text, uuid, src, name)
    if f.fstab_conflicts:
        f.errors.append(f"/etc/fstab has lines for this volume/path not written by this tool: {f.fstab_conflicts}")
    return f


# ---------------------------------------------------------------------------------------------
# move steps (orchestration; mechanics live in arch.arm64_darwin.mount)
# ---------------------------------------------------------------------------------------------
def homebrew_rsync() -> str | None:
    for cand in ("/opt/homebrew/bin/rsync", "/usr/local/bin/rsync"):
        if os.access(cand, os.X_OK) and re.search(r"rsync\s+version\s+3\.", Ctx.ro([cand, "--version"]).stdout):
            return cand
    return None


def verify_copy(ctx: Ctx, src: Path, dst: Path, label: str) -> _tree.Snapshot:
    ctx.say(f"verifying {label}: sha256 tree compare {src} vs {dst} …")
    a, b = _tree.snapshot(src), _tree.snapshot(dst)
    diffs = _tree.compare(a, b)
    ma, mb = os.stat(src).st_mode & 0o7777, os.stat(dst).st_mode & 0o7777
    if ma != mb:
        diffs.append(f"root mode differs ({oct(ma)} vs {oct(mb)})")
    if diffs:
        more = f"\n  … {len(diffs) - 20} more" if len(diffs) > 20 else ""
        raise StepError(f"{label}: {len(diffs)} differences:\n  " + "\n  ".join(diffs[:20]) + more)
    ctx.say(
        f"[green]✓[/green] {label}: 0 differences; {a.files} files, {a.dirs} dirs, "
        f"{a.symlinks} symlinks, {human_bytes(a.total_bytes)} "
        f"(hashing {a.seconds + b.seconds:.1f}s)"
    )
    return a


def step_volume(ctx: Ctx, f: Facts) -> Vol:
    if f.existing_volume:
        vol = Vol(f.name, f.existing_volume["DeviceIdentifier"], f.existing_volume["APFSVolumeUUID"])
        ctx.say(f"[green]✓[/green] volume {f.name} exists ({vol.dev}); reusing it")
    else:
        vol = apfs.create_volume(ctx, f.container or "<container>", f.name, f.quota_arg)
    save_entry(
        ctx,
        f.name,
        src=str(f.src),
        backup=str(f.backup),
        mode=f.mode,
        dev=vol.dev,
        uuid=vol.uuid,
        container=f.container,
        quota=f.quota_arg,
        phase=load_state()["volumes"].get(f.name, {}).get("phase", "created"),
        tool="uni-plat-kit volume",
    )
    return vol


def step_copy(ctx: Ctx, f: Facts, vol: Vol, copier: str, sudo_copy: bool) -> None:
    mp = apfs.ensure_mounted(ctx, vol)
    if not ctx.dry_run:
        extra = {p.name for p in Path(mp).iterdir()} - _tree.VOLUME_SYSTEM_NAMES
        phase = load_state()["volumes"].get(f.name, {}).get("phase")
        if extra and phase not in ("copying", "copied"):
            raise StepError(f"volume root {mp} is not empty: {sorted(extra)[:5]}")
    save_entry(ctx, f.name, phase="copying")
    t0 = time.monotonic()
    rsync = homebrew_rsync() if copier == "rsync" else None
    if copier == "rsync" and not rsync:
        raise StepError("--copier rsync needs Homebrew rsync 3 (Apple's openrsync is not used)")
    if rsync:
        flags = ["-aHAX", "--numeric-ids"]
        if "--fileflags" in Ctx.ro([rsync, "--help"]).stdout:
            flags.append("--fileflags")
        excl = [f"--exclude=/{n}" for n in sorted(_tree.VOLUME_SYSTEM_NAMES)]
        argv = [rsync, *flags, *excl, f"{f.src}/", f"{mp}/"]
    else:
        argv = ["ditto", str(f.src), mp]
    ctx.mut(argv, root=sudo_copy, what="copy")  # as the invoking user unless --sudo-copy
    if ctx.dry_run:
        ctx.note(f"verify: sha256 tree compare {f.src} vs {mp} (must be 0 differences)")
    else:
        ctx.say(f"copy took {time.monotonic() - t0:.1f}s")
        with as_invoking_user():
            os.chmod(mp, os.stat(f.src).st_mode & 0o7777)
            verify_copy(ctx, f.src, Path(mp), "copy")
    save_entry(ctx, f.name, phase="copied")


def step_rename(ctx: Ctx, f: Facts, force_open: bool, lsof_timeout: float) -> None:
    if not ctx.dry_run and not force_open:
        procs = apfs.open_files(f.src, lsof_timeout)
        if procs:
            raise StepError(
                f"files were opened under {f.src} during the copy: {procs}",
                hint="stop them and re-run move (it re-copies and re-verifies)",
            )
    ctx.act(f"rename {f.src} -> {f.backup}", lambda: os.rename(f.src, f.backup))
    save_entry(ctx, f.name, phase="renamed")


def step_connect(ctx: Ctx, f: Facts, vol: Vol) -> None:
    if f.mode == "symlink":
        apfs.link_to(ctx, vol, f.src)
        ctx.say(f"[yellow]note:[/yellow] symlink mode: tools that resolve real paths see {vol.default_mp}, not {f.src}")
    else:
        if not f.src.exists() or (ctx.dry_run and not f.resumed):
            apfs.make_mountpoint(ctx, f.src, f.backup)
        apfs.mount_at(ctx, vol, f.src)
        text = fstab.read()
        line = fstab.line_for(vol.uuid, f.src, f.name)
        current = fstab.ours(text, f.name)
        if current == [line]:
            ctx.say("[green]✓[/green] fstab line present")
        else:  # replace only our own stale line (e.g. an earlier volume UUID)
            ctx.note(f"/etc/fstab gets: {line}")
            fstab.install(ctx, fstab.add(fstab.remove(text, f.name) if current else text, line))
        apfs.check_fstab_honoured(ctx, vol, f.src)
    save_entry(ctx, f.name, phase="connected")


def step_final_verify(ctx: Ctx, f: Facts, probe_timeout: float) -> None:
    if ctx.dry_run:
        ctx.note(f"verify: sha256 tree compare {f.src} vs {f.backup}")
        ctx.note(f"probe: FSEvents + kqueue watch probe in {f.src}/.vm-probe-<rand>")
        return
    with as_invoking_user():
        verify_copy(ctx, f.backup, f.src, "content via SRC")
        results = watch_probe.run_probe(f.src, timeout=probe_timeout)
    print_probe(results)
    if not all(r.ok for r in results):
        raise StepError(
            "watch probe missed events on the new volume",
            hint=f"data is in place; investigate, or `volume undo {f.src}`",
        )


def move_flow(
    ctx: Ctx,
    f: Facts,
    *,
    tm_exclude: bool,
    copier: str,
    sudo_copy: bool,
    force_open: bool,
    lsof_timeout: float,
    probe_timeout: float,
) -> Vol:
    vol = step_volume(ctx, f)
    if ctx.dry_run or load_state()["volumes"].get(f.name, {}).get("phase") == "created":
        apfs.quiet_volume(ctx, vol, invoking_user())
        save_entry(ctx, f.name, phase="prepared")
    else:
        ctx.say("[green]✓[/green] no_log + indexing-off already applied and remounted")
    if f.resumed:
        ctx.say(f"[green]✓[/green] {f.backup} exists: copy + rename already done")
    else:
        step_copy(ctx, f, vol, copier, sudo_copy)
        step_rename(ctx, f, force_open, lsof_timeout)
    step_connect(ctx, f, vol)
    if tm_exclude:
        apfs.tm_exclude(ctx, final_mount_point(f, vol))
    step_final_verify(ctx, f, probe_timeout)
    save_entry(ctx, f.name, phase="done", moved_at=datetime.now(UTC).isoformat(timespec="seconds"))
    return vol


def final_mount_point(f: Facts, vol: Vol) -> str:
    """Where the volume ends up mounted: SRC in mount mode, /Volumes/<NAME> in symlink mode."""
    return vol.default_mp if f.mode == "symlink" else str(f.src)


def tm_fix_command(mp: str) -> str:
    return f"sudo tmutil addexclusion -v {mp}"


def tm_label(excluded: bool | None) -> str:
    return {True: "✓ excluded", False: "⚠ included", None: "? unknown"}[excluded]


# ---------------------------------------------------------------------------------------------
# output helpers
# ---------------------------------------------------------------------------------------------
def print_probe(results: list[watch_probe.WatcherResult]) -> None:
    t = Table(title="watch probe")
    for col in ("watcher", "op", "seen/expected", "latency"):
        t.add_column(col)
    for r in results:
        if r.error:
            t.add_row(r.name, "-", "[red]error[/red]", r.error)
        for o in r.ops:
            color = "green" if o.seen == o.expected else "red"
            lat = f"{o.latency_ms:.0f} ms" if o.latency_ms is not None else "missed"
            t.add_row(r.name, o.op, f"[{color}]{o.seen}/{o.expected}[/{color}]", lat)
        if r.note:
            t.add_row(r.name, "note", "", r.note)
    console.print(t)


def print_facts(f: Facts) -> None:
    sv = f.src_volume
    resumed = f"  (resuming: data is in {f.backup})" if f.resumed else ""
    open_txt = (
        "not checked"
        if not f.src_volume
        else "unknown (timeout)"
        if f.open_files is None
        else ", ".join(f"{p} ({n})" for p, n in f.open_files) or "none (own processes)"
    )
    rows = [
        ("SRC", f"{f.src}{resumed}"),
        ("volume name / mode", f"{f.name} / {f.mode}"),
        ("container", f"{f.container}  free {human_bytes(f.container_free)}"),
        ("SRC size / quota", f"{human_bytes(f.src_bytes)} / {f.quota_arg} ({human_bytes(f.quota_bytes)})"),
        ("open files under SRC", open_txt),
        (
            "SRC volume encryption",
            f"{sv.get('VolumeName')}: FileVault={sv.get('FileVault')} Encryption={sv.get('Encryption')}",
        ),
        ("new volume encryption", f.new_volume_encryption),
        ("existing volume", f.existing_volume["DeviceIdentifier"] if f.existing_volume else "none"),
        ("fstab", "; ".join(f.fstab_ours) or "no entry yet"),
    ]
    t = Table(show_header=False, title="plan")
    t.add_column(style="bold")
    t.add_column()
    for k, v in rows:
        t.add_row(k, v)
    console.print(t)
    for w in f.warnings:
        console.print(f"[yellow]warning:[/yellow] {w}")
    for e in f.errors:
        console.print(f"[red]refuse:[/red] {e}")


# ---------------------------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------------------------
SrcArg = Annotated[Path, typer.Argument(help="Folder to move, e.g. ~/work-dir.noindex")]
NameOpt = Annotated[str, typer.Option("--name", help="APFS volume name")]
QuotaOpt = Annotated[str, typer.Option("--quota", help="Volume quota, e.g. 120g (decimal)")]
ModeOpt = Annotated[str, typer.Option("--mode", help="mount (default) or symlink")]
ContainerOpt = Annotated[str | None, typer.Option("--container", help="APFS container (default: SRC's)")]
LsofTimeout = Annotated[float, typer.Option("--lsof-timeout", help="Seconds for lsof +D")]
TmExclude = Annotated[
    bool,
    typer.Option(
        "--tm-exclude/--no-tm-exclude",
        help="Exclude the whole volume from Time Machine (tmutil addexclusion -v, sticky: it lives with "
        "the volume). On by default: these volumes hold rebuildable cache/work data. A tmutil failure only warns.",
    ),
]
DryRun = Annotated[
    bool, typer.Option("--dry-run", help="Run read-only checks; print mutating commands instead of running them.")
]
JsonOut = Annotated[bool, typer.Option("--json", help="Machine-readable output.")]
Yes = Annotated[bool, typer.Option("--yes", "-y", help="Don't ask for confirmation")]


def _mode(mode: str) -> str:
    if mode not in ("mount", "symlink"):
        raise typer.BadParameter("--mode must be mount or symlink")
    return mode


@app.command()
@dry_run_only
def plan(
    src: SrcArg,
    name: NameOpt,
    quota: QuotaOpt,
    container: ContainerOpt = None,
    mode: ModeOpt = "mount",
    tm_exclude: TmExclude = True,
    lsof_timeout: LsofTimeout = 60,
    dry_run: DryRun = False,
    json_out: JsonOut = False,
) -> None:
    """Read-only: container, space, open files, encryption, fstab, and every step move would run.

    plan never changes anything; --dry-run is accepted for symmetry."""
    require_macos()
    f = preflight(norm_src(src), name, quota, _mode(mode), container, False, lsof_timeout)
    steps: list[str] = []
    if not any(e.startswith(("refusing", "bad volume name")) for e in f.errors):
        ctx = Ctx(dry_run=True, quiet=True)
        try:
            move_flow(
                ctx,
                f,
                tm_exclude=tm_exclude,
                copier="ditto",
                sudo_copy=False,
                force_open=False,
                lsof_timeout=lsof_timeout,
                probe_timeout=5,
            )
        except StepError as exc:
            ctx.note(f"(would stop here: {exc})")
        steps = ctx.recorded
    if json_out:
        console.print_json(json.dumps({**f.as_dict(), "steps": steps}))
    else:
        print_facts(f)
        console.print("[bold]steps move would run:[/bold]")
        for s in steps:
            console.print(f"  [cyan]$[/cyan] {s}", soft_wrap=True)
    if f.errors:
        raise typer.Exit(1)


@app.command()
@privileged(reason="creates an APFS volume, writes .fseventsd, runs mdutil, mounts and edits /etc/fstab")
def move(
    src: SrcArg,
    name: NameOpt,
    quota: QuotaOpt,
    mode: ModeOpt = "mount",
    container: ContainerOpt = None,
    yes: Yes = False,
    tm_exclude: TmExclude = True,
    force_open: Annotated[bool, typer.Option(help="Proceed with open files")] = False,
    copier: Annotated[str, typer.Option(help="ditto (default) or rsync (Homebrew 3.x)")] = "ditto",
    sudo_copy: Annotated[bool, typer.Option(help="Copy as root (files owned by others)")] = False,
    lsof_timeout: LsofTimeout = 60,
    probe_timeout: Annotated[float, typer.Option(help="Probe seconds per op")] = 5.0,
    dry_run: DryRun = False,
) -> None:
    """Create the volume, copy + verify, keep the original as _<basename>, connect SRC."""
    require_macos()
    if copier not in ("ditto", "rsync"):
        raise typer.BadParameter("--copier must be ditto or rsync")
    src = norm_src(src)
    f = preflight(src, name, quota, _mode(mode), container, force_open, lsof_timeout)
    print_facts(f)
    if f.errors:
        raise typer.Exit(1)
    ctx = Ctx(dry_run=dry_run)
    if not dry_run and not yes and not typer.confirm(f"Move {src} onto new APFS volume {name!r}?"):
        raise typer.Exit(1)
    try:
        vol = move_flow(
            ctx,
            f,
            tm_exclude=tm_exclude,
            copier=copier,
            sudo_copy=sudo_copy,
            force_open=force_open,
            lsof_timeout=lsof_timeout,
            probe_timeout=probe_timeout,
        )
    except StepError as exc:
        if not exc.hint:
            exc.hint = (
                f"fix the cause and re-run the same move command (it resumes), or `uni-plat-kit volume undo {src}`"
            )
        raise fail(exc) from None
    console.print(
        f"\n[green]done{' (dry-run)' if dry_run else ''}:[/green] {src} is now volume {name} "
        f"({vol.dev}, UUID {vol.uuid}); the original is kept at {f.backup} (remove it yourself)."
        f"\nundo: uni-plat-kit volume undo {src}"
    )


@app.command()
def verify(
    src: SrcArg,
    no_content: Annotated[bool, typer.Option("--no-content", help="Skip the tree compare")] = False,
    dry_run: DryRun = False,
    json_out: JsonOut = False,
) -> None:
    """Check mount/symlink, no_log, indexing, fstab, and compare content with _<basename>."""
    require_macos()
    src = norm_src(src)
    e = entry_for_src(src)
    if not e:
        raise fail(StepError(f"no managed volume for {src} in {state_path()}"))
    checks: list[dict[str, Any]] = []

    def add(check: str, ok: bool | None, detail: str = "", *, warn: bool = False) -> None:
        checks.append({"check": check, "ok": ok, "detail": detail, **({"warn": True} if warn else {})})

    vol = vol_from_entry(e)
    add("volume exists", vol is not None, vol.dev if vol else "")
    mp = apfs.mount_point(vol.dev) if vol else ""
    if e.get("mode") == "symlink":
        target = os.readlink(src) if src.is_symlink() else ""
        add("SRC symlink", bool(mp) and target == mp, f"{src} -> {target or '-'}; mounted {mp}")
    else:
        add("mounted at SRC", mp == str(src), mp or "not mounted")
        lines = fstab.ours(fstab.read(), e["name"])
        add("fstab entry", lines == [fstab.line_for(e.get("uuid", ""), src, e["name"])], "; ".join(lines) or "missing")
    if mp:
        nl = apfs.no_log_present(mp)
        add("no_log", nl, "unknown (needs sudo)" if nl is None else "")
        add("indexing off", apfs.indexing_off(mp))
        tm = apfs.tm_excluded(mp)
        if tm is False:  # a warning, not a failure: the volume works, it is just backed up
            add("Time Machine excluded", False, f"included in backups; fix: {tm_fix_command(mp)}", warn=True)
        else:
            add("Time Machine excluded", tm, "" if tm else "unknown (tmutil isexcluded failed)")
    backup = Path(e.get("backup", backup_path(src)))
    if not no_content:
        if not backup.is_dir():
            add("content vs backup", None, f"{backup} not found (removed?)")
        else:
            a, b = _tree.snapshot(backup), _tree.snapshot(src)
            diffs = _tree.compare(a, b)
            add(
                "content vs backup",
                not diffs,
                f"{len(diffs)} differences (expected once SRC is in use), e.g. {diffs[0]}"
                if diffs
                else f"identical: {a.files} files, {human_bytes(a.total_bytes)}",
            )
    failed = any(c["ok"] is False and not c.get("warn") for c in checks)
    if json_out:
        console.print_json(json.dumps({"src": str(src), "name": e["name"], "ok": not failed, "checks": checks}))
    else:
        mark = {True: "[green]✓[/green]", False: "[red]✗[/red]", None: "[yellow]?[/yellow]"}
        for c in checks:
            m = "[yellow]⚠[/yellow]" if c.get("warn") else mark[c["ok"]]
            console.print(f"{m} {c['check']}  [dim]{c['detail']}[/dim]", soft_wrap=True)
    if failed:
        raise typer.Exit(1)


@app.command()
def probe(
    path: Annotated[Path, typer.Argument(help="Directory to probe")],
    timeout: Annotated[float, typer.Option(help="Seconds to wait per op")] = 5.0,
    gopls: Annotated[bool, typer.Option("--gopls", help="Also print the gopls check")] = False,
    dry_run: DryRun = False,
    json_out: JsonOut = False,
) -> None:
    """Live change-notification probe (FSEvents + kqueue) in PATH/.vm-probe-<rand>."""
    require_macos()
    path = path.expanduser().resolve()
    if not path.is_dir():
        raise fail(StepError(f"{path} is not a directory"))
    if dry_run:
        console.print(
            f"[dim]\\[dry-run][/dim] would create, modify, rename and delete files in "
            f"{path}/.vm-probe-<rand> while watching with FSEvents and kqueue"
        )
        return
    results = watch_probe.run_probe(path, timeout=timeout)
    ok = all(r.ok for r in results)
    if json_out:
        console.print_json(json.dumps({"path": str(path), "ok": ok, "watchers": [r.as_dict() for r in results]}))
    else:
        print_probe(results)
    if gopls:
        for line in watch_probe.gopls_instructions(path):
            console.print(line, soft_wrap=True)
    if not ok:
        raise typer.Exit(1)


@app.command()
@privileged(reason="unmounts the volume, edits /etc/fstab and can delete the volume")
def undo(
    src: SrcArg,
    delete_volume: Annotated[bool, typer.Option(help="Also delete the APFS volume")] = False,
    force: Annotated[bool, typer.Option(help="Proceed although the volume has changes that _<basename> lacks")] = False,
    yes: Yes = False,
    dry_run: DryRun = False,
) -> None:
    """Remove the Time Machine exclusion, unmount, drop our fstab line, restore _<basename> -> SRC;
    keep the volume.

    The volume is deleted only with --delete-volume."""
    require_macos()
    src = norm_src(src)
    e = entry_for_src(src)
    if not e:
        raise fail(StepError(f"no managed volume for {src} in {state_path()}"))
    name = e["name"]
    backup = Path(e.get("backup", backup_path(src)))
    vol = vol_from_entry(e)
    ctx = Ctx(dry_run=dry_run)
    tm_done = False

    def drop_tm_exclusion() -> None:
        nonlocal tm_done
        current = apfs.mount_point(vol.dev) if vol else ""
        if vol and current and not tm_done:
            apfs.tm_unexclude(ctx, current)  # before unmount/delete; a failure only warns
            tm_done = True

    try:
        if not backup.is_dir():
            if src.is_dir() and not src.is_symlink() and not os.path.ismount(src):
                ctx.say(f"{src} is a plain directory and {backup} is gone: nothing to restore")
            else:
                raise StepError(
                    f"{backup} not found; cannot restore", hint="the data is on the volume; copy it back by hand"
                )
        else:
            mp = apfs.mount_point(vol.dev) if vol else ""
            if mp:
                with as_invoking_user():
                    diffs = _tree.compare(_tree.snapshot(backup), _tree.snapshot(Path(mp)))
                if diffs and not force:
                    raise StepError(
                        f"the volume has {len(diffs)} differences from {backup} (e.g. "
                        f"{diffs[0]}); undo restores the ORIGINAL and leaves changes on the volume",
                        hint="pass --force to accept that, or copy what you need first",
                    )
            if not dry_run and not yes and not typer.confirm(f"Restore {backup} -> {src} and detach volume {name}?"):
                raise typer.Exit(1)
            drop_tm_exclusion()
            if vol and mp == str(src):
                apfs.unmount(ctx, vol)
            text = fstab.read()
            if fstab.ours(text, name):
                fstab.install(ctx, fstab.remove(text, name))
            if src.is_symlink():
                ctx.act(f"remove symlink {src}", lambda: os.unlink(src))
            elif src.is_dir():
                ctx.act(f"rmdir empty mount point {src}", lambda: os.rmdir(src))
            ctx.act(f"rename {backup} -> {src}", lambda: os.rename(backup, src))
            if vol and not dry_run and not apfs.mount_point(vol.dev):
                apfs.mount(ctx, vol)
        if vol and delete_volume:
            if (
                not dry_run
                and not yes
                and not typer.confirm(f"DELETE APFS volume {name} ({vol.dev}) and all data on it?")
            ):
                raise typer.Exit(1)
            drop_tm_exclusion()
            apfs.delete_volume(ctx, vol)
            if not dry_run:
                drop_entry(name)
        else:
            save_entry(ctx, name, phase="undone")
    except StepError as exc:
        raise fail(exc) from None
    if vol and not delete_volume:
        console.print(
            f"left: APFS volume {name} ({vol.dev}, mounted at "
            f"{apfs.mount_point(vol.dev) or '-'}). Delete it with: "
            f"uni-plat-kit volume undo {src} --delete-volume"
        )


@app.command()
def status(dry_run: DryRun = False, json_out: JsonOut = False) -> None:
    """List volumes this tool manages: mount point, quota use, no_log, indexing, Time Machine, fstab."""
    require_macos()
    rows = []
    text = fstab.read()
    for e in load_state()["volumes"].values():
        v = apfs.find_volume(uuid=e.get("uuid")) or {}
        mp = apfs.mount_point(v["DeviceIdentifier"]) if v else ""
        rows.append(
            {
                "name": e["name"],
                "src": e.get("src"),
                "mode": e.get("mode"),
                "phase": e.get("phase"),
                "device": v.get("DeviceIdentifier"),
                "mount_point": mp or None,
                "used_bytes": v.get("CapacityInUse"),
                "quota_bytes": v.get("CapacityQuota"),
                "no_log": apfs.no_log_present(mp) if mp else None,
                "indexing_off": apfs.indexing_off(mp) if mp else None,
                "tm_excluded": apfs.tm_excluded(mp) if mp else None,
                "fstab": bool(fstab.ours(text, e["name"])),
            }
        )
    if json_out:
        console.print_json(json.dumps({"state_file": str(state_path()), "volumes": rows}))
        return
    if not rows:
        console.print(f"no managed volumes ({state_path()})")
        return
    t = Table(title=f"managed volumes ({state_path()})")
    for col in ("name", "src", "mode", "phase", "mount", "used/quota", "no_log", "idx off", "Time Machine", "fstab"):
        t.add_column(col)
    for r in rows:
        t.add_row(
            r["name"],
            r["src"] or "",
            r["mode"] or "",
            r["phase"] or "",
            r["mount_point"] or "-",
            f"{human_bytes(r['used_bytes'])}/{human_bytes(r['quota_bytes'])}",
            str(r["no_log"]),
            str(r["indexing_off"]),
            tm_label(r["tm_excluded"]),
            str(r["fstab"]),
        )
    console.print(t)
    for r in rows:
        if r["tm_excluded"] is False:
            console.print(
                f"[yellow]⚠[/yellow] {r['name']} is included in Time Machine backups; fix: "
                f"{tm_fix_command(r['mount_point'])}",
                soft_wrap=True,
            )
