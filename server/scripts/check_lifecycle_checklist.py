#!/usr/bin/env python3
"""Hold ``docs/dev/LIFECYCLE_CHECKLIST.md`` to the test suite, and lifecycle PRs to it.

Names: every backticked name the checklist cites must still exist, so a
renamed or deleted test cannot leave the checklist pointing at nothing.

* ``test_<name>.py`` and ``path/to/file.ext`` must exist (a bare
  ``test_*.py`` resolves under ``server/tests/``; a path under ``web/`` or
  ``e2e/`` resolves under the repository or ``web/``).
* ``test_<name>`` must be a ``def``/``async def`` in a ``server/tests``
  module; when the bullet that cites it also cites ``.py`` modules, in one
  of those.
* ``_<helper>`` must be defined (function, class or assignment) in a
  ``server/tests`` module, under the same bullet rule.
* Any other plain identifier (``Clock``, ``seatedAt3``) must occur in a file
  the bullet cites, or anywhere under ``server/tests`` and ``web/`` when it
  cites none.  Code snippets and globs are not checked.

Walk (``--base``): a branch that modifies a server room, table or Nearby
module (``LIFECYCLE_PATHS``) names the checklist in the PR body
(``--body-env``) or a commit message: a line starting with ``Lifecycle``
(any case, after markdown marks) or any mention of ``LIFECYCLE_CHECKLIST``.
``Lifecycle: none, <reason>`` answers a change that crosses no transition.

Usage: ``check_lifecycle_checklist.py [--repo DIR] [--base REF --body-env NAME]``;
exit 1 lists each problem.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

CHECKLIST = "docs/dev/LIFECYCLE_CHECKLIST.md"
LIFECYCLE_PATHS = (
    "server/shengji/api/server.py",
    "server/shengji/api/matchmaking.py",
    "server/shengji/api/ranked_bots.py",
    "server/shengji/api/spectate.py",
    "server/shengji/api/tables.py",
    "web/src/offline/server/nearby/",
)
WALK = re.compile(r"^[ \t>#*_-]*lifecycle\b|LIFECYCLE_CHECKLIST", re.IGNORECASE | re.MULTILINE)
TICK = re.compile(r"`([^`]+)`")
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
FILE = re.compile(r"[\w./-]+\.(?:py|ts|tsx|mjs|swift)")


def bullets(text: str) -> list[str]:
    """Each list item with its continuation lines; prose paragraphs are skipped."""
    items: list[str] = []
    open_item = False
    for line in text.splitlines():
        if line.startswith("- "):
            items.append(line)
            open_item = True
        elif open_item and line.startswith("  ") and line.strip():
            items[-1] += "\n" + line
        else:
            open_item = False
    return items


def _resolve(repo: Path, name: str) -> Path | None:
    candidates = [repo / name, repo / "server" / "tests" / name, repo / "web" / name]
    return next((p for p in candidates if p.is_file()), None)


def _defines(source: str, name: str) -> bool:
    pattern = rf"^\s*(?:async\s+def|def|class)\s+{re.escape(name)}\b|^\s*{re.escape(name)}\s*[:=]"
    return re.search(pattern, source, re.MULTILINE) is not None


def _corpus(repo: Path) -> list[Path]:
    roots = [repo / "server" / "tests", repo / "web" / "src", repo / "web" / "e2e", repo / "web" / "ios"]
    exts = {".py", ".ts", ".tsx", ".mjs", ".swift"}
    return [p for r in roots if r.is_dir() for p in r.rglob("*") if p.suffix in exts and "node_modules" not in p.parts]


def check_names(repo: Path) -> list[str]:
    text = (repo / CHECKLIST).read_text()
    test_modules = sorted((repo / "server" / "tests").rglob("*.py"))
    corpus: list[Path] | None = None
    problems: list[str] = []
    for item in bullets(text):
        cited = [t.strip() for t in TICK.findall(item)]
        files = [t for t in cited if FILE.fullmatch(t)]
        resolved: list[Path] = []
        for f in files:
            path = _resolve(repo, f)
            if path is None:
                problems.append(f"{f}: no such file")
            else:
                resolved.append(path)
        py = [p for p in resolved if p.suffix == ".py"] or test_modules
        for name in cited:
            if name in files or not IDENT.fullmatch(name):
                continue
            if name.startswith(("test_", "_")):
                if not any(_defines(p.read_text(), name) for p in py):
                    where = ", ".join(p.name for p in py) if py is not test_modules else "server/tests"
                    problems.append(f"{name}: not defined in {where}")
            else:
                if corpus is None:
                    corpus = _corpus(repo)
                pool = resolved or corpus
                if not any(re.search(rf"\b{re.escape(name)}\b", p.read_text(errors="replace")) for p in pool):
                    problems.append(f"{name}: not found in {', '.join(p.name for p in resolved) or 'the tests'}")
    return problems


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def check_walk(repo: Path, base: str, body: str) -> list[str]:
    """The lifecycle modules a branch modifies without naming the checklist; empty when answered."""
    merge_base = _git(repo, "merge-base", base, "HEAD").strip()
    touched = _git(repo, "diff", "--name-only", "--no-renames", f"{merge_base}...HEAD").split()
    hits = sorted(p for p in touched if p.startswith(LIFECYCLE_PATHS) and ".test." not in p)
    if not hits or WALK.search(body) or WALK.search(_git(repo, "log", "--format=%B", f"{merge_base}..HEAD")):
        return []
    return [f"{p}: modified without a lifecycle checklist walk" for p in hits]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[2], help="repository root")
    parser.add_argument("--base", default="", help="also check the branch against this ref for a checklist walk")
    parser.add_argument("--body-env", default="", help="environment variable holding the PR body")
    args = parser.parse_args(argv)
    problems = check_names(args.repo)
    if args.base:
        body = os.environ.get(args.body_env, "") if args.body_env else ""
        try:
            walk = check_walk(args.repo, args.base, body)
        except subprocess.CalledProcessError as exc:
            print(f"check_lifecycle_checklist: git failed: {exc.stderr.strip()}", file=sys.stderr)
            return 2
        if walk:
            problems += walk
            problems.append(
                f"Walk {CHECKLIST} in the PR body or a commit message: a line 'Lifecycle: <items touched>'"
                " or 'Lifecycle: none, <reason>'."
            )
    for p in problems:
        print(p)
    if problems:
        return 1
    print(f"check_lifecycle_checklist: {CHECKLIST} names exist" + ("; walk present or not needed" if args.base else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
