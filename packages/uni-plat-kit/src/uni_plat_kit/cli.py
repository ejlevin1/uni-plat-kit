"""uni-plat-kit: the Universal Platform Kit CLI.

The root Typer app. Platform-neutral command groups live in ``uni_plat_kit.cmds``;
platform-specific ones in ``uni_plat_kit.arch.<arch>_<os>.cmds`` (e.g. ``arm64_darwin``) and
are registered below with plain imports behind a platform check
(``uni_plat_kit_core.platforms``). Installed as the ``uni-plat-kit`` and ``upk`` console
scripts.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated

import typer

import uni_plat_kit_core
from uni_plat_kit import __version__
from uni_plat_kit.lib.privilege import install_reporter
from uni_plat_kit_core.platforms import current_key

PROG_NAMES = ("uni-plat-kit", "upk")
PLATFORM_KEY = current_key()


def _version(value: bool) -> None:
    if value:
        typer.echo(f"uni-plat-kit {__version__} (uni-plat-kit-core {uni_plat_kit_core.__version__})")
        raise typer.Exit()


def build_app(platform_key: str) -> tuple[typer.Typer, list[str]]:
    """The root app with the command groups for ``platform_key``, and the platform dirs loaded.

    Platform groups are imported here, behind the check, so another platform never imports
    them (they may need macOS-only modules).
    """
    root = typer.Typer(no_args_is_help=True, add_completion=False)
    loaded: list[str] = []

    # -- platform-neutral groups (cmds/) -------------------------------------------------------
    # (none yet; register like: from uni_plat_kit.cmds import foo; root.add_typer(foo.app, name="foo"))

    # -- arch/arm64_darwin --------------------------------------------------------------------
    if platform_key == "arm64_darwin":
        from uni_plat_kit.arch.arm64_darwin.cmds import volume

        root.add_typer(volume.app, name="volume")
        loaded.append("arch/arm64_darwin")

    @root.callback(
        help=(
            "Universal Platform Kit: host utilities for build machines.\n\n"
            f"Platform {platform_key}; platform dirs loaded: {', '.join(loaded) or 'none'}."
        )
    )
    def _root(
        version: Annotated[
            bool,
            typer.Option("--version", callback=_version, is_eager=True, help="Print the version and exit."),
        ] = False,
    ) -> None:
        """Root callback: only handles --version."""

    return root, loaded


app, LOADED = build_app(PLATFORM_KEY)


def prog_name(argv0: str | None = None) -> str:
    """``upk`` when invoked as ``upk``, else ``uni-plat-kit``."""
    name = Path(sys.argv[0] if argv0 is None else argv0).name
    return name if name in PROG_NAMES else PROG_NAMES[0]


def main() -> None:
    """Console-script entry point (``uni-plat-kit`` and ``upk``)."""
    install_reporter()
    app(prog_name=prog_name())


if __name__ == "__main__":
    main()
