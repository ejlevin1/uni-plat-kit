# uni-plat-kit

The [Universal Platform Kit](https://github.com/ejlevin1/uni-plat-kit) CLI: host utilities for build
machines, one command group per topic. Console scripts: `uni-plat-kit` and the short alias `upk`.

```sh
uvx upk --help                       # run once, no install
uv tool install uni-plat-kit         # installs uni-plat-kit and upk into ~/.local/bin
```

First group: **`volume`** (macOS, Apple silicon). It moves a folder onto its own APFS volume with
fseventsd logging and Spotlight off, so heavy build churn stops loading fseventsd. The folder's
path does not change.

```sh
upk volume plan ~/work-dir.noindex --name work-dir --quota 200g     # read-only plan
sudo ~/.local/bin/upk volume move ~/work-dir.noindex --name work-dir --quota 200g
upk volume verify ~/work-dir.noindex
upk volume status --json
sudo ~/.local/bin/upk volume undo ~/work-dir.noindex
```

Every command takes `--dry-run`; `plan`, `verify` and `status` also take `--json`. Commands that
need root (`move`, `undo`) say `[requires sudo]` in their help and print the exact `sudo` line to
re-run; nothing inside ever calls `sudo` itself. The original folder is always kept as
`_<basename>` and `undo` restores it. The new volume is excluded from Time Machine by default
(`tmutil addexclusion -v`, which lives with the volume across remounts); `--no-tm-exclude` keeps
it in backups, and `verify`/`status` show the state.

Full documentation, safety notes and the privilege model:
<https://github.com/ejlevin1/uni-plat-kit#readme>. MIT licensed.
