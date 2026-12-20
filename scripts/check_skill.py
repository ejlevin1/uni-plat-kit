#!/usr/bin/env python3
"""Check the in-repo coding-standards skill and the agent instruction files. Stdlib only.

Checks:
  - every .claude/skills/<dir>/SKILL.md starts with YAML frontmatter holding ``name`` (equal to
    <dir>, lowercase letters/digits/hyphens, <= 64 chars) and a non-empty ``description``
    (<= 1024 chars);
  - SKILL.md stays under 300 lines (detail belongs in references/);
  - every relative link in SKILL.md and its references resolves, and every file in references/
    is linked from SKILL.md;
  - AGENTS.md requires loading the skill, and CLAUDE.md imports AGENTS.md (@AGENTS.md).

Exit codes: 0 ok, 1 problems found.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL_NAME = "uni-plat-kit-dev"
NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
LINK_RE = re.compile(r"\]\((?!https?://|#|mailto:)([^)\s#]+)(?:#[^)]*)?\)")
MAX_LINES = 300


def parse_frontmatter(text: str) -> dict[str, str] | None:
    """The top-level ``key: value`` pairs of a leading ``---`` block (block scalars joined)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        return None
    fields: dict[str, str] = {}
    key: str | None = None
    for line in lines[1:end]:
        m = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if m:
            key, value = m.group(1), m.group(2).strip()
            fields[key] = "" if value in (">", ">-", "|", "|-") else value.strip("\"'")
        elif key is not None and line.startswith((" ", "\t")):
            fields[key] = (fields[key] + " " + line.strip()).strip()
    return fields


def check_skill(skill_dir: Path, root: Path = ROOT) -> list[str]:
    problems: list[str] = []
    skill_md = skill_dir / "SKILL.md"
    rel = skill_md.relative_to(root)
    if not skill_md.is_file():
        return [f"{rel}: missing"]
    text = skill_md.read_text(encoding="utf-8")
    fm = parse_frontmatter(text)
    if fm is None:
        return [f"{rel}: no YAML frontmatter (--- name/description ---) at the top"]
    name, desc = fm.get("name", ""), fm.get("description", "")
    if not name:
        problems.append(f"{rel}: frontmatter has no name")
    elif name != skill_dir.name or not NAME_RE.match(name) or len(name) > 64:
        problems.append(f"{rel}: name {name!r} must equal the directory name and be lowercase-hyphenated (<= 64)")
    if not desc:
        problems.append(f"{rel}: frontmatter has no description")
    elif len(desc) > 1024:
        problems.append(f"{rel}: description is {len(desc)} chars (max 1024)")
    if len(text.splitlines()) > MAX_LINES:
        problems.append(
            f"{rel}: {len(text.splitlines())} lines; keep it under {MAX_LINES} and move detail to references/"
        )
    linked: set[Path] = set()
    for md in [skill_md, *sorted((skill_dir / "references").glob("*.md"))]:
        for target in LINK_RE.findall(md.read_text(encoding="utf-8")):
            path = (md.parent / target).resolve()
            if md == skill_md:
                linked.add(path)
            if not path.exists():
                problems.append(f"{md.relative_to(root)}: link {target!r} does not exist")
    for ref in sorted((skill_dir / "references").glob("*")):
        if ref.resolve() not in linked:
            problems.append(f"{ref.relative_to(root)}: not linked from SKILL.md")
    return problems


def check(root: Path = ROOT) -> list[str]:
    problems: list[str] = []
    skills = sorted(p for p in (root / ".claude" / "skills").glob("*") if p.is_dir())
    if root / ".claude" / "skills" / SKILL_NAME not in skills:
        problems.append(f".claude/skills/{SKILL_NAME}: missing")
    for skill_dir in skills:
        problems += check_skill(skill_dir, root)
    agents = root / "AGENTS.md"
    if not agents.is_file() or f".claude/skills/{SKILL_NAME}/SKILL.md" not in agents.read_text(encoding="utf-8"):
        problems.append(f"AGENTS.md must exist and require loading .claude/skills/{SKILL_NAME}/SKILL.md")
    claude = root / "CLAUDE.md"
    if not claude.is_file() or not re.search(r"^@AGENTS\.md\s*$", claude.read_text(encoding="utf-8"), re.M):
        problems.append("CLAUDE.md must exist and import AGENTS.md with a line '@AGENTS.md'")
    return problems


def main() -> int:
    problems = check()
    for problem in problems:
        print(f"skill: {problem}", file=sys.stderr)
    if problems:
        return 1
    print("skill: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
