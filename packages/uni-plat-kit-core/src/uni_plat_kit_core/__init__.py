"""uni-plat-kit-core: platform detection, the sudo privilege model and a dry-run step runner.

Stdlib only. The modules are the public API:

- :mod:`uni_plat_kit_core.platforms`: the only reader of the host platform
  (``current_key()`` -> ``arm64_darwin``, ``os_name()``, ``arch()``, ``is_macos()`` ...).
- :mod:`uni_plat_kit_core.privilege`: ``@privileged`` / ``@requires_root`` / ``@dry_run_only``,
  ``invoking_user()`` / ``as_invoking_user()`` and the static ``audit()``.
- :mod:`uni_plat_kit_core.run`: ``Ctx`` (dry-run aware step runner), ``StepError`` and safe
  subprocess helpers.
"""

from __future__ import annotations

from uni_plat_kit_core import platforms, privilege, run

__version__ = "0.1.1"
__all__ = ["__version__", "platforms", "privilege", "run"]
