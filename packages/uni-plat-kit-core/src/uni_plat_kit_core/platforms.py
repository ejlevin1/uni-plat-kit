"""The one place that reads the host platform.

Only this module calls ``platform.machine()``, ``platform.system()`` or reads
``sys.platform``; a ruff ``banned-api`` rule (TID251, configured in the workspace root
``pyproject.toml``) rejects them everywhere else. Code that needs the platform asks here.

The platform *key* is ``<arch>_<os_name>``, for example ``arm64_darwin`` or
``x86_64_linux``. It names a CLI's ``arch/<key>/`` package and a test suite's
``tests/arch/<key>/`` directory. ``arch`` is normalised through :data:`MACHINE_ALIASES`, so
Linux's ``aarch64`` and Windows' ``AMD64`` match the macOS spelling (``arm64``, ``x86_64``).

Tests can pretend to be another platform with :func:`simulate` (a context manager). It is a
test hook: production code never calls it, and there is no environment variable that
changes the answer, so a user cannot make a tool believe it runs somewhere else.
"""

from __future__ import annotations

import platform
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

__all__ = [
    "MACHINE_ALIASES",
    "PlatformInfo",
    "arch",
    "current",
    "current_key",
    "is_linux",
    "is_macos",
    "is_simulated",
    "normalise_machine",
    "os_name",
    "parse_key",
    "simulate",
]

MACHINE_ALIASES: dict[str, str] = {"aarch64": "arm64", "amd64": "x86_64", "x64": "x86_64"}
"""Machine names that mean the same CPU architecture, mapped to the macOS spelling."""


@dataclass(frozen=True)
class PlatformInfo:
    """An operating system plus a CPU architecture, e.g. ``darwin`` + ``arm64``."""

    os_name: str
    arch: str

    @property
    def key(self) -> str:
        """``<arch>_<os_name>``, e.g. ``arm64_darwin``."""
        return f"{self.arch}_{self.os_name}"


_overrides: list[PlatformInfo] = []


def normalise_machine(machine: str) -> str:
    """Lower-case ``machine`` and map aliases: ``aarch64`` -> ``arm64``, ``AMD64`` -> ``x86_64``."""
    lowered = machine.strip().lower()
    return MACHINE_ALIASES.get(lowered, lowered)


def parse_key(key: str) -> PlatformInfo:
    """Split a platform key into its parts: ``x86_64_linux`` -> ``PlatformInfo("linux", "x86_64")``.

    The OS name is the part after the *last* underscore (architectures such as ``x86_64``
    contain one). Raises ``ValueError`` for a key without an underscore or with an empty part.
    """
    arch_part, sep, os_part = key.strip().rpartition("_")
    if not sep or not arch_part or not os_part:
        raise ValueError(f"bad platform key {key!r}: expected <arch>_<os>, e.g. arm64_darwin or x86_64_linux")
    return PlatformInfo(os_name=os_part.lower(), arch=normalise_machine(arch_part))


def _real() -> PlatformInfo:
    return PlatformInfo(os_name=sys.platform, arch=normalise_machine(platform.machine()))


def current() -> PlatformInfo:
    """The platform the code runs on (or the one a test simulates)."""
    return _overrides[-1] if _overrides else _real()


def os_name() -> str:
    """``sys.platform``: ``darwin``, ``linux``, ``win32`` ..."""
    return current().os_name


def arch() -> str:
    """The normalised machine name: ``arm64``, ``x86_64`` ..."""
    return current().arch


def current_key() -> str:
    """``<arch>_<os_name>``, e.g. ``arm64_darwin``."""
    return current().key


def is_macos() -> bool:
    """True on macOS (``sys.platform == "darwin"``)."""
    return os_name() == "darwin"


def is_linux() -> bool:
    """True on Linux (``sys.platform == "linux"``)."""
    return os_name() == "linux"


def is_simulated() -> bool:
    """True while :func:`simulate` is active."""
    return bool(_overrides)


@contextmanager
def simulate(key: str | None = None, *, os: str | None = None, arch: str | None = None) -> Iterator[PlatformInfo]:
    """Test hook: make this module report another platform inside the ``with`` block.

    Pass a full ``key`` (``"x86_64_linux"``), or only ``os`` and/or ``arch``; a missing part
    keeps the current value. Blocks nest, and the previous answer comes back on exit.
    Used by the ``uni-plat-kit-testing`` pytest plugin (``fake_platform``,
    ``--simulate-platform``); production code must never call it.
    """
    if key is not None and (os is not None or arch is not None):
        raise ValueError("pass either key or os/arch, not both")
    base = current()
    if key is not None:
        info = parse_key(key)
    else:
        info = PlatformInfo(
            os_name=(os or base.os_name).lower(),
            arch=normalise_machine(arch) if arch else base.arch,
        )
    _overrides.append(info)
    try:
        yield info
    finally:
        # Remove this exact entry even if inner blocks were left unbalanced.
        for i in range(len(_overrides) - 1, -1, -1):
            if _overrides[i] is info:
                del _overrides[i]
                break
