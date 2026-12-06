#!/usr/bin/env python3
"""Lint debt may fall and never rise.

``ruff.toml`` and ``web/.oxlintrc.json`` select rules the existing code does not
yet meet.  This check counts every finding per area and rule, and refuses:

* a count above the one recorded in ``lint_baseline.json``;
* with ``--base REF``: a recorded count above the one ``REF`` records, and any
  finding or over-long file among the files the branch adds (new code meets
  every rule from its first commit).

``LINES`` is one more rule: the total length of an area's files longer than
`MAX_FILE_LINES`, so a long file can shrink or split and never grow.

Usage: ``check_lint_ratchet.py [--tool ruff|oxlint] [--base REF] [--update]``.
``--tool ruff`` (the default) measures the Python areas and ``--tool oxlint``
measures ``web/src`` (run it where ``web/node_modules`` is installed); each
leaves the other tool's recorded counts alone.  ``--update`` rewrites the
measured areas of the baseline.  Exit 1 lists every refusal as
``area rule: measured > allowed``.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BASELINE = "lint_baseline.json"
AREAS = {
    "ruff": ("server/shengji", "server/scripts", "server/tests", "dev", "tools", "docs"),
    "oxlint": ("web/src",),
}
MAX_FILE_LINES = 800
LINES = "LINES"

type Counts = dict[str, dict[str, int]]


def _run(command: list[str], cwd: Path) -> str:
    """The command's stdout; linters exit nonzero when they report findings."""
    return subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=False).stdout


def _area(path: str, areas: tuple[str, ...]) -> str | None:
    return next((area for area in areas if path.startswith(area + "/")), None)


def ruff_findings(repo: Path) -> list[tuple[str, str]]:
    """``(repository-relative path, rule)`` for every ruff finding."""
    out = _run(["ruff", "check", "--output-format", "json", "--no-cache", *AREAS["ruff"]], repo)
    return [(str(Path(row["filename"]).relative_to(repo)), row["code"] or "syntax")
            for row in json.loads(out or "[]")]


def oxlint_findings(repo: Path) -> list[tuple[str, str]]:
    """``(repository-relative path, rule)`` for every oxlint finding under ``web/src``."""
    out = _run(["npx", "--no-install", "oxlint", "-f", "json"], repo / "web")
    return [(f"web/{row['filename']}", row["code"])
            for row in json.loads(out or "{}").get("diagnostics", [])]


def long_files(repo: Path, areas: tuple[str, ...]) -> dict[str, int]:
    """Path -> line count, for tracked source files longer than `MAX_FILE_LINES`."""
    tracked = _run(["git", "ls-files", "--", *areas], repo).splitlines()
    sizes: dict[str, int] = {}
    for path in tracked:
        if path.endswith((".py", ".ts", ".tsx")):
            lines = len((repo / path).read_bytes().splitlines())
            if lines > MAX_FILE_LINES:
                sizes[path] = lines
    return sizes


def measure(findings: list[tuple[str, str]], sizes: dict[str, int],
            areas: tuple[str, ...]) -> Counts:
    counts: dict[str, Counter[str]] = {area: Counter() for area in areas}
    for path, rule in findings:
        area = _area(path, areas)
        if area is not None:
            counts[area][rule] += 1
    for path, lines in sizes.items():
        area = _area(path, areas)
        if area is not None:
            counts[area][LINES] += lines
    return {area: dict(sorted(rules.items())) for area, rules in counts.items()}


def increases(measured: Counts, allowed: Counts, what: str) -> list[str]:
    """One line per area and rule whose ``measured`` count exceeds its ``allowed`` one."""
    return [f"{area} {rule}: {what} {count} > {allowed.get(area, {}).get(rule, 0)}"
            for area, rules in sorted(measured.items())
            for rule, count in sorted(rules.items())
            if count > allowed.get(area, {}).get(rule, 0)]


def added_files(repo: Path, base: str) -> set[str]:
    out = _run(["git", "diff", "--name-only", "--diff-filter=A", f"{base}...HEAD"], repo)
    return set(out.splitlines())


def raised_records(repo: Path, base: str, recorded: Counts) -> list[str]:
    """One line per recorded count above the one ``base`` records."""
    shown = subprocess.run(["git", "show", f"{base}:{BASELINE}"], cwd=repo,
                           capture_output=True, text=True, check=False)
    return increases(recorded, json.loads(shown.stdout), "recorded") if shown.returncode == 0 else []


def new_file_refusals(added: set[str], findings: list[tuple[str, str]],
                      sizes: dict[str, int]) -> list[str]:
    """One line per finding in, and per over-long file among, the ``added`` files."""
    return ([f"{file} {rule}: a new file meets every rule"
             for file, rule in sorted(findings) if file in added]
            + [f"{file} {LINES}: a new file has at most {MAX_FILE_LINES} lines, not {lines}"
               for file, lines in sorted(sizes.items()) if file in added])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tool", choices=sorted(AREAS), default="ruff")
    parser.add_argument("--base")
    parser.add_argument("--update", action="store_true")
    parser.add_argument("--repo", type=Path, default=REPO)
    args = parser.parse_args(argv)
    repo: Path = args.repo.resolve()
    path = repo / BASELINE
    recorded: Counts = json.loads(path.read_text()) if path.exists() else {}

    areas = AREAS[args.tool]
    findings = ruff_findings(repo) if args.tool == "ruff" else oxlint_findings(repo)
    sizes = long_files(repo, areas)
    measured = measure(findings, sizes, areas)
    if args.update:
        path.write_text(json.dumps(recorded | measured, indent=1, sort_keys=True) + "\n")
        print(f"wrote {BASELINE}")
        return 0

    problems = increases(measured, recorded, "measured")
    if args.base:
        problems += raised_records(repo, args.base, recorded)
        problems += new_file_refusals(added_files(repo, args.base), findings, sizes)
    for problem in problems:
        print(problem)
    if problems:
        print(f"\n{len(problems)} refusal(s). Fix the findings; after a reduction run "
              f"`python3 server/scripts/check_lint_ratchet.py --tool {args.tool} --update` to record it.")
        return 1
    slack = sum(recorded.get(area, {}).get(rule, 0) - count
                for area, rules in measured.items() for rule, count in rules.items())
    print(f"lint ratchet holds ({slack} finding(s) below the baseline)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
