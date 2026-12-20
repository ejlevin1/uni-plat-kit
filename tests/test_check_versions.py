"""scripts/check_versions.py: versions, the release-please manifest, internal pins and tags."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

import check_versions as cv

REPO = Path(__file__).resolve().parents[1]


def test_repo_is_consistent() -> None:
    assert cv.check(REPO) == []


@pytest.mark.parametrize(
    ("spec", "version", "ok"),
    [
        (">=0.1,<0.2", "0.1.0", True),
        (">=0.1,<0.2", "0.1.9", True),
        (">=0.1,<0.2", "0.2.0", False),
        (">=1.2,<2", "1.9.3", True),
        (">=1.2,<2", "2.0.0", False),
        ("~=1.2", "1.9.0", True),
        ("==0.1.0", "0.1.0", True),
        (">=0.1,<0.2,!=0.1.3", "0.1.3", False),
        ("weird", "0.1.0", False),
    ],
)
def test_admits(spec: str, version: str, ok: bool) -> None:
    assert cv.admits(spec, version) is ok


@pytest.mark.parametrize(("version", "rng"), [("0.1.0", ">=0.1,<0.2"), ("0.3.7", ">=0.3,<0.4"), ("1.2.0", ">=1.2,<2")])
def test_compatible_range(version: str, rng: str) -> None:
    assert cv.compatible_range(version) == rng


@pytest.fixture
def repo_copy(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(REPO / "packages", root / "packages", ignore=shutil.ignore_patterns("__pycache__", "tests"))
    for name in ("release-please-config.json", ".release-please-manifest.json"):
        shutil.copy(REPO / name, root / name)
    return root


def _bump_core(root: Path, version: str) -> None:
    init = root / "packages/uni-plat-kit-core/src/uni_plat_kit_core/__init__.py"
    init.write_text(re.sub(r'__version__ = "[^"]*"', f'__version__ = "{version}"', init.read_text()))
    manifest = json.loads((root / ".release-please-manifest.json").read_text())
    manifest["packages/uni-plat-kit-core"] = version
    (root / ".release-please-manifest.json").write_text(json.dumps(manifest))


def test_core_minor_bump_breaks_pins_and_fix_repairs_them(repo_copy: Path) -> None:
    _bump_core(repo_copy, "0.2.0")
    problems = cv.check(repo_copy)
    assert len(problems) == 2 and all("uni-plat-kit-core>=0.2,<0.3" in p for p in problems)
    cv.check(repo_copy, fix=True)
    assert cv.check(repo_copy) == []
    assert '"uni-plat-kit-core>=0.2,<0.3"' in (repo_copy / "packages/uni-plat-kit/pyproject.toml").read_text()


def test_core_patch_bump_keeps_pins(repo_copy: Path) -> None:
    _bump_core(repo_copy, "0.1.1")
    assert cv.check(repo_copy) == []


def test_hand_edited_version_is_caught(repo_copy: Path) -> None:
    init = repo_copy / "packages/uni-plat-kit/src/uni_plat_kit/__init__.py"
    init.write_text(re.sub(r'__version__ = "[^"]*"', '__version__ = "9.9.9"', init.read_text()))
    assert any("never edit one by hand" in p for p in cv.check(repo_copy))


def test_unregistered_package_is_caught(repo_copy: Path) -> None:
    cfg = json.loads((repo_copy / "release-please-config.json").read_text())
    del cfg["packages"]["packages/uni-plat-kit-testing"]
    (repo_copy / "release-please-config.json").write_text(json.dumps(cfg))
    assert any("missing from release-please-config.json" in p for p in cv.check(repo_copy))


def _released(path: str) -> str:
    """The version the manifest records for ``packages/<path>`` (what the tree is at)."""
    return str(json.loads((REPO / ".release-please-manifest.json").read_text())[f"packages/{path}"])


@pytest.mark.parametrize("package", ["uni-plat-kit-core", "uni-plat-kit-testing", "uni-plat-kit"])
def test_resolve_tag(package: str) -> None:
    version = _released(package)
    p = cv.resolve_tag(f"{package}-v{version}", REPO)
    assert p.name == package and p.version == version and p.dist == package.replace("-", "_")


@pytest.mark.parametrize(
    "tag",
    [
        "v0.1.0",
        "uni-plat-kit-core-v01.0.0",
        "uni-plat-kit-core-v0.1",
        "uni-plat-kit-core-v0.1.0-rc1",
        "other-v0.1.0",
        "uni-plat-kit-core-v9.9.9",
    ],
)
def test_resolve_tag_rejects(tag: str) -> None:
    with pytest.raises(ValueError):
        cv.resolve_tag(tag, REPO)
