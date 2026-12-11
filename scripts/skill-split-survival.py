#!/usr/bin/env python3
"""Check that a SKILL.md split moved text instead of dropping it.

Usage::

    scripts/skill-split-survival.py <skill dir> [<git ref>] [--root DIR]

Every non-blank line of ``<skill dir>/SKILL.md`` at ``<git ref>`` (default
``HEAD``: run it before committing the split) must appear in the working-tree
``SKILL.md`` or one of its ``references/*.md`` files, allowing the link
rewrites a move one directory deeper needs (``](../`` to ``](../../``,
``](references/x)`` to ``](x)``, and an in-page anchor ``](#a)`` to
``](../SKILL.md#a)`` when its heading stays in the spine). A link that moved
together with its heading keeps ``](#a)`` and matches unchanged. ``<skill dir>``
is relative to ``--root`` (default: the current directory, which must be
inside the git repository).

Prints each line that did not survive and a count. Exits 0 when every line
survived, 1 when any is missing, 2 on bad input. Stdlib only.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from collections import Counter
from pathlib import Path


def deepen(line: str) -> str:
    return line.replace("](../", "](../../").replace("](references/", "](")


def moved_forms(line: str) -> set[str]:
    """``line`` as it may read after moving into ``references/``.

    Each in-page anchor ``](#a)`` is judged on its own: it keeps ``](#a)`` when
    its heading moved along, or reads ``](../SKILL.md#a)`` when the heading
    stayed in the spine, so a line with two anchors may mix both.
    """
    parts = deepen(line).split("](#")
    forms = {parts[0]}
    for part in parts[1:]:
        forms = {f + sep + part for f in forms for sep in ("](#", "](../SKILL.md#")}
    return forms


def missing_lines(old: str, texts: list[str]) -> tuple[list[str], int]:
    """Lines of ``old`` with no copy left; each new line answers for one old line only."""
    pool = Counter(line for t in texts for line in t.split("\n"))
    lines = [line for line in old.split("\n") if line.strip()]
    missing = []
    for line in lines:
        match = next((f for f in [line, *sorted(moved_forms(line))] if pool[f] > 0), None)
        if match is None:
            missing.append(line)
        else:
            pool[match] -= 1
    return missing, len(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("skill", help="skill directory, relative to --root (e.g. skills/<name>)")
    ap.add_argument("ref", nargs="?", default="HEAD", help="git ref of the pre-split SKILL.md (default HEAD)")
    ap.add_argument("--root", type=Path, default=Path.cwd(), help="repository root (default: cwd)")
    a = ap.parse_args(argv)

    root = a.root.resolve()
    skill = Path(a.skill)
    new = root / skill / "SKILL.md"
    if not new.is_file():
        print(f"error: no SKILL.md at {new}", file=sys.stderr)
        return 2
    rel = (skill / "SKILL.md").as_posix()
    proc = subprocess.run(["git", "-C", str(root), "show", f"{a.ref}:{rel}"],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        print(f"error: git show {a.ref}:{rel} failed: {proc.stderr.strip()}", file=sys.stderr)
        return 2
    texts = [new.read_text(encoding="utf-8")]
    texts += [p.read_text(encoding="utf-8") for p in sorted((root / skill / "references").glob("*.md"))]
    missing, total = missing_lines(proc.stdout, texts)
    for line in missing:
        print("MISSING:", line[:160])
    print(f"{len(missing)} missing of {total} non-blank lines")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
