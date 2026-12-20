# Changelog

## 0.1.0 (unreleased)

### Features

* pytest plugin (auto-loaded via `pytest11`): markers `platform`, `os_only`, `arch_only`,
  `requires_tool`, `requires_root`, `integration`, `slow`; options `--simulate-platform`,
  `--run-integration`, `--run-slow`; ini `upk_test_dirs`.
* Folder conventions `tests/arch/<key>/`, `tests/os/<os>/`, `tests/root/`: auto-marked, not
  imported on a mismatch, reported as skips with a summary line.
* Fixtures `fake_platform`, `fake_root`, `fake_sudo_user`, `fake_user`, `command_recorder`,
  `temp_tree`, `isolated_home`.
