"""Folder-convention classification (pure functions)."""

from __future__ import annotations

from pathlib import Path

import pytest

from uni_plat_kit_core.platforms import PlatformInfo
from uni_plat_kit_testing.layout import classify, classify_dir
from uni_plat_kit_testing.markers import RunEnv


@pytest.mark.parametrize(
    ("path", "kind", "value"),
    [
        ("pkg/tests/arch/arm64_darwin/test_a.py", "arch", "arm64_darwin"),
        ("pkg/tests/arch/arm64_darwin/deep/er/test_a.py", "arch", "arm64_darwin"),
        ("tests/os/linux/test_a.py", "os", "linux"),
        ("tests/root/test_a.py", "root", ""),
        ("a/tests/arch/arm64_darwin/tests/os/linux/test_a.py", "os", "linux"),  # innermost wins
    ],
)
def test_classify(path: str, kind: str, value: str) -> None:
    conv = classify(Path(path))
    assert conv is not None and (conv.kind, conv.value) == (kind, value)


@pytest.mark.parametrize("path", ["tests/test_a.py", "tests/arch/test_a.py", "src/arch/arm64_darwin/x.py"])
def test_classify_none(path: str) -> None:
    assert classify(Path(path)) is None


def test_classify_dir_is_exact() -> None:
    assert classify_dir(Path("p/tests/arch/arm64_darwin")) is not None
    assert classify_dir(Path("p/tests/root")) is not None
    assert classify_dir(Path("p/tests/arch")) is None
    assert classify_dir(Path("p/tests/arch/arm64_darwin/sub")) is None


def test_skip_reasons() -> None:
    env = RunEnv(platform=PlatformInfo("linux", "x86_64"), euid=1000)
    arch = classify_dir(Path("tests/arch/arm64_darwin"))
    assert arch is not None and arch.label == "tests/arch/arm64_darwin"
    assert arch.skip_reason(env) == "requires arm64_darwin (this is x86_64_linux)"
    linux = classify_dir(Path("tests/os/linux"))
    assert linux is not None and linux.skip_reason(env) is None
    root = classify_dir(Path("tests/root"))
    assert root is not None and root.skip_reason(env) == "requires root (euid 1000)"
