# Changelog

## 0.1.0 (unreleased)

### Features

* `uni-plat-kit` / `upk` CLI with platform-specific command groups loaded by platform key.
* `volume` (arm64_darwin): `plan`, `move`, `verify`, `probe`, `undo`, `status` — move a folder onto
  its own APFS volume with fseventsd logging and Spotlight off, keeping its path; dry-run and JSON
  output everywhere; state in `~/.config/uni-plat-kit/volume-state.json`; fstab lines tagged
  `# uni-plat-kit:<NAME>`.
