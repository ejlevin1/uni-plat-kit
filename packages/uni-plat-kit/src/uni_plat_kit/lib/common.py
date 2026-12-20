"""CLI-side helpers shared by the command groups (Typer and rich live here, not in core).

- ``Ctx``: core's dry-run step runner (:class:`uni_plat_kit_core.run.Ctx`) with rich output.
- ``require_macos()``: platform guard for macOS-only commands (exit 2 elsewhere).
- ``user_path()``: expand ``~`` to the *invoking* user's home, also under sudo.
- ``fail()``: print a :class:`StepError` and its hint, return ``typer.Exit(1)``.
- ``human_bytes()``: decimal sizes as diskutil prints them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import typer
from rich.console import Console

from uni_plat_kit_core import platforms
from uni_plat_kit_core.privilege import invoking_user
from uni_plat_kit_core.run import Ctx as CoreCtx
from uni_plat_kit_core.run import Output, StepError, plist_cmd

__all__ = [
    "Ctx",
    "RichOutput",
    "StepError",
    "console",
    "err_console",
    "fail",
    "human_bytes",
    "plist_cmd",
    "require_macos",
    "user_path",
]

console = Console(highlight=False)
err_console = Console(stderr=True, highlight=False)


@dataclass
class RichOutput:
    """Core :class:`~uni_plat_kit_core.run.Output` on the rich console (text may hold markup)."""

    def message(self, text: str) -> None:
        console.print(text, soft_wrap=True)

    def step(self, text: str, *, dry_run: bool) -> None:
        prefix = "[dim]\\[dry-run][/dim] " if dry_run else ""
        console.print(f"{prefix}[bold cyan]$[/bold cyan] {text}", soft_wrap=True)

    def command_output(self, text: str) -> None:
        console.print(f"[dim]{text}[/dim]", soft_wrap=True, markup=False)


@dataclass
class Ctx(CoreCtx):
    """Core's step runner, printing through the rich console."""

    output: Output = field(default_factory=RichOutput)


def require_macos() -> None:
    """Exit 2 with a message unless running on macOS."""
    if not platforms.is_macos():
        err_console.print("[red]This command only runs on macOS.[/red]")
        raise typer.Exit(2)


def user_path(p: Path) -> Path:
    """Expand ``~`` to the *invoking* user's home (not root's under sudo); make absolute."""
    s = str(p)
    if s == "~" or s.startswith("~/"):
        p = invoking_user().home / s[2:]
    return p if p.is_absolute() else Path.cwd() / p


def fail(exc: StepError) -> typer.Exit:
    """Print ``exc`` (and its hint) to stderr and return the ``typer.Exit(1)`` to raise."""
    err_console.print(f"[red]error:[/red] {exc}", soft_wrap=True)
    if exc.hint:
        err_console.print(f"[yellow]hint:[/yellow] {exc.hint}", soft_wrap=True)
    return typer.Exit(1)


def human_bytes(n: float | None) -> str:
    """``1234567`` -> ``1.2 MB`` (decimal units); ``None`` -> ``?``."""
    if n is None:
        return "?"
    value = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if abs(value) < 1000:
            return f"{int(value)} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1000
    return f"{value:.1f} TB"
