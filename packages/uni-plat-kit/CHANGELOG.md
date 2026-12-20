# Changelog

## [0.2.0](https://github.com/ejlevin1/uni-plat-kit/compare/uni-plat-kit-v0.1.0...uni-plat-kit-v0.2.0) (2026-12-20)

### ⚠ BREAKING CHANGES

* `volume move` (and `plan`) now exclude the new volume from Time Machine by default; pass
  `--no-tm-exclude` to keep it in backups.

### Features

* **volume:** Time Machine exclusion is the default for `volume move`
  (`--tm-exclude/--no-tm-exclude`, default on). After the final mount it runs
  `tmutil addexclusion -v <mount>`, which lives with the volume across remounts. It is skipped
  when the volume is already excluded, and a `tmutil` failure only warns with the command to run
  by hand. `plan` and `--dry-run` show the step.
* **volume:** `undo` removes the exclusion (`tmutil removeexclusion -v`) before unmounting or
  deleting the volume, and tolerates it already being gone.
* **volume:** `verify` reports a "Time Machine excluded" line (✓, or ⚠ included with the
  `sudo tmutil addexclusion -v <mount>` fix; ⚠ does not fail verify); `status` shows a Time
  Machine column (`tm_excluded` in `--json`). Volumes moved with 0.1.0 show ⚠ until you run the fix.

## 0.1.0 (unreleased)

### Features

* `uni-plat-kit` / `upk` CLI with platform-specific command groups loaded by platform key.
* `volume` (arm64_darwin): `plan`, `move`, `verify`, `probe`, `undo`, `status` — move a folder onto
  its own APFS volume with fseventsd logging and Spotlight off, keeping its path; dry-run and JSON
  output everywhere; state in `~/.config/uni-plat-kit/volume-state.json`; fstab lines tagged
  `# uni-plat-kit:<NAME>`.
