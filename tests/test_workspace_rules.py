"""Workspace-wide rules: the platform banned-api covers every package; the skill is well-formed;
the agent files require it; the release tag patterns match the packages."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import check_skill as cs

REPO = Path(__file__).resolve().parents[1]


def _ruff(path: str, code: str) -> subprocess.CompletedProcess[str]:
    ruff = shutil.which("ruff") or str(Path(sys.executable).parent / "ruff")
    return subprocess.run(
        [ruff, "check", "--no-cache", "--select", "TID251", "--stdin-filename", path, "-"],
        input=code,
        capture_output=True,
        text=True,
        cwd=REPO,
        check=False,
    )


@pytest.mark.parametrize(
    "path",
    [
        "packages/uni-plat-kit-core/src/uni_plat_kit_core/run.py",
        "packages/uni-plat-kit-testing/src/uni_plat_kit_testing/plugin.py",
        "packages/uni-plat-kit/src/uni_plat_kit/cli.py",
        "packages/uni-plat-kit/tests/test_cli.py",
        "scripts/anything.py",
        "tests/test_anything.py",
    ],
)
@pytest.mark.parametrize(
    "code", ["import platform\nplatform.machine()\n", "import sys\nsys.platform\n", "import os\nos.uname()\n"]
)
def test_platform_reads_are_banned_everywhere(path: str, code: str) -> None:
    res = _ruff(path, code)
    assert res.returncode == 1 and "TID251" in res.stdout, res.stdout + res.stderr


def test_platforms_module_is_the_exception() -> None:
    res = _ruff(
        "packages/uni-plat-kit-core/src/uni_plat_kit_core/platforms.py", "import platform\nplatform.machine()\n"
    )
    assert res.returncode == 0, res.stdout


def test_skill_and_agent_files_are_valid() -> None:
    assert cs.check(REPO) == []


def test_skill_check_catches_problems(tmp_path: Path) -> None:
    shutil.copytree(REPO / ".claude", tmp_path / ".claude")
    shutil.copy(REPO / "AGENTS.md", tmp_path / "AGENTS.md")
    shutil.copy(REPO / "CLAUDE.md", tmp_path / "CLAUDE.md")
    assert cs.check(tmp_path) == []
    skill = tmp_path / ".claude/skills/uni-plat-kit-dev"
    (skill / "references/testing.md").unlink()
    (skill / "references/orphan.md").write_text("# not linked\n")
    text = (skill / "SKILL.md").read_text().replace("name: uni-plat-kit-dev", "name: Wrong Name", 1)
    (skill / "SKILL.md").write_text(text)
    (tmp_path / "CLAUDE.md").write_text("no import\n")
    problems = "\n".join(cs.check(tmp_path))
    for expected in (
        "name 'Wrong Name'",
        "references/testing.md' does not exist",
        "orphan.md: not linked",
        "CLAUDE.md must",
    ):
        assert expected in problems


def test_frontmatter_parser() -> None:
    fm = cs.parse_frontmatter("---\nname: x\ndescription: >-\n  one\n  two\n---\nbody\n")
    assert fm == {"name": "x", "description": "one two"}
    assert cs.parse_frontmatter("no frontmatter") is None


def test_release_tag_patterns_cover_every_package() -> None:
    release = (REPO / ".github/workflows/release.yml").read_text()
    for pyproject in sorted(REPO.glob("packages/*/pyproject.toml")):
        name = pyproject.parent.name
        assert f'- "{name}-v*"' in release, f"release.yml does not trigger on {name}-v* tags"
