"""Platform-neutral CLI tests: entry point, version, the privilege audit and the rich reporter.

These run on every platform (and under --simulate-platform)."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

import uni_plat_kit
import uni_plat_kit_core
from uni_plat_kit import cli
from uni_plat_kit.lib.common import require_macos
from uni_plat_kit.lib.privilege import install_reporter
from uni_plat_kit_core import platforms, privilege

SRC = Path(uni_plat_kit.__file__).parent


def test_audit_no_unprivileged_path_to_root_helpers() -> None:
    assert privilege.audit(SRC) == []


def test_version() -> None:
    res = CliRunner().invoke(cli.app, ["--version"])
    assert res.exit_code == 0
    assert (
        res.output.strip()
        == f"uni-plat-kit {uni_plat_kit.__version__} (uni-plat-kit-core {uni_plat_kit_core.__version__})"
    )


def test_help_names_the_platform() -> None:
    res = CliRunner().invoke(cli.app, ["--help"])
    assert res.exit_code == 0
    assert f"Platform {platforms.current_key()}" in res.output


def test_other_platforms_load_no_platform_groups() -> None:
    app, loaded = cli.build_app("x86_64_linux")
    assert loaded == []
    res = CliRunner().invoke(app, ["--help"])
    assert res.exit_code == 0 and "platform dirs loaded: none" in res.output
    assert "volume" not in res.output


@pytest.mark.parametrize(
    ("argv0", "name"), [("/x/upk", "upk"), ("uni-plat-kit", "uni-plat-kit"), ("python", "uni-plat-kit")]
)
def test_prog_name(argv0: str, name: str) -> None:
    assert cli.prog_name(argv0) == name


def test_require_macos_on_a_simulated_linux(fake_platform: object, capsys: pytest.CaptureFixture[str]) -> None:
    import typer

    assert callable(fake_platform)
    fake_platform("x86_64_linux")
    with pytest.raises(typer.Exit) as exc:
        require_macos()
    assert exc.value.exit_code == 2


def test_rich_reporter(fake_user: privilege.InvokingUser, capsys: pytest.CaptureFixture[str]) -> None:
    install_reporter()
    try:
        with pytest.raises(SystemExit) as exc:
            privilege.check_privilege("creates a [volume]", dry_run=False)
    finally:
        privilege.set_reporter(None)
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "error: this command requires sudo (creates a [volume])." in err
    assert "re-run: sudo" in err
