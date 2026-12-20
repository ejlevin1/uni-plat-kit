"""/etc/fstab handling: pure text functions plus one privileged, backed-up install.

Lines written by this tool end with ``# uni-plat-kit:<NAME>``; lines without our marker are
never changed. Entries carry an explicit ``0 0`` so the trailing comment sits after the last
field getfsent(3) parses.
"""

from __future__ import annotations

import os
import tempfile
from datetime import datetime
from pathlib import Path

from uni_plat_kit.lib.common import Ctx
from uni_plat_kit_core.privilege import requires_root
from uni_plat_kit_core.run import StepError

FSTAB = Path("/etc/fstab")
MARKER = "uni-plat-kit:"


def read() -> str:
    try:
        return FSTAB.read_text()
    except FileNotFoundError:
        return ""


def line_for(uuid: str, mount_at: Path, name: str) -> str:
    return f"UUID={uuid} {mount_at} apfs rw 0 0 # {MARKER}{name}"


def _is_ours(raw: str, name: str) -> bool:
    return raw.rstrip().endswith(f"# {MARKER}{name}")


def entries(text: str) -> list[tuple[list[str], str]]:
    out = []
    for raw in text.splitlines():
        s = raw.strip()
        if s and not s.startswith("#"):
            out.append((s.split("#", 1)[0].split(), raw))
    return out


def ours(text: str, name: str) -> list[str]:
    return [raw for raw in text.splitlines() if _is_ours(raw, name)]


def conflicts(text: str, uuid: str | None, mount_at: Path, name: str) -> list[str]:
    """Lines NOT written by us that name this volume's UUID or this mount point."""
    bad = []
    for fields, raw in entries(text):
        if _is_ours(raw, name):
            continue
        spec = fields[0] if fields else ""
        mnt = fields[1] if len(fields) > 1 else ""
        if (uuid and spec.upper() == f"UUID={uuid}".upper()) or mnt == str(mount_at):
            bad.append(raw)
    return bad


def add(text: str, line: str) -> str:
    if text and not text.endswith("\n"):
        text += "\n"
    return text + line + "\n"


def remove(text: str, name: str) -> str:
    kept = [r for r in text.splitlines() if not _is_ours(r, name)]
    return "\n".join(kept) + ("\n" if kept else "")


def validate(new: str) -> None:
    for fields, raw in entries(new):
        if len(fields) < 4:
            raise StepError(f"fstab validation failed on line: {raw!r}")


@requires_root
def install(ctx: Ctx, new: str) -> None:
    """Back up /etc/fstab, then install ``new`` atomically as root:wheel 0644 and re-read it."""
    validate(new)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    bak = f"{FSTAB}.uni-plat-kit.{stamp}.bak"
    if FSTAB.exists():
        ctx.mut(["cp", "-p", str(FSTAB), bak], root=True)
    tmp = None
    if not ctx.dry_run:
        fd, tmp = tempfile.mkstemp(prefix="fstab.", text=True)
        with os.fdopen(fd, "w") as fh:
            fh.write(new)
    ctx.mut(["install", "-m", "0644", "-o", "root", "-g", "wheel", tmp or "<tmp>", str(FSTAB)], root=True)
    if tmp:
        os.unlink(tmp)
        if read() != new:
            raise StepError(
                "/etc/fstab content after install does not match what was written",
                hint=f"inspect /etc/fstab and the backup {bak}",
            )
