"""Load the historical R55 round factory for a manifest from that producer."""

import importlib
from pathlib import Path
import subprocess
import sys
from types import ModuleType


R55_HEAD = "3e00a55a7a38e5a135809f601c9b47fb315fa725"
PACKAGE = "_s180_r55_replay"


def round_factory(tree: Path, manifest):
    if manifest.get("identity", {}).get("git_sha") != R55_HEAD:
        raise ValueError("historical replay requires an R55 trajectory manifest")
    tree = tree.resolve()
    git = ["git", "-C", str(tree)]
    if (subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip() != R55_HEAD
            or subprocess.check_output([*git, "status", "--porcelain"], text=True)):
        raise ValueError("historical replay requires the clean pinned R55 checkout")
    package_dir = str(tree / "server/shengji")
    package = sys.modules.get(PACKAGE)
    if package is None:
        # Only replay is historical. Loading its modules under a separate
        # namespace skips the historical process-wide engine activation.
        package = ModuleType(PACKAGE)
        package.__path__ = [package_dir]
        sys.modules[PACKAGE] = package
    elif package.__path__ != [package_dir]:
        raise ValueError("historical replay package is already bound to another checkout")
    return importlib.import_module(f"{PACKAGE}.harvest.rebuild").round_from_setup
