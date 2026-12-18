#!/usr/bin/env python3
"""Export the rules engine, its golden fixtures and the API facts to the public
Open Shengji repository.

The public repo holds a comment-free copy of exactly the modules a bot needs to
simulate a round and check a move: the engine (cards, combos, legal, round,
game), the legal-move enumerator, the seat view and the action schema. Each is
parsed, stripped of every docstring and bare string statement, given imports
inside the exported package and written back with ``ast.unparse``, so no
comment survives and the code is the server's own. The export refuses when a
kept name depends on a module outside the set, when the written code parses to
a tree other than the stripped one, or when the text matches a private pattern
(paths, people, hosts, unfinished-work markers, keys).

``open_fixtures`` writes the golden games the public parity test replays, and
``open_spec`` the generated blocks of ``SPEC.md``.

Usage: ``export_open_engine.py --out DIR [--check]``. ``--check`` writes
nothing and exits 1 when DIR differs from a fresh export.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

SERVER = Path(__file__).resolve().parents[1]
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

from scripts.open_fixtures import write_fixtures  # noqa: E402
from shengji.ladder.matchmaker import engine_digest  # noqa: E402
from scripts.open_spec import render_spec  # noqa: E402

PACKAGE_ROOT = SERVER / "shengji"
PACKAGE = "shengji_engine"
RUFF_VERSION = "0.17.6"
HEADER = "# Exported from the playshengji.com rules engine. MIT License; see LICENSE.\n"


@dataclass(frozen=True)
class Source:
    path: str
    names: tuple[str, ...] = ()


@dataclass(frozen=True)
class Export:
    dest: str
    sources: tuple[Source, ...]


VIEW_NAMES = ("SPEC_VERSION", "DEAL_CARDS", "PHASES", "LadderSeat", "Strikes", "TableLike", "_dealt", "_sort_codes",
              "_notice", "_round_block", "_decision", "seat_view")
EXPORTS = (
    Export("cards.py", (Source("engine/cards.py"),)),
    Export("combos.py", (Source("engine/combos.py"),)),
    Export("legal.py", (Source("engine/legal.py"),)),
    Export("round.py", (Source("engine/round.py"),)),
    Export("game.py", (Source("engine/game.py"),)),
    Export("declare_fast.py", (Source("engine/declare_fast.py"),)),
    Export("enumerate.py", (Source("harvest/legal.py"),)),
    Export("table_view.py", (Source("api/table_view.py"),)),
    Export("actions.py", (Source("ladder/actions.py"),)),
    Export("view.py", (Source("ladder/view.py", VIEW_NAMES),
                       Source("ai/refusal.py", ("_lead_matches", "throw_trick_index")))),
)
# server module -> exported module
MODULES = {f"shengji.{s.path[:-3].replace('/', '.')}": e.dest[:-3] for e in EXPORTS for s in e.sources}

FORBIDDEN = (
    r"/Users/", r"/home/", r"/root/", r"/data/", r"(?i)jerry", r"(?i)codex", r"(?i)claude", r"(?i)\bfable\b",
    r"\bTODO\b", r"\bFIXME\b", r"\bXXX\b", r"(?i)fly\.dev", r"(?i)fly\.io", r"(?i)darkbloom", r"(?i)\bmac ?mini\b",
    r"(?i)\bultra\b", r"osj_[A-Za-z0-9_-]{16,}", r"[\w.+-]+@[\w-]+\.[\w.]+", r"\b(?:\d{1,3}\.){3}\d{1,3}\b",
    r"(?i)\bshengji\.(?:ai|rl|train|eval|harvest|ladder|api)\b", r"(?i)secret",
)


class ExportError(RuntimeError):
    """The export cannot be made faithfully or safely."""


class _Strip(ast.NodeTransformer):
    """Drop every statement that is a bare string (docstrings included); a
    body left empty gets ``pass``."""

    def generic_visit(self, node: ast.AST) -> ast.AST:
        super().generic_visit(node)
        for name in ("body", "orelse", "finalbody"):
            stmts = getattr(node, name, None)
            if not isinstance(stmts, list) or not stmts or not isinstance(stmts[0], ast.stmt):
                continue
            kept = [s for s in stmts if not _is_string_stmt(s)]
            setattr(node, name, kept or ([ast.Pass()] if name == "body" else []))
        return node


def _is_string_stmt(stmt: ast.stmt) -> bool:
    return isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str)


def _defined(stmt: ast.stmt) -> set[str]:
    """Module-level names a statement binds."""
    if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return {stmt.name}
    targets: list[ast.expr] = []
    if isinstance(stmt, ast.Assign):
        targets = stmt.targets
    elif isinstance(stmt, (ast.AnnAssign, ast.AugAssign)):
        targets = [stmt.target]
    elif isinstance(stmt, ast.TypeAlias):
        targets = [stmt.name]
    return {n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name)}


def _used(nodes: list[ast.stmt]) -> set[str]:
    return {n.id for node in nodes for n in ast.walk(node) if isinstance(n, ast.Name)}


def _absolute(source: str, node: ast.ImportFrom) -> str:
    """The dotted module an import names, resolved from the source's package."""
    if not node.level:
        return node.module or ""
    parts = ["shengji", *source[:-3].split("/")][:-node.level]
    return ".".join([*parts, *([node.module] if node.module else [])])


ImportKey = tuple[int, str]


def _rewrite_import(source: str, node: ast.ImportFrom, *, used: set[str],
                    out: dict[ImportKey, dict[str, str | None]], dest: str) -> None:
    """Add the used names of one ``from`` import to ``out``, pointed inside
    the exported package; a used name from an unexported module refuses,
    and one the exported module itself defines needs no import."""
    module = _absolute(source, node)
    for alias in node.names:
        bound = alias.asname or alias.name
        if bound not in used or MODULES.get(module) == dest:
            continue
        if module in MODULES:
            out.setdefault((1, MODULES[module]), {})[alias.name] = alias.asname
        elif f"{module}.{alias.name}" in MODULES:
            dest = MODULES[f"{module}.{alias.name}"]
            out.setdefault((1, ""), {})[dest] = None if dest == bound else bound
        elif module.startswith("shengji"):
            raise ExportError(f"{source}: {bound} comes from {module}, which is not exported")
        else:
            out.setdefault((0, module), {})[alias.name] = alias.asname


def _plain_import(source: str, node: ast.Import, used: set[str]) -> dict[str, str | None]:
    """The used names of one plain import; a server module refuses."""
    out: dict[str, str | None] = {}
    for alias in node.names:
        if alias.name.startswith("shengji"):
            raise ExportError(f"{source}: imports {alias.name}, which is not exported")
        if (alias.asname or alias.name.split(".")[0]) in used:
            out[alias.name] = alias.asname
    return out


def _select(source: Source) -> tuple[list[ast.Import | ast.ImportFrom], list[ast.stmt]]:
    """(imports, body) of one source: every statement, or only the named
    definitions; a kept name using a dropped definition refuses."""
    tree = ast.parse((PACKAGE_ROOT / source.path).read_text())
    imports = [s for s in tree.body if isinstance(s, (ast.Import, ast.ImportFrom))]
    rest = [s for s in tree.body if not isinstance(s, (ast.Import, ast.ImportFrom)) and not _is_string_stmt(s)]
    if not source.names:
        return imports, rest
    body = [s for s in rest if _defined(s) & set(source.names)]
    missing = set(source.names) - {n for s in body for n in _defined(s)}
    if missing:
        raise ExportError(f"{source.path}: no definition of {sorted(missing)}")
    dropped = {n for s in rest for n in _defined(s)} - set(source.names)
    if _used(body) & dropped:
        raise ExportError(f"{source.path}: kept code uses {sorted(_used(body) & dropped)}, which is not kept")
    return imports, body


def _check_nested(source: str, body: list[ast.stmt]) -> None:
    """An import inside a function must already name its exported module."""
    for stmt in body:
        for node in ast.walk(stmt):
            if isinstance(node, ast.Import):
                raise ExportError(f"{source}: a nested plain import is not exported")
            if isinstance(node, ast.ImportFrom) and not (
                    node.level == 1 and MODULES.get(_absolute(source, node)) == node.module):
                raise ExportError(f"{source}: nested import of {_absolute(source, node)} would not resolve")


def _import_nodes(table: dict[ImportKey, dict[str, str | None]]) -> list[ast.stmt]:
    order = sorted(table, key=lambda k: (k[1] != "__future__", k[0], k[1]))
    return [ast.ImportFrom(module=module or None, level=level,
                           names=[ast.alias(name=n, asname=a) for n, a in table[(level, module)].items()])
            for level, module in order]


def _format(text: str) -> str:
    """``text`` laid out by the pinned ruff formatter, which changes no
    syntax tree."""
    ruff = shutil.which("ruff")
    if ruff is None:
        raise ExportError("ruff is not on PATH: install ruff==" + RUFF_VERSION)
    version = subprocess.run([ruff, "--version"], capture_output=True, text=True, check=True).stdout.split()[-1]
    if version != RUFF_VERSION:
        raise ExportError(f"ruff {version} found; the export is laid out by ruff {RUFF_VERSION}")
    return subprocess.run([ruff, "format", "--isolated", "--line-length", "100", "-"], input=text,
                          capture_output=True, text=True, check=True).stdout


def build_module(export: Export, *, layout: bool = True) -> str:
    """The exported text of one module; ``layout`` runs the formatter."""
    selected = [(s, *_select(s)) for s in export.sources]
    body = [stmt for _, _, part in selected for stmt in part]
    used = _used(body)
    table: dict[ImportKey, dict[str, str | None]] = {}
    plain: dict[str, str | None] = {}
    for source, imports, part in selected:
        _check_nested(source.path, part)
        for node in imports:
            if isinstance(node, ast.Import):
                plain.update(_plain_import(source.path, node, used))
            elif node.module == "__future__":
                table.setdefault((0, "__future__"), {}).update({a.name: None for a in node.names})
            else:
                _rewrite_import(source.path, node, used=used, out=table, dest=export.dest[:-3])
    head = _import_nodes(table)
    plain_nodes: list[ast.stmt] = [ast.Import(names=[ast.alias(name=n, asname=a)]) for n, a in sorted(plain.items())]
    head[1:1] = plain_nodes
    module = _Strip().visit(ast.Module(body=[*head, *body], type_ignores=[]))
    ast.fix_missing_locations(module)
    text = ast.unparse(module) + "\n"
    if layout:
        text = _format(text)
    if ast.dump(ast.parse(text)) != ast.dump(module):
        raise ExportError(f"{export.dest}: the written code does not parse back to the stripped tree")
    return HEADER + text


def scan(name: str, text: str) -> list[str]:
    """Every private pattern a public file matches, as ``name: pattern``."""
    return [f"{name}: {p}" for p in FORBIDDEN if re.search(p, text)]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def export(out: Path) -> dict[str, bytes]:
    """Every file of the export, by path under ``out``; ``SPEC.md`` comes
    from the file already in ``out``, with its generated blocks refreshed."""
    files: dict[str, bytes] = {}
    pkg = f"engine/{PACKAGE}"
    manifest: dict[str, object] = {"package": PACKAGE, "engine_digest": engine_digest(), "files": {}}
    for item in EXPORTS:
        data = build_module(item).encode()
        files[f"{pkg}/{item.dest}"] = data
        sources = [_sha((PACKAGE_ROOT / s.path).read_bytes()) for s in item.sources]
        manifest["files"][item.dest] = {"sha256": _sha(data), "sources": sources}  # type: ignore[index]
    files[f"{pkg}/__init__.py"] = (HEADER + 'SPEC_VERSION = "0.1"\n').encode()
    fixtures = write_fixtures(PACKAGE)
    for name, data in fixtures.items():
        files[f"engine/fixtures/{name}"] = data
    manifest["fixtures"] = {name: _sha(data) for name, data in sorted(fixtures.items())}
    files["engine/MANIFEST.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    problems = [p for name, data in files.items() for p in scan(name, data.decode())]
    spec = out / "SPEC.md"
    if spec.exists():
        text = render_spec(spec.read_text(), views=json.loads(fixtures["views.json"]))
        problems += [p for p in scan("SPEC.md", text) if not p.endswith("(?i)secret")]
        files["SPEC.md"] = text.encode()
    if problems:
        raise ExportError("private patterns in the export:\n" + "\n".join(problems))
    return files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export the engine, fixtures and API facts to open-shengji.")
    parser.add_argument("--out", type=Path, required=True, help="the open-shengji checkout")
    parser.add_argument("--check", action="store_true", help="compare only; exit 1 on a difference")
    args = parser.parse_args(argv)
    files = export(args.out)
    stale = [p for p, data in files.items() if not (args.out / p).exists() or (args.out / p).read_bytes() != data]
    if args.check:
        for path in stale:
            print(f"differs: {path}")
        return 1 if stale else 0
    for path in stale:
        target = args.out / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("wb", dir=target.parent, delete=False) as tmp:
            tmp.write(files[path])
        Path(tmp.name).chmod(0o644)
        Path(tmp.name).replace(target)
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
