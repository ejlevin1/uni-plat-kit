"""Marker definitions and the pure functions that decide whether a test runs here.

Kept free of pytest node handling so the rules are easy to read and to unit-test; the plugin
(:mod:`uni_plat_kit_testing.plugin`) applies them to collected items.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

from uni_plat_kit_core.platforms import PlatformInfo, normalise_machine, parse_key

__all__ = [
    "MARKERS",
    "RunEnv",
    "skip_reason_arch",
    "skip_reason_integration",
    "skip_reason_os",
    "skip_reason_platform",
    "skip_reason_root",
    "skip_reason_slow",
    "skip_reason_tools",
]

MARKERS: dict[str, str] = {
    "platform": 'platform(*keys): run only on these platform keys, e.g. platform("arm64_darwin", "x86_64_linux")',
    "os_only": 'os_only(*os_names): run only on these OSes (sys.platform values), e.g. os_only("darwin", "linux")',
    "arch_only": 'arch_only(*arches): run only on these CPU architectures, e.g. arch_only("arm64", "x86_64")',
    "requires_tool": 'requires_tool(*programs): skip unless every program is on PATH, e.g. requires_tool("diskutil")',
    "requires_root": "requires_root: skip unless the test process runs as root (euid 0)",
    "integration": "integration: touches real services or the real host; skipped unless --run-integration",
    "slow": "slow: takes seconds or more; skipped unless --run-slow",
}
"""Every marker the plugin registers (so ``--strict-markers`` accepts them), with its help."""


@dataclass(frozen=True)
class RunEnv:
    """What the skip rules look at: the (possibly simulated) platform, the euid and options."""

    platform: PlatformInfo
    euid: int
    run_integration: bool = False
    run_slow: bool = False
    which: Callable[[str], str | None] = shutil.which


def _need(args: Sequence[object], marker: str) -> list[str]:
    values = [str(a) for a in args]
    if not values:
        raise ValueError(f"@pytest.mark.{marker} needs at least one argument")
    return values


def skip_reason_platform(keys: Iterable[object], env: RunEnv) -> str | None:
    """``requires arm64_darwin (this is x86_64_linux)``, or None when the key matches."""
    wanted = sorted({parse_key(k).key for k in _need(list(keys), "platform")})
    if env.platform.key in wanted:
        return None
    return f"requires {' or '.join(wanted)} (this is {env.platform.key})"


def skip_reason_os(os_names: Iterable[object], env: RunEnv) -> str | None:
    """``requires darwin (this is linux)``, or None when the OS matches."""
    wanted = sorted({o.lower() for o in _need(list(os_names), "os_only")})
    if env.platform.os_name in wanted:
        return None
    return f"requires {' or '.join(wanted)} (this is {env.platform.os_name})"


def skip_reason_arch(arches: Iterable[object], env: RunEnv) -> str | None:
    """``requires arm64 (this is x86_64)``, or None when the architecture matches."""
    wanted = sorted({normalise_machine(a) for a in _need(list(arches), "arch_only")})
    if env.platform.arch in wanted:
        return None
    return f"requires {' or '.join(wanted)} (this is {env.platform.arch})"


def skip_reason_tools(programs: Iterable[object], env: RunEnv) -> str | None:
    """``requires diskutil on PATH (missing: diskutil)``, or None when all are found."""
    wanted = _need(list(programs), "requires_tool")
    missing = [p for p in wanted if env.which(p) is None]
    if not missing:
        return None
    return f"requires {', '.join(wanted)} on PATH (missing: {', '.join(missing)})"


def skip_reason_root(env: RunEnv) -> str | None:
    """``requires root (euid 501)``, or None when running as root."""
    return None if env.euid == 0 else f"requires root (euid {env.euid})"


def skip_reason_integration(env: RunEnv) -> str | None:
    """Why an ``integration`` test does not run, or None with ``--run-integration``."""
    return None if env.run_integration else "integration test: run with --run-integration"


def skip_reason_slow(env: RunEnv) -> str | None:
    """Why a ``slow`` test does not run, or None with ``--run-slow``."""
    return None if env.run_slow else "slow test: run with --run-slow"
