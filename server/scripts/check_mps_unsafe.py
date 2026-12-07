#!/usr/bin/env python3
"""Refuse ``.norm(..., dtype=...)`` calls in training, AI and dev code.

``Tensor.norm(dtype=...)`` and ``torch.norm(x, dtype=...)`` raise ``dtype argument is not supported
in frobenius norm`` on MPS for every tensor shape, while the same call passes on CPU, so CPU tests
cannot catch it.  ``torch.linalg.vector_norm(x, dtype=...)`` computes the same L2 norm on both
devices.  The check parses every ``*.py`` file under ``ROOTS`` and reports each ``.norm(`` call that
passes a ``dtype`` keyword, multi-line calls included.

Usage: ``check_mps_unsafe.py [--repo DIR] [PATH ...]``; with no PATH it scans ``ROOTS``.  Exit 1
lists every refused call as ``path:line: mps-unsafe-norm: ...``; exit 2 means a file did not parse.
"""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

ROOTS = ("server/shengji/train", "server/shengji/ai", "dev")
FIX = "use torch.linalg.vector_norm(x, dtype=...): Tensor.norm(dtype=) raises on MPS"


def norm_dtype_lines(source: str, filename: str) -> list[int]:
    """Line numbers of ``<expr>.norm(...)`` calls that pass ``dtype=``."""
    tree = ast.parse(source, filename=filename)
    return sorted(
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "norm"
        and any(kw.arg == "dtype" for kw in node.keywords)
    )


def python_files(repo: Path, paths: list[str]) -> list[Path]:
    targets = [repo / p for p in (paths or ROOTS)]
    files: list[Path] = []
    for t in targets:
        if t.is_file():
            files.append(t)
        elif t.is_dir():
            files.extend(p for p in sorted(t.rglob("*.py")) if "__pycache__" not in p.parts)
    return files


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Refuse .norm(..., dtype=...) calls in training, AI and dev code.")
    ap.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[2])
    ap.add_argument("paths", nargs="*")
    args = ap.parse_args(argv)
    repo: Path = args.repo
    found: list[str] = []
    for f in python_files(repo, args.paths):
        rel = f.relative_to(repo) if f.is_relative_to(repo) else f
        try:
            lines = norm_dtype_lines(f.read_text(encoding="utf-8"), str(rel))
        except (SyntaxError, UnicodeDecodeError) as e:
            print(f"{rel}: cannot parse: {e}", file=sys.stderr)
            return 2
        found += [f"{rel}:{n}: mps-unsafe-norm: {FIX}" for n in lines]
    for line in found:
        print(line)
    if found:
        print(f"{len(found)} MPS-unsafe .norm(dtype=) call(s)", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
