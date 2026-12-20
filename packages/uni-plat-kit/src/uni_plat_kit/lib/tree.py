"""Directory tree snapshot + comparison used to prove a copy is exact.

Compares relative paths, entry type, size, permission bits, owner, symlink target and a sha256
of every regular file (hashed in a thread pool; hashlib releases the GIL). Volume-root system
entries (``.fseventsd``, ``.Spotlight-V100`` ...) are ignored at the top level on both sides.
"""

from __future__ import annotations

import hashlib
import os
import stat
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

VOLUME_SYSTEM_NAMES = frozenset(
    {
        ".fseventsd",
        ".Spotlight-V100",
        ".Trashes",
        ".TemporaryItems",
        ".DocumentRevisions-V100",
        ".VolumeIcon.icns",
        ".com.apple.timemachine.donotpresent",
        ".com.apple.timemachine.supported",
        ".PKInstallSandboxManager",
        ".PKInstallSandboxManager-SystemSoftware",
        ".apdisk",
    }
)


@dataclass(frozen=True)
class Entry:
    kind: str  # f=file d=dir l=symlink o=other
    size: int
    mode: int
    uid: int
    gid: int
    link: str | None = None
    sha256: str | None = None


@dataclass
class Snapshot:
    entries: dict[str, Entry] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    seconds: float = 0.0

    @property
    def files(self) -> int:
        return sum(1 for e in self.entries.values() if e.kind == "f")

    @property
    def dirs(self) -> int:
        return sum(1 for e in self.entries.values() if e.kind == "d")

    @property
    def symlinks(self) -> int:
        return sum(1 for e in self.entries.values() if e.kind == "l")

    @property
    def total_bytes(self) -> int:
        return sum(e.size for e in self.entries.values() if e.kind == "f")


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _kind(mode: int) -> str:
    if stat.S_ISREG(mode):
        return "f"
    if stat.S_ISDIR(mode):
        return "d"
    if stat.S_ISLNK(mode):
        return "l"
    return "o"


def snapshot(root: Path, *, hash_files: bool = True, workers: int = 8) -> Snapshot:
    start = time.monotonic()
    snap = Snapshot()
    to_hash: list[tuple[str, str]] = []
    root_s = str(root)

    def onerror(exc: OSError) -> None:
        snap.errors.append(f"walk: {exc}")

    for dirpath, dirnames, filenames in os.walk(root_s, onerror=onerror, followlinks=False):
        rel_dir = os.path.relpath(dirpath, root_s)
        if rel_dir == ".":
            dirnames[:] = [d for d in dirnames if d not in VOLUME_SYSTEM_NAMES]
            filenames = [f for f in filenames if f not in VOLUME_SYSTEM_NAMES]
        for name in [*dirnames, *filenames]:
            full = os.path.join(dirpath, name)
            rel = os.path.normpath(os.path.join(rel_dir, name))
            try:
                st = os.lstat(full)
            except OSError as exc:
                snap.errors.append(f"lstat {rel}: {exc}")
                continue
            kind = _kind(st.st_mode)
            link = os.readlink(full) if kind == "l" else None
            snap.entries[rel] = Entry(
                kind=kind,
                size=st.st_size if kind == "f" else 0,
                mode=stat.S_IMODE(st.st_mode),
                uid=st.st_uid,
                gid=st.st_gid,
                link=link,
            )
            if kind == "f" and hash_files:
                to_hash.append((rel, full))

    if to_hash:
        with ThreadPoolExecutor(max_workers=workers) as pool:

            def job(item: tuple[str, str]) -> tuple[str, str | None, str | None]:
                rel, full = item
                try:
                    return rel, _sha256(full), None
                except OSError as exc:
                    return rel, None, f"read {rel}: {exc}"

            for rel, digest, err in pool.map(job, to_hash):
                if err:
                    snap.errors.append(err)
                else:
                    e = snap.entries[rel]
                    snap.entries[rel] = Entry(e.kind, e.size, e.mode, e.uid, e.gid, e.link, digest)
    snap.seconds = time.monotonic() - start
    return snap


def compare(src: Snapshot, dst: Snapshot) -> list[str]:
    """Differences between two snapshots, as readable lines. Empty list = identical."""
    diffs: list[str] = [f"src {e}" for e in src.errors] + [f"dst {e}" for e in dst.errors]
    for rel in sorted(src.entries.keys() - dst.entries.keys()):
        diffs.append(f"missing in copy: {rel}")
    for rel in sorted(dst.entries.keys() - src.entries.keys()):
        diffs.append(f"extra in copy: {rel}")
    for rel in sorted(src.entries.keys() & dst.entries.keys()):
        a, b = src.entries[rel], dst.entries[rel]
        if a.kind != b.kind:
            diffs.append(f"type differs: {rel} ({a.kind} vs {b.kind})")
            continue
        if a.mode != b.mode:
            diffs.append(f"mode differs: {rel} ({oct(a.mode)} vs {oct(b.mode)})")
        if (a.uid, a.gid) != (b.uid, b.gid):
            diffs.append(f"owner differs: {rel} ({a.uid}:{a.gid} vs {b.uid}:{b.gid})")
        if a.kind == "l" and a.link != b.link:
            diffs.append(f"symlink target differs: {rel}")
        if a.kind == "f":
            if a.size != b.size:
                diffs.append(f"size differs: {rel} ({a.size} vs {b.size})")
            elif a.sha256 != b.sha256:
                diffs.append(f"content differs: {rel}")
    return diffs
