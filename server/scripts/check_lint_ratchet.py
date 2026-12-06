#!/usr/bin/env python3
"""Lint debt may fall and never rise.

``ruff.toml``, ``web/.oxlintrc.json`` and ``[tool.basedpyright]`` in
``server/pyproject.toml`` select rules the existing code does not yet meet.  This
check counts every finding per area and rule, and refuses:

* a count above the one recorded in ``lint_baseline.json``;
* with ``--base REF``: a recorded count above the one ``REF`` records, and any
  finding or over-long file among the files the branch adds (new code meets
  every rule from its first commit).

``LINES`` is one more rule: the total length of an area's files longer than
`MAX_FILE_LINES`, so a long file can shrink or split and never grow.

Usage: ``check_lint_ratchet.py [--tool ruff|oxlint|basedpyright] [--base REF] [--update]``.
``--tool ruff`` (the default) measures the Python areas, ``--tool oxlint``
measures ``web/src`` (run it where ``web/node_modules`` is installed) and
``--tool basedpyright`` type-checks ``server/shengji`` and ``server/scripts``
against the dev environment in ``server/.venv`` (``uv sync --group dev``),
recording its errors under ``types:<area>``; each tool leaves the others'
recorded counts alone.  ``--update`` rewrites the
measured areas of the baseline.  Exit 1 lists every refusal as
``area rule: measured > allowed``.  Exit 2 means the measurement itself failed
(a tool or Git command exited with an error or printed no valid JSON); nothing
is checked and the baseline is not written.

Limits, kept on purpose:

* ``LINES`` is one budget per area, so one long file may grow by as many lines as
  another long file in the same area shrinks.
* Without ``--base`` (the web step, whose checkout is shallow) only the area
  budgets apply; the new-file rule needs the base to know which files are new.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any, cast

REPO = Path(__file__).resolve().parents[2]
BASELINE = "lint_baseline.json"
AREAS = {
    "ruff": ("server/shengji", "server/scripts", "server/tests", "dev", "tools", "docs"),
    "oxlint": ("web/src",),
    "basedpyright": ("server/shengji", "server/scripts"),
}
#: a tool whose areas another tool also measures records them under its own key
KEY_PREFIX = {"basedpyright": "types:"}
#: the tools that also own the ``LINES`` budget of their areas
SIZED = ("ruff", "oxlint")
MAX_FILE_LINES = 800
LINES = "LINES"

type Counts = dict[str, dict[str, int]]


class MeasurementError(RuntimeError):
    """A tool or Git command failed, so no count it produced can be trusted."""


def _run(command: list[str], cwd: Path, ok: tuple[int, ...] = (0,)) -> str:
    """The command's stdout; any exit status outside ``ok`` is a `MeasurementError`."""
    try:
        result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=False)
    except OSError as error:
        raise MeasurementError(f"{command[0]}: {error}") from error
    if result.returncode not in ok:
        raise MeasurementError(f"{' '.join(command)} exited {result.returncode}: "
                               f"{result.stderr.strip()[-2000:]}")
    return result.stdout


def _linter_json(command: list[str], cwd: Path) -> Any:  # noqa: ANN401 - parsed JSON
    """Parsed stdout of a linter, which exits 1 when it reports findings."""
    out = _run(command, cwd, ok=(0, 1))
    try:
        return json.loads(out)
    except json.JSONDecodeError as error:
        raise MeasurementError(f"{command[0]} printed no valid JSON: {error}") from error


def _area(path: str, areas: tuple[str, ...]) -> str | None:
    return next((area for area in areas if path.startswith(area + "/")), None)


def ruff_findings(repo: Path) -> list[tuple[str, str]]:
    """``(repository-relative path, rule)`` for every ruff finding."""
    rows = _linter_json(["ruff", "check", "--output-format", "json", "--no-cache",
                         *AREAS["ruff"]], repo)
    if not isinstance(rows, list):
        raise MeasurementError("ruff printed JSON that is not a list of findings")
    return [(str(Path(row["filename"]).relative_to(repo)), row["code"] or "syntax")
            for row in cast("list[Any]", rows)]


def oxlint_findings(repo: Path) -> list[tuple[str, str]]:
    """``(repository-relative path, rule)`` for every oxlint finding under ``web/src``."""
    report = _linter_json(["npx", "--no-install", "oxlint", "-f", "json"], repo / "web")
    diagnostics: Any = (cast("dict[str, Any]", report).get("diagnostics")
                        if isinstance(report, dict) else None)
    if not isinstance(diagnostics, list):
        raise MeasurementError("oxlint printed JSON without a diagnostics list")
    return [(f"web/{row['filename']}", row["code"]) for row in cast("list[Any]", diagnostics)]


def basedpyright_findings(repo: Path) -> list[tuple[str, str]]:
    """``(repository-relative path, rule)`` for every basedpyright error."""
    python = repo / "server" / ".venv" / "bin" / "python"
    if not python.exists():
        raise MeasurementError(f"no {python}: run `uv sync --frozen --group dev` in server/")
    # the areas are named on the command line, so the config's include list cannot drop
    # one, and every tracked file in them must be analysed
    expected = sum(path.endswith(".py") for path in
                   _run(["git", "ls-files", "--", *AREAS["basedpyright"]], repo).splitlines())
    report = _linter_json(["basedpyright", "--outputjson", "--project", "server",
                           "--pythonpath", str(python), *AREAS["basedpyright"]], repo)
    fields: dict[str, Any] = cast("dict[str, Any]", report) if isinstance(report, dict) else {}
    diagnostics: Any = fields.get("generalDiagnostics")
    summary: Any = fields.get("summary")
    if not isinstance(diagnostics, list) or not isinstance(summary, dict):
        raise MeasurementError("basedpyright printed JSON without generalDiagnostics and summary")
    analyzed: Any = cast("dict[str, Any]", summary).get("filesAnalyzed")
    reported: Any = cast("dict[str, Any]", summary).get("errorCount")
    errors = [(str(Path(row["file"]).relative_to(repo)), row.get("rule") or "error")
              for row in cast("list[Any]", diagnostics) if row["severity"] == "error"]
    # a misspelled or missing root analyses fewer files and still exits 0
    if not isinstance(analyzed, int) or analyzed < 1 or analyzed != expected:
        raise MeasurementError(f"basedpyright analysed {analyzed!r} files, "
                               f"not the {expected} tracked in {AREAS['basedpyright']}")
    if reported != len(errors):
        raise MeasurementError(f"basedpyright's summary counts {reported!r} errors, "
                               f"its diagnostics {len(errors)}")
    return errors


def findings_of(tool: str, repo: Path) -> list[tuple[str, str]]:
    match tool:
        case "ruff":
            return ruff_findings(repo)
        case "oxlint":
            return oxlint_findings(repo)
        case "basedpyright":
            return basedpyright_findings(repo)
        case _:
            raise ValueError(f"unknown tool {tool!r}")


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
    """One line per recorded count above the one ``base`` records.

    A base that resolves but has no baseline is the commit before the ratchet
    existed; any recorded count is then the first one.  Likewise for an area the
    base's baseline does not have.
    """
    commit = _run(["git", "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}"], repo).strip()
    if not _run(["git", "ls-tree", "--name-only", commit, "--", BASELINE], repo).strip():
        print(f"{base} records no {BASELINE}; this branch sets the first baseline")
        return []
    base_counts: Counts = json.loads(_run(["git", "show", f"{commit}:{BASELINE}"], repo))
    # an area the base never recorded (a tool added to `AREAS`) starts here
    for area in sorted(set(recorded) - set(base_counts)):
        print(f"{base} records no {area}; this branch sets its first counts")
    return increases({area: rules for area, rules in recorded.items() if area in base_counts},
                     base_counts, "recorded")


def new_file_refusals(added: set[str], findings: list[tuple[str, str]],
                      sizes: dict[str, int]) -> list[str]:
    """One line per finding in, and per over-long file among, the ``added`` files."""
    return ([f"{file} {rule}: a new file meets every rule"
             for file, rule in sorted(findings) if file in added]
            + [f"{file} {LINES}: a new file has at most {MAX_FILE_LINES} lines, not {lines}"
               for file, lines in sorted(sizes.items()) if file in added])


def _check(repo: Path, recorded: Counts, *, tool: str, base: str | None,
           update: bool) -> list[str] | None:
    """Refusals, or ``None`` when the ratchet holds or ``update`` wrote the baseline.

    Every measurement completes before the baseline is written.
    """
    areas = AREAS[tool]
    findings = findings_of(tool, repo)
    sizes = long_files(repo, areas) if tool in SIZED else {}
    prefix = KEY_PREFIX.get(tool, "")
    measured = {prefix + area: rules for area, rules in measure(findings, sizes, areas).items()}
    if update:
        (repo / BASELINE).write_text(json.dumps(recorded | measured, indent=1, sort_keys=True)
                                     + "\n")
        print(f"wrote {BASELINE}")
        return None
    problems = increases(measured, recorded, "measured")
    if base:
        problems += raised_records(repo, base, recorded)
        problems += new_file_refusals(added_files(repo, base), findings, sizes)
    if problems:
        return problems
    slack = sum(recorded.get(area, {}).get(rule, 0) - count
                for area, rules in measured.items() for rule, count in rules.items())
    print(f"lint ratchet holds ({slack} finding(s) below the baseline)")
    return None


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

    try:
        problems = _check(repo, recorded, tool=args.tool, base=args.base, update=args.update)
    except MeasurementError as error:
        print(f"measurement failed, nothing checked or written: {error}", file=sys.stderr)
        return 2
    if problems is None:
        return 0
    for problem in problems:
        print(problem)
    print(f"\n{len(problems)} refusal(s). Fix the findings; after a reduction run "
          f"`python3 server/scripts/check_lint_ratchet.py --tool {args.tool} --update` to record it.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
