#!/usr/bin/env python3
"""Check built distributions. Stdlib only.

Usage:
    check_dist.py DIST_DIR                      all workspace packages must be there (CI)
    check_dist.py DIST_DIR --package NAME       exactly that package and nothing else (release)

For each package: exactly one ``<dist>-<version>.tar.gz`` and one pure
``<dist>-<version>-py3-none-any.whl``, where version is the package's ``__version__`` (a dev or
dirty build has another name and fails); the wheel holds only its own import package plus
``.dist-info``, ships ``py.typed``, the CLI wheel has both console scripts and the testing wheel
has its ``pytest11`` entry point.
"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_versions import Package, load  # noqa: E402

ENTRY_POINTS = {
    "uni-plat-kit": ["[console_scripts]", "uni-plat-kit = uni_plat_kit.cli:main", "upk = uni_plat_kit.cli:main"],
    "uni-plat-kit-testing": ["[pytest11]", "uni_plat_kit_testing = uni_plat_kit_testing.plugin"],
}


def check_package(dist: Path, p: Package) -> list[str]:
    problems: list[str] = []
    sdist = dist / f"{p.dist}-{p.version}.tar.gz"
    wheel = dist / f"{p.dist}-{p.version}-py3-none-any.whl"
    for f in (sdist, wheel):
        if not f.is_file():
            problems.append(f"missing {f.name} (built version must equal __version__ {p.version})")
    if not wheel.is_file():
        return problems
    with zipfile.ZipFile(wheel) as zf:
        names = zf.namelist()
        top = {n.split("/")[0] for n in names}
        info = f"{p.dist}-{p.version}.dist-info"
        extra = sorted(top - {p.import_name, info})
        if extra:
            problems.append(f"{wheel.name}: unexpected top-level entries {extra}")
        if f"{p.import_name}/py.typed" not in names:
            problems.append(f"{wheel.name}: no py.typed")
        eps = zf.read(f"{info}/entry_points.txt").decode() if f"{info}/entry_points.txt" in names else ""
        for line in ENTRY_POINTS.get(p.name, []):
            if line not in eps:
                problems.append(f"{wheel.name}: entry_points.txt lacks {line!r}")
    return problems


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) not in (1, 3) or (len(args) == 3 and args[1] != "--package"):
        print("usage: check_dist.py DIST_DIR [--package NAME]", file=sys.stderr)
        return 2
    dist = Path(args[0])
    packages, _, _, problems = load()
    if len(args) == 3:
        packages = [p for p in packages if p.name == args[2]]
        if not packages:
            problems.append(f"no workspace package {args[2]!r}")
    expected: set[str] = set()
    for p in packages:
        problems += check_package(dist, p)
        expected |= {f"{p.dist}-{p.version}.tar.gz", f"{p.dist}-{p.version}-py3-none-any.whl"}
    unexpected = sorted(f.name for f in dist.iterdir() if f.name not in expected and not f.name.startswith("."))
    if unexpected:
        problems.append(f"unexpected files in {dist}: {unexpected}")
    for problem in problems:
        print(f"dist: {problem}", file=sys.stderr)
    if problems:
        return 1
    print(f"dist: ok ({', '.join(sorted(expected))})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
