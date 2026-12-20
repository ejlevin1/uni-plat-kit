"""Typer integration of core's privilege model (:mod:`uni_plat_kit_core.privilege`).

``@privileged(reason=...)`` here is core's decorator plus the CLI help text: the command's
help starts with ``[requires sudo]`` and says why. Put it *under* ``@app.command()``.
Everything else (``@requires_root``, ``@dry_run_only``, ``invoking_user``,
``as_invoking_user``, ``audit``) is used straight from core.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar

from rich.markup import escape

from uni_plat_kit.lib.common import err_console
from uni_plat_kit_core import privilege as core

__all__ = ["install_reporter", "privileged"]

F = TypeVar("F", bound=Callable[..., Any])


def privileged(reason: str) -> Callable[[F], F]:
    """Core ``@privileged`` plus a ``[requires sudo]`` prefix and reason in the Typer help."""

    def deco(fn: F) -> F:
        wrapped = core.privileged(reason)(fn)
        doc = (fn.__doc__ or "").strip()
        first, _, rest = doc.partition("\n")
        wrapped.__doc__ = f"\\[requires sudo] {first}\n\nRequires sudo: {reason}. --dry-run works without it." + (
            f"\n\n{rest.strip()}" if rest.strip() else ""
        )
        return wrapped

    return deco


def _rich_reporter(message: str) -> None:
    text = escape(message)
    if text.startswith("error:"):
        text = "[red]error:[/red]" + text[len("error:") :]
    err_console.print(text, soft_wrap=True)


def install_reporter() -> None:
    """Print core's privilege errors through the rich console (colour)."""
    core.set_reporter(_rich_reporter)
