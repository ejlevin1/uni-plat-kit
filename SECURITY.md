# Security policy

Please report vulnerabilities privately through GitHub:
**Security → Report a vulnerability** on this repository (private vulnerability reporting).
Do not open a public issue for security problems.

Only the latest release of each package (uni-plat-kit-core, uni-plat-kit-testing, uni-plat-kit) is
supported while the project is pre-1.0.

The `uni-plat-kit` CLI runs some commands as root (`volume move`, `volume undo`). Reports about privilege
handling — anything that lets a non-root user, a crafted path or an environment variable make
the tool act as root on something it should not — are especially welcome. The privilege model
lives in `uni-plat-kit-core` (`uni_plat_kit_core.privilege`) and applies to every tool built on it.
