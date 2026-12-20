"""uni_plat_kit_core.platforms: keys, aliases and the simulate() test hook."""

from __future__ import annotations

import pytest

from uni_plat_kit_core import platforms
from uni_plat_kit_core.platforms import PlatformInfo


@pytest.mark.parametrize(
    ("machine", "expected"),
    [("aarch64", "arm64"), ("AMD64", "x86_64"), ("x64", "x86_64"), ("arm64", "arm64"), (" X86_64 ", "x86_64")],
)
def test_normalise_machine(machine: str, expected: str) -> None:
    assert platforms.normalise_machine(machine) == expected


def test_alias_map_is_the_documented_one() -> None:
    assert platforms.MACHINE_ALIASES == {"aarch64": "arm64", "amd64": "x86_64", "x64": "x86_64"}


@pytest.mark.parametrize(
    ("key", "info"),
    [
        ("arm64_darwin", PlatformInfo("darwin", "arm64")),
        ("x86_64_linux", PlatformInfo("linux", "x86_64")),
        ("aarch64_linux", PlatformInfo("linux", "arm64")),
    ],
)
def test_parse_key(key: str, info: PlatformInfo) -> None:
    assert platforms.parse_key(key) == info
    assert platforms.parse_key(key).key == info.key


@pytest.mark.parametrize("bad", ["", "darwin", "_darwin", "arm64_"])
def test_parse_key_rejects(bad: str) -> None:
    with pytest.raises(ValueError, match="bad platform key"):
        platforms.parse_key(bad)


def test_current_key_is_arch_underscore_os() -> None:
    assert platforms.current_key() == f"{platforms.arch()}_{platforms.os_name()}"
    assert platforms.is_macos() == (platforms.os_name() == "darwin")
    assert platforms.is_linux() == (platforms.os_name() == "linux")


def test_simulate_key_nests_and_restores() -> None:
    before = platforms.current()
    with platforms.simulate("x86_64_linux") as outer:
        assert outer == PlatformInfo("linux", "x86_64")
        assert platforms.is_simulated()
        assert platforms.current_key() == "x86_64_linux"
        assert platforms.is_linux() and not platforms.is_macos()
        with platforms.simulate(os="darwin"):
            assert platforms.current_key() == "x86_64_darwin"
            assert platforms.is_macos()
        with platforms.simulate(arch="aarch64"):
            assert platforms.current_key() == "arm64_linux"
        assert platforms.current_key() == "x86_64_linux"
    assert platforms.current() == before


def test_simulate_restores_after_an_exception() -> None:
    before = platforms.current_key()
    with pytest.raises(RuntimeError), platforms.simulate("arm64_windows"):
        raise RuntimeError("boom")
    assert platforms.current_key() == before


def test_simulate_rejects_key_and_parts() -> None:
    with pytest.raises(ValueError), platforms.simulate("arm64_darwin", os="linux"):
        pass
