#!/usr/bin/env python3
"""Check the versions and internal dependency pins of the workspace packages. Stdlib only.

Usage:
    check_versions.py                 check everything (CI, pre-commit)
    check_versions.py --fix           rewrite internal pins that no longer admit the current version
    check_versions.py --tag <tag>     validate a release tag; print path=, package=, dist=, version= lines

Checks:
  1. every directory under packages/ is a release-please package (release-please-config.json),
     with component == project name;
  2. each package's ``__version__`` (src/<import name>/__init__.py, the only place a version is
     written, bumped by release-please) is strict semver and equals .release-please-manifest.json;
  3. every dependency on another workspace package is a range ``>=X.Y[.Z],<A.B`` that admits
     that package's current version (``--fix`` rewrites it to the compatible range of the
     current release line: ``>=0.3,<0.4`` while 0.x, ``>=1.2,<2`` from 1.0).

Exit codes: 0 ok, 1 problems found, 2 usage error.
"""

from __future__ import annotations

import json
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEMVER = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
TAG = re.compile(r"^(?P<package>[a-z0-9]+(?:-[a-z0-9]+)*)-v(?P<version>[0-9]+\.[0-9]+\.[0-9]+)$")
VERSION_LINE = re.compile(r"""^__version__ = ["'](?P<v>[^"']+)["']$""", re.M)
REQ = re.compile(r"^\s*(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)\s*(?P<spec>[^;]*?)\s*(?:;.*)?$")
CLAUSE = re.compile(r"^\s*(?P<op>>=|<=|==|!=|~=|>|<)\s*(?P<v>[0-9][0-9.]*)\s*$")


@dataclass(frozen=True)
class Package:
    path: str  # packages/<dir>, relative to the root
    name: str  # distribution name, e.g. uni-plat-kit-core
    import_name: str
    version: str
    dependencies: tuple[str, ...]

    @property
    def dist(self) -> str:
        """File-name form of the distribution name (sdist/wheel prefix)."""
        return self.name.replace("-", "_")


def _vt(v: str) -> tuple[int, ...]:
    parts = [int(p) for p in v.split(".")]
    return tuple(parts + [0] * (3 - len(parts)))


def admits(spec: str, version: str) -> bool:
    """Does the PEP 440-style ``spec`` (comma-separated simple clauses) admit ``version``?"""
    v = _vt(version)
    for clause in filter(None, (c.strip() for c in spec.split(","))):
        m = CLAUSE.match(clause)
        if not m:
            return False
        op, w = m["op"], _vt(m["v"])
        ok = {
            ">=": v >= w,
            "<=": v <= w,
            ">": v > w,
            "<": v < w,
            "==": v == w,
            "!=": v != w,
            "~=": v >= w and v[: len(m["v"].split(".")) - 1] == w[: len(m["v"].split(".")) - 1],
        }[op]
        if not ok:
            return False
    return True


def compatible_range(version: str) -> str:
    """The range of ``version``'s release line: ``>=0.3,<0.4`` while 0.x, ``>=1.2,<2`` from 1.0."""
    major, minor, _ = _vt(version)
    upper = f"0.{minor + 1}" if major == 0 else str(major + 1)
    return f">={major}.{minor},<{upper}"


def load(root: Path = ROOT) -> tuple[list[Package], dict[str, object], dict[str, str], list[str]]:
    problems: list[str] = []
    config = json.loads((root / "release-please-config.json").read_text())
    manifest: dict[str, str] = json.loads((root / ".release-please-manifest.json").read_text())
    packages: list[Package] = []
    for pdir in sorted(p for p in (root / "packages").iterdir() if (p / "pyproject.toml").is_file()):
        rel = pdir.relative_to(root).as_posix()
        project = tomllib.loads((pdir / "pyproject.toml").read_text())["project"]
        name = project["name"]
        import_name = name.replace("-", "_")
        init = pdir / "src" / import_name / "__init__.py"
        m = VERSION_LINE.search(init.read_text()) if init.is_file() else None
        if m is None:
            problems.append(f'{rel}: no __version__ = "X.Y.Z" line in {init.relative_to(root)}')
            continue
        packages.append(Package(rel, name, import_name, m["v"], tuple(project.get("dependencies", []))))
    return packages, config, manifest, problems


def check(root: Path = ROOT, *, fix: bool = False) -> list[str]:
    packages, config, manifest, problems = load(root)
    cfg_packages = config.get("packages", {})
    assert isinstance(cfg_packages, dict)
    by_name = {p.name: p for p in packages}
    for p in packages:
        entry = cfg_packages.get(p.path)
        if not isinstance(entry, dict):
            problems.append(f"{p.path}: missing from release-please-config.json packages")
        elif entry.get("component") != p.name or entry.get("package-name", p.name) != p.name:
            problems.append(f"{p.path}: release-please component/package-name must be {p.name!r}")
        if not SEMVER.match(p.version):
            problems.append(f"{p.path}: __version__ {p.version!r} is not strict X.Y.Z")
        if manifest.get(p.path) != p.version:
            problems.append(
                f"{p.path}: __version__ {p.version} != .release-please-manifest.json {manifest.get(p.path)} "
                "(versions are bumped only by release-please; never edit one by hand)"
            )
    for extra in sorted(set(cfg_packages) - {p.path for p in packages}):
        problems.append(f"release-please-config.json names {extra!r}, which is not a workspace package")
    for p in packages:
        pyproject = root / p.path / "pyproject.toml"
        text = pyproject.read_text()
        for req in p.dependencies:
            m = REQ.match(req)
            if not m or m["name"].lower() not in by_name:
                continue
            dep = by_name[m["name"].lower()]
            spec = m["spec"].replace(" ", "")
            bounded = any(c.startswith(">=") for c in spec.split(",")) and any(
                c.startswith("<") for c in spec.split(",")
            )
            if bounded and admits(spec, dep.version):
                continue
            wanted = compatible_range(dep.version)
            if fix:
                text = text.replace(f'"{req}"', f'"{dep.name}{wanted}"', 1)
                print(f"{p.path}: {req!r} -> '{dep.name}{wanted}'")
            else:
                problems.append(
                    f"{p.path}: dependency {req!r} must be a range >=X.Y,<A.B admitting {dep.name} {dep.version}; "
                    f"use '{dep.name}{wanted}' (scripts/check_versions.py --fix)"
                )
        if fix:
            pyproject.write_text(text)
    return problems


def resolve_tag(tag: str, root: Path = ROOT) -> Package:
    """The package a release tag ``<package>-vX.Y.Z`` names; raises ValueError if invalid."""
    m = TAG.match(tag)
    if not m or not SEMVER.match(m["version"]):
        raise ValueError(f"tag {tag!r} is not <package>-vMAJOR.MINOR.PATCH (strict semver, no leading zeros)")
    packages, _, _, problems = load(root)
    if problems:
        raise ValueError("; ".join(problems))
    for p in packages:
        if p.name == m["package"]:
            if p.version != m["version"]:
                raise ValueError(f"tag {tag} != {p.name} __version__ {p.version} at this commit")
            return p
    raise ValueError(f"tag {tag!r} names no workspace package ({', '.join(p.name for p in packages)})")


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["--tag"] and len(args) == 2:
        try:
            p = resolve_tag(args[1])
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(f"path={p.path}\npackage={p.name}\ndist={p.dist}\nversion={p.version}")
        return 0
    if args not in ([], ["--fix"]):
        print("usage: check_versions.py [--fix | --tag <package>-vX.Y.Z]", file=sys.stderr)
        return 2
    problems = check(fix=args == ["--fix"])
    for problem in problems:
        print(f"versions: {problem}", file=sys.stderr)
    if problems:
        return 1
    print("versions: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
