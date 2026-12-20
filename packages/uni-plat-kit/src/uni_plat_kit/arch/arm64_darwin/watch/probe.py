"""Watch probe: do live file-change notifications still work under PATH?

``.fseventsd/no_log`` should only stop fseventsd's *persistent* event history, but editors and
language servers depend on live notifications, so we test them directly:

(a) FSEvents: a live FSEventStream on PATH (file-level events, no defer), via
    pyobjc-framework-FSEvents. Chosen over a compiled Swift helper (needs a matching Xcode/CLT
    toolchain, slow first compile, temp binaries) and raw ctypes (hand-written CF callback
    signatures and run-loop plumbing): pyobjc ships prebuilt arm64 wheels, is pinned in the uv
    project and calls the real CoreServices API in-process. The stream runs on a private
    CFRunLoop in a thread.
(b) kqueue: ``select.kqueue`` with ``KQ_FILTER_VNODE`` on the probe dir and on the probe file
    (``O_EVTONLY``) - the mechanism Go's fsnotify (and so gopls) uses on macOS.

Operations (in ``PATH/.vm-probe-<rand>``): create file, modify it, rename it, create a subdir,
delete the file. Each op waits until every watcher has seen its expected events or times out;
the latency per watcher is recorded. Only the probe dir is removed afterwards.
"""

from __future__ import annotations

import os
import secrets
import select
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# FSEvents flag bits (CoreServices FSEvents.h); defined here so the module imports without pyobjc.
FSE_MUST_SCAN_SUBDIRS = 0x00000001
FSE_USER_DROPPED = 0x00000002
FSE_KERNEL_DROPPED = 0x00000004
FSE_ITEM_CREATED = 0x00000100
FSE_ITEM_REMOVED = 0x00000200
FSE_ITEM_INODE_META_MOD = 0x00000400
FSE_ITEM_RENAMED = 0x00000800
FSE_ITEM_MODIFIED = 0x00001000
FSE_ITEM_IS_FILE = 0x00010000
FSE_ITEM_IS_DIR = 0x00020000

KQ_FFLAGS = (
    select.KQ_NOTE_WRITE
    | select.KQ_NOTE_EXTEND
    | select.KQ_NOTE_DELETE
    | select.KQ_NOTE_RENAME
    | select.KQ_NOTE_ATTRIB
    | select.KQ_NOTE_LINK
)


@dataclass
class Event:
    t: float
    key: str  # FSEvents: basename of the path; kqueue: label of the watched vnode
    flags: int


class FSEventsWatcher:
    name = "fsevents"

    def __init__(self, path: Path, probe_name: str) -> None:
        self.path = path
        self.probe_name = probe_name
        self.events: list[Event] = []
        self.dropped = False
        self.error: str | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()
        self._ready.wait(10)
        if not self.error:
            time.sleep(0.3)  # let fseventsd register the stream before the first op

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(5)

    def snapshot(self) -> list[Event]:
        with self._lock:
            return list(self.events)

    def _run(self) -> None:
        try:
            import CoreFoundation as CF
            import FSEvents as F
        except Exception as exc:  # pragma: no cover - depends on the environment
            self.error = f"pyobjc FSEvents unavailable: {exc}"
            self._ready.set()
            return

        def callback(_stream: Any, _info: Any, n: int, paths: Any, flags: Any, _ids: Any) -> None:
            now = time.monotonic()
            with self._lock:
                for i in range(n):
                    p = paths[i]
                    if isinstance(p, bytes):
                        p = p.decode("utf-8", "replace")
                    f = int(flags[i])
                    if f & (FSE_USER_DROPPED | FSE_KERNEL_DROPPED | FSE_MUST_SCAN_SUBDIRS):
                        self.dropped = True
                    if f"/{self.probe_name}/" in f"{p}/" or p.rstrip("/").endswith(self.probe_name):
                        self.events.append(Event(now, os.path.basename(p.rstrip("/")), f))

        try:
            stream = F.FSEventStreamCreate(
                None,
                callback,
                None,
                [str(self.path)],
                F.kFSEventStreamEventIdSinceNow,
                0.05,
                F.kFSEventStreamCreateFlagFileEvents | F.kFSEventStreamCreateFlagNoDefer,
            )
            if stream is None:
                raise RuntimeError("FSEventStreamCreate returned NULL")
            loop = CF.CFRunLoopGetCurrent()
            F.FSEventStreamScheduleWithRunLoop(stream, loop, CF.kCFRunLoopDefaultMode)
            if not F.FSEventStreamStart(stream):
                raise RuntimeError("FSEventStreamStart failed")
        except Exception as exc:
            self.error = f"FSEvents stream setup failed: {exc}"
            self._ready.set()
            return
        self._ready.set()
        try:
            while not self._stop.is_set():
                CF.CFRunLoopRunInMode(CF.kCFRunLoopDefaultMode, 0.05, False)
        finally:
            F.FSEventStreamStop(stream)
            F.FSEventStreamInvalidate(stream)
            F.FSEventStreamRelease(stream)


class KqueueWatcher:
    name = "kqueue"

    def __init__(self, probe_dir: Path) -> None:
        self.probe_dir = probe_dir
        self.events: list[Event] = []
        self.error: str | None = None
        self._kq = select.kqueue()
        self._labels: dict[int, str] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def add(self, path: Path, label: str) -> None:
        fd = os.open(path, os.O_EVTONLY)
        self._labels[fd] = label
        ev = select.kevent(
            fd,
            filter=select.KQ_FILTER_VNODE,
            flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
            fflags=KQ_FFLAGS,
        )
        self._kq.control([ev], 0, 0)

    def start(self) -> None:
        self.add(self.probe_dir, "dir")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(5)
        for fd in self._labels:
            try:
                os.close(fd)
            except OSError:
                pass
        self._kq.close()

    def snapshot(self) -> list[Event]:
        with self._lock:
            return list(self.events)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                evs = self._kq.control(None, 32, 0.05)
            except OSError as exc:
                self.error = f"kevent failed: {exc}"
                return
            now = time.monotonic()
            with self._lock:
                for ev in evs:
                    self.events.append(Event(now, self._labels.get(ev.ident, "?"), ev.fflags))


Pred = Callable[[Event], bool]


def _fse(name: str, bit: int) -> Pred:
    return lambda e: e.key == name and bool(e.flags & bit)


def _kq(label: str, bits: int) -> Pred:
    return lambda e: e.key == label and bool(e.flags & bits)


@dataclass
class OpResult:
    op: str
    expected: int
    seen: int
    latency_ms: float | None


@dataclass
class WatcherResult:
    name: str
    ops: list[OpResult] = field(default_factory=list)
    error: str | None = None
    note: str | None = None

    @property
    def expected(self) -> int:
        return sum(o.expected for o in self.ops)

    @property
    def seen(self) -> int:
        return sum(o.seen for o in self.ops)

    @property
    def ok(self) -> bool:
        return self.error is None and self.ops != [] and self.seen == self.expected

    def as_dict(self) -> dict[str, Any]:
        return {
            "watcher": self.name,
            "ok": self.ok,
            "expected": self.expected,
            "seen": self.seen,
            "error": self.error,
            "note": self.note,
            "ops": [o.__dict__ for o in self.ops],
        }


def run_probe(path: Path, *, timeout: float = 5.0) -> list[WatcherResult]:
    """Run the probe under ``path``. Creates and removes only ``path/.vm-probe-<rand>``."""
    probe_name = f".vm-probe-{secrets.token_hex(4)}"
    probe_dir = path / probe_name
    probe_dir.mkdir()
    fse = FSEventsWatcher(path, probe_name)
    kq = KqueueWatcher(probe_dir)
    res_fse = WatcherResult("fsevents")
    res_kq = WatcherResult("kqueue")
    try:
        fse.start()
        res_fse.error = fse.error
        kq.start()
        a, b = probe_dir / "a.txt", probe_dir / "b.txt"

        def op_create() -> None:
            a.write_text("x")

        def op_modify() -> None:
            with a.open("a") as fh:
                fh.write("y")
                fh.flush()
                os.fsync(fh.fileno())

        def op_rename() -> None:
            a.rename(b)

        def op_mkdir() -> None:
            (probe_dir / "sub").mkdir()

        def op_delete() -> None:
            b.unlink()

        W, X, D, R = (
            select.KQ_NOTE_WRITE,
            select.KQ_NOTE_EXTEND,
            select.KQ_NOTE_DELETE,
            select.KQ_NOTE_RENAME,
        )
        ops: list[tuple[str, Callable[[], None], list[Pred], list[Pred]]] = [
            ("create file", op_create, [_fse("a.txt", FSE_ITEM_CREATED)], [_kq("dir", W)]),
            ("modify file", op_modify, [_fse("a.txt", FSE_ITEM_MODIFIED)], [_kq("file", W | X)]),
            (
                "rename file",
                op_rename,
                [_fse("a.txt", FSE_ITEM_RENAMED), _fse("b.txt", FSE_ITEM_RENAMED)],
                [_kq("file", R), _kq("dir", W)],
            ),
            ("create dir", op_mkdir, [_fse("sub", FSE_ITEM_CREATED)], [_kq("dir", W)]),
            (
                "delete file",
                op_delete,
                [_fse("b.txt", FSE_ITEM_REMOVED)],
                [_kq("file", D), _kq("dir", W)],
            ),
        ]
        for label, fn, fse_preds, kq_preds in ops:
            time.sleep(0.1)  # separate ops so late events of one op don't satisfy the next
            t0 = time.monotonic()
            fn()
            if label == "create file":
                kq.add(a, "file")  # fsnotify-style: watch each file too
            pending = {
                "fsevents": (fse, fse_preds, res_fse) if fse.error is None else None,
                "kqueue": (kq, kq_preds, res_kq),
            }
            seen_at: dict[str, dict[int, float]] = {k: {} for k in pending}
            deadline = t0 + timeout
            while time.monotonic() < deadline:
                done = True
                for key, item in pending.items():
                    if item is None:
                        continue
                    watcher, preds, _ = item
                    events = [e for e in watcher.snapshot() if e.t >= t0]
                    for i, pred in enumerate(preds):
                        if i not in seen_at[key]:
                            hit = next((e for e in events if pred(e)), None)
                            if hit is not None:
                                seen_at[key][i] = hit.t
                    if len(seen_at[key]) < len(preds):
                        done = False
                if done:
                    break
                time.sleep(0.01)
            for key, item in pending.items():
                if item is None:
                    continue
                _, preds, result = item
                hits = seen_at[key]
                latency = (max(hits.values()) - t0) * 1000 if len(hits) == len(preds) else None
                result.ops.append(OpResult(label, len(preds), len(hits), latency))
        if fse.dropped:
            res_fse.note = "stream reported dropped events / MustScanSubDirs"
        res_kq.error = kq.error
    finally:
        fse.stop()
        kq.stop()
        shutil.rmtree(probe_dir, ignore_errors=True)  # exactly the probe dir we created
    return [res_fse, res_kq]


def gopls_instructions(path: Path) -> list[str]:
    """Manual gopls check. An automated LSP session (initialize, didOpen, didChangeWatchedFiles,
    diagnostics) is too heavy and editor-dependent to be reliable here; gopls on macOS relies on
    the editor's watcher (FSEvents in VS Code) or fsnotify (kqueue), both covered by the probe."""
    gomod = next(
        (p for p in [path / "go.mod", *path.glob("*/go.mod"), *path.glob("*/*/go.mod")] if p.is_file()),
        None,
    )
    if shutil.which("gopls") is None:
        return ["gopls is not on PATH; skipping the gopls check."]
    if gomod is None:
        return [f"No go.mod within two levels of {path}; skipping the gopls check."]
    mod = gomod.parent
    return [
        f"gopls check (manual), module {mod}:",
        f"  1. Open a .go file in {mod} in your editor (gopls running).",
        "  2. From a terminal: printf 'package <pkg>\\nfunc VmProbe() {}\\n' \\",
        "       > <pkgdir>/vm_probe_tmp.go",
        "  3. In the editor, call VmProbe() in that package: it must resolve in ~2 s, no reload.",
        "  4. rm <pkgdir>/vm_probe_tmp.go: the call must turn into an 'undefined' error.",
    ]
