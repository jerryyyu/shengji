#!/usr/bin/env python3
"""Select the Python test modules a pull request's changed paths can reach.

A test module is selected when it depends, transitively, on a changed file.
The dependency graph covers every tracked ``.py`` and ``.sh`` file:

* ``import``/``from`` statements (relative ones resolved against the file's
  package), each also depending on the package ``__init__.py`` files on the
  way; a dotted name resolves to every tracked module whose path ends with
  it, so ``import affected_tests`` (a script on ``sys.path``) and
  ``from tests.test_x import y`` both resolve;
* string constants other than docstrings: a dotted module name (``importlib.import_module("m")``,
  ``monkeypatch.setattr("m.attr", ...)``, ``["-m", "m"]``) and an import
  written inside a string (``python -c "import m"``) resolve like an import, and a path or file name (``"scripts/x.py"``, ``"golden.json"``)
  depends on every tracked file it names;
* directory reads: a file whose ``glob``/``rglob``/``iterdir``/``listdir``/
  ``scandir``/``os.walk`` target derives from ``__file__`` or a tracked
  directory name depends on every file the read can return (a constant
  pattern's matches under the target's constant directory names; every file
  for a computed pattern or a read without one), for content changes and
  for added or deleted files alike, and its dependents follow transitively;
* deleted paths stay in the name index, so a file that still imports, runs
  or names a deleted file depends on it; a deleted file that nothing names
  or lists selects everything;
* dynamic loading the AST cannot resolve (``import_module``/``__import__``/
  ``spec_from_file_location``/``runpy``/``exec`` of a non-constant) makes the
  file depend on every Python file;
* every module under ``server/tests`` depends on ``server/tests/conftest.py``.

Changed paths then select:

* everything, for a path in ``RUN_ALL`` (conftest files, the locked
  environment, the compiled-extension sources, the workflows and these CI
  scripts and data);
* nothing for documentation (``*.md``, ``docs/``, ``incidents/``) except the
  modules that name the file;
* for ``web/``, the server test modules that read web files
  (``affected_tests.web_reading_tests``) plus the modules that name the file;
* for ``dev/``, the modules that reach the file through edges that can
  carry a ``dev/`` file (``Graph.carries_dev``) or through a directory read
  in ``dev/`` or in a file that names ``dev/``, and nothing when none does;
* otherwise the modules that reach the file; a file no tracked code names
  (a fixture read in a way the graph cannot see) selects everything.

Every edge records how it was found (``Graph.kinds``): an ``import`` that
spells the module from the repository root, an ``import-suffix`` matched by
its tail, a ``path`` spelled with a directory, a ``bare`` file name, or a
``computed`` import's constant.

Usage::

    select_tests.py --base <sha> --head <sha>     # paths from git
    select_tests.py server/shengji/api/server.py  # explicit paths
    select_tests.py --github-output ...           # write `selected=` and per-job flags
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
SCRIPTS = HERE.parent

DOC_PREFIXES = ("docs/", "docs_archive/", "incidents/")
# In the server and tools jobs dev/ is absent from sys.path. A file
# outside dev/ reaches a dev/ file only by spelling it from the repository root
# or by naming dev/ (as a sys.path entry or a directory it reads).
DEV_PREFIX = "dev/"
SEED_FRAGMENT = "server/runs/seed_windows.d/*.json"
WORKFLOW_DIR = ".github/workflows/"
RUN_ALL = (
    "*conftest.py",
    "server/pyproject.toml",
    "server/uv.lock",
    "server/setup.py",
    "server/setup.cfg",
    "server/pytest.ini",
    "server/*.pyx",
    "server/*.pxd",
    "server/*.c",
    "server/*.h",
    "server/*.cpp",
    ".github/*",
    "server/scripts/ci/*",
    "server/scripts/ci_*.sh",
    "server/scripts/test_checkout.py",
    "server/scripts/check_ci_test_selection.py",
    "server/scripts/affected_tests.py",
    "server/tests/ci_*",
)
DYNAMIC_CALLS = {"import_module", "__import__", "spec_from_file_location", "run_path", "run_module",
                 "exec", "execfile", "import_from_path"}
DIR_READS = {"glob", "rglob", "iglob", "iterdir", "listdir", "scandir", "walk"}
DOTTED = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+")
PATH_TOKEN = re.compile(r"[A-Za-z0-9_.*?/-]+\.[A-Za-z0-9]+")
SHELL_TOKEN = re.compile(r"[A-Za-z0-9_./-]+")
FILE_SUFFIXES = {"py", "pyc", "json", "jsonl", "toml", "txt", "md", "yml", "yaml", "sh", "npz", "npy", "pt",
                 "csv", "tsv", "lock", "cfg", "ini", "html", "js", "ts", "tsx", "css", "log", "gz", "pkl"}
CODE_IMPORT = re.compile(r"(?:^|[\s;])(?:import|from)\s+([A-Za-z_][A-Za-z0-9_.]*)")
PACKAGE_NAME = re.compile(r"(?<![A-Za-z0-9_.])(?:shengji|scripts|tests)(?:\.[A-Za-z_][A-Za-z0-9_]*)+")
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
ANCHOR = "__file__"
TEST_FILE = re.compile(r"test_[A-Za-z0-9_]*\.py")


def is_doc(path: str) -> bool:
    return path.endswith(".md") or path.startswith(DOC_PREFIXES)


def is_test_module(path: str) -> bool:
    name = PurePosixPath(path).name
    return bool(TEST_FILE.fullmatch(name)) and (path.startswith("server/tests/") or path.startswith("tools/"))


def runs_everything(path: str) -> bool:
    if path.startswith(DEV_PREFIX):
        return False
    return any(fnmatch.fnmatchcase(path, pattern) for pattern in RUN_ALL)


def tracked_files(root: Path) -> list[str]:
    out = subprocess.run(["git", "ls-files"], cwd=root, check=True, capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if line and (root / line).is_file()]


class Graph:
    """Dependency edges among tracked files (``deps[a]`` = files ``a`` uses)."""

    def __init__(self, root: Path, files: list[str] | None = None, removed=()) -> None:
        """``removed`` are paths the change deletes: they are not read, but
        names and paths that denote them resolve, so the files that still
        import, run or name a deleted file depend on it."""
        self.root = root
        self.files = sorted(files if files is not None else tracked_files(root))
        self.removed = sorted(set(removed) - set(self.files))
        self.present = set(self.files)
        self.file_set = self.present | set(self.removed)
        self.by_name: dict[str, list[str]] = {}
        for path in sorted(self.file_set):
            self.by_name.setdefault(PurePosixPath(path).name, []).append(path)
        self.modules: dict[str, list[str]] = {}  # dotted suffix -> files
        for path in sorted(self.file_set):
            if path.endswith(".py"):
                parts = list(PurePosixPath(path).with_suffix("").parts)
                if parts[-1] == "__init__":
                    parts = parts[:-1]
                for k in range(len(parts)):
                    self.modules.setdefault(".".join(parts[k:]), []).append(path)
        self.deps: dict[str, set[str]] = {}
        # file -> target -> how the edge was found (EDGE_KINDS); an edge with no
        # recorded kind is treated as an import
        self.kinds: dict[str, dict[str, set[str]]] = {}
        self.registry_readers: set[str] = set()
        self.spells_dev: set[str] = set()  # files that name dev/ as a path or a module
        self.dev_reads: set[str] = set()  # files with a directory read rooted at dev/
        self.full_module = {path: _module_name(path) for path in self.file_set if path.endswith(".py")}
        self.opaque: dict[str, str] = {}  # file -> why it may load any Python file
        self.dynamic: dict[str, list[int]] = {}  # file -> lines of computed imports, mapped by constants
        self.directories = {str(parent) for path in self.files for parent in PurePosixPath(path).parents
                            if str(parent) != "."} | {"."}
        # file -> directory reads: (name pattern or None for any, directory names the read is under)
        self.patterns: dict[str, list[str | None]] = {}
        for path in self.files:
            if path.endswith(".py"):
                self._python(path)
            elif path.endswith(".sh"):
                self._shell(path)
        for path, targets in self.deps.items():
            # A file that runs everything when it changes needs no edges into it.
            targets.difference_update({t for t in targets if runs_everything(t)})
        for path in self.files:
            if path.startswith("server/tests/") and path.endswith(".py") and path != "server/tests/conftest.py":
                self._add(path, {"server/tests/conftest.py"}, "import")

    # resolution -------------------------------------------------------
    def resolve_dotted(self, name: str) -> set[str]:
        """Every tracked module the dotted name (or a prefix of it) can denote."""
        out: set[str] = set()
        parts = name.split(".")
        for k in range(len(parts), 0, -1):
            out.update(self.modules.get(".".join(parts[:k]), ()))
        return out

    def _add(self, path: str, targets, kind: str) -> None:
        self.deps.setdefault(path, set()).update(targets)
        kinds = self.kinds.setdefault(path, {})
        for target in targets:
            kinds.setdefault(target, set()).add(kind)

    def _add_dotted(self, path: str, name: str) -> None:
        """Edges for an import of ``name``: ``import`` where the name spells the
        module from the repository root, ``import-suffix`` where only its tail matches."""
        parts = name.split(".")
        for k in range(len(parts), 0, -1):
            self._add_module(path, ".".join(parts[:k]))

    def _add_module(self, path: str, key: str) -> None:
        for target in self.modules.get(key, ()):
            self._add(path, {target}, "import" if self.full_module.get(target) == key else "import-suffix")

    def packages_of(self, path: str) -> set[str]:
        """The ``__init__.py`` files of the packages enclosing ``path``."""
        out = set()
        parent = PurePosixPath(path).parent
        while str(parent) not in ("", "."):
            init = f"{parent}/__init__.py"
            if init in self.file_set:
                out.add(init)
            parent = parent.parent
        return out

    def resolve_path_text(self, text: str) -> set[str]:
        spelled, by_name = self.resolve_path_text_split(text)
        return spelled | by_name

    def resolve_path_text_split(self, text: str) -> tuple[set[str], set[str]]:
        """``(files a token names with a directory, files a bare file name matches)``."""
        out: set[str] = set()
        bare: set[str] = set()
        for token in PATH_TOKEN.findall(text):
            token = token.strip("./") if token.startswith(("./", "../")) else token
            parts = [p for p in token.split("/") if p not in ("", ".", "..")]
            if not parts:
                continue
            name = parts[-1]
            if any(c in name for c in "*?"):
                continue
            suffix = "/".join(parts)
            for path in self.by_name.get(name, ()):
                if path == suffix or path.endswith("/" + suffix):
                    (out if len(parts) > 1 or path == suffix else bare).add(path)
        return out, bare - out

    def _relative(self, path: str, level: int, module: str | None) -> str:
        package = list(PurePosixPath(path).parent.parts)
        base = package[: len(package) - (level - 1)] if level - 1 <= len(package) else []
        return ".".join([*base, *([module] if module else [])])

    # file kinds -------------------------------------------------------
    def _python(self, path: str) -> None:
        deps = self.deps.setdefault(path, set())
        self._add(path, self.packages_of(path), "import")
        source = (self.root / path).read_text(encoding="utf-8", errors="replace")
        try:
            tree = ast.parse(source)
        except SyntaxError:
            self.opaque[path] = "does not parse"
            return
        # Server tests get scratch registries unless they request the committed one.
        if is_test_module(path) and "DEFAULT_REGISTRY" in source and any(
            getattr(node, "attr", None) == "DEFAULT_REGISTRY" or getattr(node, "name", None) == "DEFAULT_REGISTRY"
            for node in ast.walk(tree)
        ):
            self.registry_readers.add(path)
        constants: list[str] = []
        dynamic: list[int] = []
        reads: list[ast.Call] = []
        docstrings = {id(body[0].value) for node in ast.walk(tree)
                      if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                      and (body := node.body) and isinstance(body[0], ast.Expr)
                      and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self._add_dotted(path, alias.name)
                    if alias.name.split(".")[0] == "dev":
                        self.spells_dev.add(path)
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    absolute = self._relative(path, node.level, node.module)
                    names = [absolute] + [f"{absolute}.{a.name}" if absolute else a.name for a in node.names]
                    for name in names:
                        target = name.replace(".", "/")
                        for candidate in (f"{target}.py", f"{target}/__init__.py"):
                            if candidate in self.file_set:
                                self._add(path, {candidate} | self.packages_of(candidate), "import")
                else:
                    module = node.module or ""
                    if module.split(".")[0] == "dev":
                        self.spells_dev.add(path)
                    self._add_dotted(path, module)
                    for alias in node.names:
                        self._add_module(path, f"{module}.{alias.name}")
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                value = node.value
                if id(node) in docstrings or len(value) > 2000:
                    continue
                constants.append(value)
                if _names_dev(value):
                    self.spells_dev.add(path)
                spelled, by_name = self.resolve_path_text_split(value)
                named = spelled | by_name
                self._add(path, spelled, "path")
                self._add(path, by_name, "bare")
                if DOTTED.fullmatch(value) and not named and value.rsplit(".", 1)[-1] not in FILE_SUFFIXES:
                    self._add_dotted(path, value)
                elif not DOTTED.fullmatch(value):
                    # code in a string (``python -c "import m"``, a heredoc)
                    for module in CODE_IMPORT.findall(value):
                        self._add_dotted(path, module)
                    for module in PACKAGE_NAME.findall(value):
                        self._add_dotted(path, module)
            elif isinstance(node, ast.Call):
                func = node.func
                name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
                if name in DYNAMIC_CALLS:
                    args = node.args[1:2] if name == "spec_from_file_location" else node.args[:1]
                    if not all(isinstance(a, ast.Constant) and isinstance(a.value, str) for a in args):
                        dynamic.append(node.lineno)
                elif name in DIR_READS:
                    reads.append(node)
        if dynamic:
            # A computed import or file load: the names it can be built from are
            # the file's own constants, so every module a constant names (a
            # dotted name, a file name, or a bare module name) is a dependency.
            self.dynamic[path] = dynamic
            for value in constants:
                if IDENTIFIER.fullmatch(value):
                    self._add(path, self.modules.get(value, ()), "computed")
        if reads and (ANCHOR in source or any(v in self.directories for v in constants)):
            # Directory reads in a file that names a repository location: only
            # a read whose directory expression derives from the file's
            # location or a tracked directory name counts (a pytest tmp_path,
            # a journal root or /proc is not a repository input).
            tainted = self._tainted(tree)
            from_dev = _dev_rooted_names(tree)
            patterns = []
            for call in reads:
                if tainted is not None and not self._mentions(_read_target(call), tainted):
                    continue
                patterns.append(_read_pattern(call))
                if any(_derives_from_dev(node, from_dev) for node in (_read_target(call), *call.args)):
                    self.dev_reads.add(path)
            if patterns:
                self.patterns[path] = patterns
        deps.discard(path)

    def _mentions(self, node, tainted: set[str]) -> bool:
        if node is None:
            return True
        for sub in ast.walk(node):
            if isinstance(sub, ast.Name) and (sub.id in tainted or sub.id == ANCHOR):
                return True
            if isinstance(sub, ast.Attribute) and sub.attr in tainted:
                return True
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str) and sub.value in self.directories:
                return True
        return False

    def _tainted(self, tree) -> set[str]:
        """Names (variables, attributes, functions, parameters with defaults)
        whose value derives from ``__file__`` or a tracked directory name."""
        tainted: set[str] = set()
        while True:
            before = len(tainted)
            for node in ast.walk(tree):
                if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)) and node.value is not None:
                    if self._mentions_strict(node.value, tainted):
                        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                        for target in targets:
                            for sub in ast.walk(target):
                                if isinstance(sub, ast.Name):
                                    tainted.add(sub.id)
                                elif isinstance(sub, ast.Attribute):
                                    tainted.add(sub.attr)
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if any(isinstance(sub, ast.Return) and sub.value is not None
                           and self._mentions_strict(sub.value, tainted) for sub in ast.walk(node)):
                        tainted.add(node.name)
                    arguments = node.args
                    positional = [*arguments.posonlyargs, *arguments.args]
                    for arg, default in zip(positional[len(positional) - len(arguments.defaults):], arguments.defaults):
                        if self._mentions_strict(default, tainted):
                            tainted.add(arg.arg)
                    for arg, default in zip(arguments.kwonlyargs, arguments.kw_defaults):
                        if default is not None and self._mentions_strict(default, tainted):
                            tainted.add(arg.arg)
                elif isinstance(node, (ast.For, ast.comprehension)):
                    if self._mentions_strict(node.iter, tainted):
                        for sub in ast.walk(node.target):
                            if isinstance(sub, ast.Name):
                                tainted.add(sub.id)
                elif isinstance(node, ast.withitem) and node.optional_vars is not None:
                    if self._mentions_strict(node.context_expr, tainted):
                        for sub in ast.walk(node.optional_vars):
                            if isinstance(sub, ast.Name):
                                tainted.add(sub.id)
            if len(tainted) == before:
                return tainted

    def _mentions_strict(self, node, tainted: set[str]) -> bool:
        return node is not None and self._mentions(node, tainted)

    def _shell(self, path: str) -> None:
        deps = self.deps.setdefault(path, set())
        text = (self.root / path).read_text(encoding="utf-8", errors="replace")
        if "dev/" in text or "dev." in text:
            self.spells_dev.add(path)
            self.dev_reads.add(path)
        for token in SHELL_TOKEN.findall(text):
            if "." in token:
                spelled, by_name = self.resolve_path_text_split(token)
                named = spelled | by_name
                self._add(path, spelled, "path")
                self._add(path, by_name, "bare")
                if DOTTED.fullmatch(token) and not named and token.rsplit(".", 1)[-1] not in FILE_SUFFIXES:
                    self._add_dotted(path, token)
        for glob_token in re.findall(r"[A-Za-z0-9_./-]*\*[A-Za-z0-9_.*/-]*", text):
            leaf = glob_token.rsplit("/", 1)[-1]
            if leaf.strip("*") and ("." in leaf or "/" in glob_token):
                self.patterns.setdefault(path, []).append(glob_token)
        deps.discard(path)

    # selection --------------------------------------------------------
    def readers_of_directories(self, changed: str) -> set[str]:
        """Files whose directory reads could return ``changed``."""
        out = set()
        name = PurePosixPath(changed).name
        for path, patterns in self.patterns.items():
            for pattern in patterns:
                if pattern is None:
                    out.add(path)
                    break
                leaf = pattern.rsplit("/", 1)[-1]
                if fnmatch.fnmatchcase(name, leaf) or ("/" in pattern and fnmatch.fnmatchcase(changed, f"*{pattern.lstrip('*/')}")):
                    out.add(path)
                    break
        return out

    def dependents(self, seeds: set[str], dev_filter: bool = False) -> set[str]:
        """``seeds`` plus every file that depends on one of them, transitively;
        with ``dev_filter``, only through the edges ``carries_dev`` accepts."""
        reverse: dict[str, set[str]] = {}
        for a, targets in self.deps.items():
            for b in targets:
                if not dev_filter or self.carries_dev(a, b):
                    reverse.setdefault(b, set()).add(a)
        everything_py = [p for p in self.opaque]
        seen = set(seeds)
        todo = list(seeds)
        while todo:
            node = todo.pop()
            users = set(reverse.get(node, ()))
            if node.endswith(".py"):
                users.update(everything_py)
            for user in users - seen:
                seen.add(user)
                todo.append(user)
        return seen

    def _kinds(self, user: str, target: str) -> set[str]:
        return self.kinds.get(user, {}).get(target) or {"import"}

    def carries_dev(self, user: str, target: str) -> bool:
        """Whether a change to ``target`` reaches ``user`` when ``target`` is in
        dev/ and ``user`` is not: through an import or a path spelled from the
        repository root, or through any edge of a file that names dev/ (only such
        a file can put a dev/ directory on sys.path or join a file name to one).
        A tail-matched import, computed import or bare file name in a file that
        never names dev/ cannot reach a dev/ file."""
        if not target.startswith(DEV_PREFIX) or user.startswith(DEV_PREFIX):
            return True
        return bool(self._kinds(user, target) & {"import", "path"}) or user in self.spells_dev

    def dev_readers_of(self, changed: str) -> set[str]:
        """The directory readers that can list a dev/ path: dev/ files and the
        files with a read whose directory or pattern derives from dev/."""
        return {reader for reader in self.readers_of_directories(changed)
                if reader.startswith(DEV_PREFIX) or reader in self.dev_reads}

    def referenced(self, path: str) -> bool:
        return any(path in targets and self.carries_dev(user, path) for user, targets in self.deps.items())


def _module_name(path: str) -> str:
    return str(PurePosixPath(path).with_suffix("")).replace("/", ".").removesuffix(".__init__")


def _dev_rooted_names(tree) -> set[str]:
    """Names (variables and attributes) whose assigned value derives from a
    constant that names dev/."""
    names: set[str] = set()
    while True:
        before = len(names)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)) and node.value is not None:
                if _derives_from_dev(node.value, names):
                    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                    for target in targets:
                        for sub in ast.walk(target):
                            if isinstance(sub, ast.Name):
                                names.add(sub.id)
                            elif isinstance(sub, ast.Attribute):
                                names.add(sub.attr)
        if len(names) == before:
            return names


def _derives_from_dev(node, names: set[str]) -> bool:
    if node is None:
        return False
    for sub in ast.walk(node):
        if isinstance(sub, ast.Constant) and isinstance(sub.value, str) and _names_dev(sub.value):
            return True
        if isinstance(sub, ast.Name) and sub.id in names or isinstance(sub, ast.Attribute) and sub.attr in names:
            return True
    return False


def _names_dev(value: str) -> bool:
    """Whether a string constant names the repository's dev/ directory or a module under it."""
    if value.startswith("/dev/"):  # a device path such as /dev/null
        return False
    return value == "dev" or value.startswith(("dev/", "dev.", "./dev/")) or "/dev/" in value


def _read_target(call: ast.Call):
    """The directory expression of a directory-read call."""
    func = call.func
    if isinstance(func, ast.Attribute) and func.attr in ("glob", "rglob", "iterdir"):
        value = func.value
        if isinstance(value, ast.Name) and value.id == "glob":  # glob.glob(pattern)
            return call.args[0] if call.args else None
        return value
    return call.args[0] if call.args else None


def _read_pattern(call: ast.Call) -> str | None:
    """The constant file-name pattern of a read, or None when it may return any file."""
    func = call.func
    name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
    if name not in ("glob", "rglob", "iglob") or not call.args:
        return None
    pattern = call.args[0]
    if isinstance(pattern, ast.Constant) and isinstance(pattern.value, str):
        return pattern.value
    if isinstance(pattern, ast.JoinedStr):
        return _joined_pattern(pattern)
    return None


def _joined_pattern(node: ast.JoinedStr) -> str | None:
    out = []
    for value in node.values:
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            out.append(value.value)
        else:
            out.append("*")
    return "".join(out)


def web_reading_tests(root: Path) -> set[str]:
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    import affected_tests
    return {f"server/tests/{name}.py" for name in affected_tests.web_reading_tests(root)}


def _reached(paths: list[str], root: Path, graph: Graph | None, *,
             membership: set[str] | None = None) -> tuple[set[str] | None, list[str]]:
    """Return reachable tracked files or None for every module, with reasons."""
    reasons: list[str] = []
    if not paths:
        return None, ["empty diff"]
    for path in paths:
        if runs_everything(path):
            return None, [f"{path} runs everything"]
    graph = graph or Graph(root)
    removed = {p for p in paths if p not in graph.present}
    if not removed <= set(graph.removed):
        # Deleted paths join the name index, so what still names them resolves.
        graph = Graph(root, graph.files, removed=set(graph.removed) | removed)
    del membership  # Directory readers depend on content changes as well as membership.
    seeds: set[str] = set()
    dev_seeds: set[str] = set()
    for path in paths:
        named = graph.referenced(path)
        if is_doc(path) and path != "HANDOFF_REVIEW.md":
            if named:
                (dev_seeds if path.startswith(DEV_PREFIX) else seeds).add(path)
                reasons.append(f"{path}: documentation named by code")
            continue
        if path.startswith("web/"):
            readers = web_reading_tests(root)
            seeds |= readers
            seeds.add(path)
            reasons.append(f"{path}: web readers ({len(readers)})")
            continue
        if path.startswith(DEV_PREFIX):
            dev_seeds.add(path)
            dev_seeds |= graph.dev_readers_of(path)
            continue
        seeds.add(path)
        # A directory read that can return the path (its content, or its
        # presence when it is added or deleted) makes the reader depend on it.
        listing = graph.readers_of_directories(path)
        # registry_dir derives the fragment directory from the registry stem.
        if fnmatch.fnmatchcase(path, SEED_FRAGMENT):
            listing.update(graph.registry_readers)
            dev_seeds.update(user for user, targets in graph.deps.items()
                             if user.startswith(DEV_PREFIX) and "server/shengji/seeds.py" in targets)
        seeds |= listing
        if path in removed:
            if named or listing:
                reasons.append(f"{path}: deleted; selecting what still names or lists it")
                continue
            return None, [f"{path}: deleted and named by no tracked code, runs everything"]
        if path.endswith((".py", ".sh")) or named or listing or is_test_module(path):
            continue
        return None, [f"{path}: named by no tracked code, runs everything"]
    # A dev/ path follows only the edges that can carry it; every other seed
    # keeps the full graph, so a change outside dev/ selects what it always did.
    reached = graph.dependents(seeds) | graph.dependents(dev_seeds, dev_filter=True)
    return reached & graph.present, reasons


def select(paths: list[str], root: Path = REPO, graph: Graph | None = None,
           membership: set[str] | None = None) -> tuple[set[str] | None, list[str]]:
    reached, reasons = _reached(paths, root, graph, membership=membership)
    if reached is None:
        return None, reasons
    return {p for p in reached if is_test_module(p)}, reasons


def reader_matrix(paths: list[str] | None, root: Path = REPO,
                  graph: Graph | None = None) -> tuple[list[dict[str, str]], bool]:
    """Exclude only whole suites. Keep the literal matrix as the coverage checker's universe."""
    if not paths or not all(p.startswith(DEV_PREFIX) or
                            fnmatch.fnmatchcase(p, SEED_FRAGMENT) for p in paths):
        return [], False
    workflow = (root / WORKFLOW_DIR / "dev-reader-checks.yml").read_text()
    rows = re.findall(r"^        suite: \[([a-zA-Z0-9_/, -]+)\]$", workflow, re.M)
    if len(rows) != 1:
        return [], False
    suites = [item.strip() for item in rows[0].split(",")]
    reached, _ = _reached(paths, root, graph)
    if reached is None:
        return [], False
    # Local fixtures and files opened by computed names may have no import edge.
    affected = set(paths) | {p for p in reached if p.startswith(DEV_PREFIX) and
                             (TEST_FILE.fullmatch(PurePosixPath(p).name) or
                              p.endswith(("/conftest.py", "/__init__.py")))}
    exclude = []
    for suite in suites:
        prefix = f"dev/{suite}/"
        if not any(p.startswith(prefix) or
                   (p.endswith(("/conftest.py", "/__init__.py")) and prefix.startswith(p.rsplit("/", 1)[0] + "/"))
                   for p in affected):
            exclude.append({"suite": suite})
    return exclude, len(exclude) == len(suites)


def changed_paths(base: str, head: str, root: Path = REPO) -> tuple[list[str], set[str]]:
    """``(changed paths, the added or deleted ones)``."""
    out = subprocess.run(["git", "diff", "--name-status", "--no-renames", f"{base}...{head}"],
                         cwd=root, check=True, capture_output=True, text=True).stdout
    rows = [line.split("\t", 1) for line in out.splitlines() if "\t" in line]
    return [path for _, path in rows], {path for status, path in rows if status[:1] in ("A", "D")}


def job_universes(root: Path = REPO) -> dict[str, set[str]]:
    """Each workflow job's selected test modules (check_ci_test_selection's reading)."""
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    import check_ci_test_selection as checker
    return checker.job_selection(root)


def outputs(paths: list[str] | None, root: Path = REPO, membership: set[str] | None = None) -> tuple[dict, list[str]]:
    """The changes job's outputs for a pull request's changed paths (None: not a
    pull request).  Any failure selects everything."""
    try:
        if paths is None:
            selected, reasons = None, ["not a pull request"]
        else:
            selected, reasons = select(paths, root, membership=membership)
            reasons.insert(0, f"{len(paths)} changed paths")
    except Exception as error:
        selected, reasons = None, [f"selection failed, running everything: {error!r}"]
    try:
        universes = job_universes(root)
    except Exception as error:  # the workflow runs every job on `selected=all`
        selected, universes = None, {}
        reasons.append(f"job selections unreadable, running everything: {error!r}")
    every = selected is None
    out = {
        "code": every if paths is None else any(not is_doc(p) and not p.startswith(DEV_PREFIX) for p in paths),
        "web": paths is None or any(p.startswith(WORKFLOW_DIR) or (p.startswith("web/") and not is_doc(p))
                                    for p in paths),
        "selected": None if every else sorted(selected),
        "jobs": {job: every or bool(modules & selected) for job, modules in sorted(universes.items()) if modules},
        "counts": {job: (len(modules) if every else len(modules & selected), len(modules))
                   for job, modules in sorted(universes.items()) if modules},
    }
    return out, reasons


def output_lines(out: dict) -> list[str]:
    selected = out["selected"]
    return [
        f"code={str(out['code']).lower()}",
        f"web={str(out['web']).lower()}",
        f"selected={'all' if selected is None else ' '.join(selected) or 'none'}",
        f"jobs={json.dumps(out['jobs'], sort_keys=True)}",
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("paths", nargs="*")
    parser.add_argument("--readers", action="store_true")
    parser.add_argument("--base")
    parser.add_argument("--head")
    parser.add_argument("--all", action="store_true", help="select every module (a push or a dispatch)")
    parser.add_argument("--github-output", help="append the changes job's output lines to this file")
    args = parser.parse_args(argv)
    membership = None
    if args.all:
        paths = None
    elif args.paths:
        paths = args.paths
    else:
        try:
            paths, membership = changed_paths(args.base, args.head)
        except Exception as error:
            print(f"# git diff failed, running everything: {error!r}")
            paths = None
        else:
            if not paths:
                print("# empty diff, running everything")
                paths = None
    if args.readers:
        return write_readers(paths, args.github_output)
    return write_jobs(paths, membership, args.github_output)


def write_readers(paths: list[str] | None, destination: str | None) -> int:
    exclude, skip = reader_matrix(paths)
    result = f"exclude={json.dumps(exclude)}\nskip={str(skip).lower()}\n"
    print(result, end="")
    if destination:
        with open(destination, "a") as handle:
            handle.write(result)
    return 0


def write_jobs(paths: list[str] | None, membership: set[str] | None, destination: str | None) -> int:
    out, reasons = outputs(paths, membership=membership)
    for reason in reasons:
        print(f"# {reason}")
    selected = out["selected"]
    print("selected: all" if selected is None else f"selected: {len(selected)} test modules")
    for module in selected or ():
        print(f"  {module}")
    for job, runs in out["jobs"].items():
        chosen, total = out["counts"][job]
        print(f"job {job}: {'runs' if runs else 'skipped'} ({chosen} of {total} modules)")
    lines = output_lines(out)
    if destination:
        with open(destination, "a") as handle:
            handle.write("".join(f"{line}\n" for line in lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
