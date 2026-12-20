"""Folder conventions: where a test file lives says where it can run.

====================  ===================================  ==============================
directory             marker added to its tests            runs when
====================  ===================================  ==============================
``tests/arch/<key>/``  ``platform(<key>)``                 the platform key is ``<key>``
``tests/os/<os>/``     ``os_only(<os>)``                   ``sys.platform`` is ``<os>``
``tests/root/``        ``requires_root``                   the process runs as root
====================  ===================================  ==============================

On a mismatch the directory is not imported at all (neither its test modules nor its
``conftest.py``), because such tests may import platform-only modules; each test file is
reported as one skipped test instead. (One exception: when you name a path inside such a
directory on the command line, pytest itself loads the ``conftest.py`` next to it before any
plugin runs; the test modules are still not imported.)
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from uni_plat_kit_testing.markers import RunEnv, skip_reason_os, skip_reason_platform, skip_reason_root

__all__ = ["DEFAULT_TEST_DIRS", "Convention", "classify", "classify_dir"]

DEFAULT_TEST_DIRS = ("tests",)
"""Directory names that start a convention (``<name>/arch/<key>/`` ...); ini ``upk_test_dirs``."""


@dataclass(frozen=True)
class Convention:
    """The convention a directory follows, e.g. ``arch`` + ``arm64_darwin``."""

    kind: str  # "arch" | "os" | "root"
    value: str  # the key or OS name; "" for root
    directory: Path  # tests/arch/<key>, tests/os/<os> or tests/root

    @property
    def label(self) -> str:
        """``tests/arch/arm64_darwin`` style, for messages."""
        parts = self.directory.parts
        return "/".join(parts[-3:] if self.kind != "root" else parts[-2:])

    def skip_reason(self, env: RunEnv) -> str | None:
        """Why tests in this directory do not run here, or None."""
        if self.kind == "arch":
            return skip_reason_platform([self.value], env)
        if self.kind == "os":
            return skip_reason_os([self.value], env)
        return skip_reason_root(env)


def _match(parts: tuple[str, ...], test_dirs: Iterable[str], *, is_dir: bool) -> tuple[int, Convention] | None:
    names = set(test_dirs)
    # Innermost match wins (a repo may nest packages that each have a tests/ dir).
    for i in range(len(parts) - 2, -1, -1):
        if parts[i] not in names:
            continue
        kind = parts[i + 1]
        if kind == "root":
            end = i + 2
            if len(parts) > end or (is_dir and len(parts) == end):
                return end, Convention("root", "", Path(*parts[:end]))
        elif kind in ("arch", "os") and len(parts) > i + 2:
            end = i + 3
            if len(parts) > end or (is_dir and len(parts) == end):
                return end, Convention(kind, parts[i + 2], Path(*parts[:end]))
    return None


def classify(path: Path, test_dirs: Iterable[str] = DEFAULT_TEST_DIRS) -> Convention | None:
    """The convention a test *file* at ``path`` falls under, or None."""
    found = _match(path.parts, test_dirs, is_dir=False)
    return found[1] if found else None


def classify_dir(path: Path, test_dirs: Iterable[str] = DEFAULT_TEST_DIRS) -> Convention | None:
    """The convention whose directory is exactly ``path`` (``tests/arch/<key>`` ...), or None."""
    found = _match(path.parts, test_dirs, is_dir=True)
    if found is None or found[0] != len(path.parts):
        return None
    return found[1]
