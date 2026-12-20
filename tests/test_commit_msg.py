"""The Conventional Commits checker used by the commit-msg hook and the commits workflow."""

from __future__ import annotations

import pytest

import check_commit_msg as ccm


@pytest.mark.parametrize(
    "msg",
    [
        "feat: initial release of uni-plat-kit",
        "feat(core): add platforms.simulate",
        "fix(cli): handle a missing state file",
        "chore: release main",
        "chore(main): release uni-plat-kit-core 0.2.0",
        "fix(volume): handle a missing state file",
        "feat(cli)!: rename the root group\n\nBREAKING CHANGE: old name removed",
        "chore(release): v0.2.0",
        "Merge branch 'x'",
    ],
)
def test_valid(msg: str) -> None:
    assert ccm.check(msg) == []


@pytest.mark.parametrize(
    "msg",
    ["added stuff", "Feat: x", "feat:x", "feat(): x", "style: x", "feat: x\nbody without blank line", ""],
)
def test_invalid(msg: str) -> None:
    assert ccm.check(msg) != []
