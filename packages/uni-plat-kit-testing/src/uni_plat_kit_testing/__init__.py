"""uni-plat-kit-testing: a pytest plugin for platform-aware host tools.

Installing the package is enough: pytest loads :mod:`uni_plat_kit_testing.plugin` through
its ``pytest11`` entry point (or explicitly with ``-p uni_plat_kit_testing``). It adds the
markers ``platform``, ``os_only``, ``arch_only``, ``requires_tool``, ``requires_root``,
``integration`` and ``slow``; the folder conventions ``tests/arch/<key>/``,
``tests/os/<os>/`` and ``tests/root/``; the ``--simulate-platform``, ``--run-integration``
and ``--run-slow`` options; and the fixtures ``fake_platform``, ``fake_root``,
``fake_sudo_user``, ``fake_user``, ``command_recorder``, ``temp_tree`` and ``isolated_home``.

The classes behind the fixtures are importable for type hints.
"""

from __future__ import annotations

from uni_plat_kit_testing.fixtures import CommandRecorder, FakePlatform, Response, TreeFactory
from uni_plat_kit_testing.markers import MARKERS, RunEnv

__version__ = "0.1.0"
__all__ = ["MARKERS", "CommandRecorder", "FakePlatform", "Response", "RunEnv", "TreeFactory", "__version__"]

# When registered by name (`-p uni_plat_kit_testing`), load the hooks and fixtures module.
pytest_plugins = ["uni_plat_kit_testing.plugin"]
