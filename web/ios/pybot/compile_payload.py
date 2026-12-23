"""Compile the staged app's Python files with the embedded interpreter's format."""

from __future__ import annotations

import argparse
import importlib.util
import py_compile
import re
import sys
from pathlib import Path


# Only large modules observed during offline_bot.init are worth the download
# cost. Keep source-hashed modules, the standard library, third-party packages
# and new modules as source unless explicitly qualified. The MC ballot
# fingerprints callees in heuristic, smart, legal and fast via inspect.
# PyBotPlugin checks for offline_bot.py before starting the interpreter.
BOOT_MODULES = (
    "shengji/ai/belief_numpy.py",
    "shengji/ai/bury.py",
    "shengji/ai/cwv_numpy.py",
    "shengji/ai/cwv_policy.py",
    "shengji/ai/history_legality.py",
    "shengji/ai/refusal.py",
    "shengji/ai/registry.py",
    "shengji/ai/unified_numpy.py",
    "shengji/ai/unified_readout_numpy.py",
    "shengji/eval/served_config.py",
    "shengji/harvest/legal.py",
    "shengji/harvest/schema.py",
    "shengji/train/_smolgen.py",
    "shengji/train/belief_eval.py",
    "shengji/train/belief_history.py",
    "shengji/train/belief_labels.py",
    "shengji/train/belief_seq.py",
    "shengji/train/bury_two_stage.py",
    "shengji/train/bury_wide_value.py",
    "shengji/train/cwv_bury.py",
    "shengji/train/cwv_bury_diagnostic.py",
    "shengji/train/cwv_bury_policy.py",
    "shengji/train/cwv_prior_admission.py",
    "shengji/train/cwv_shortlist.py",
    "shengji/train/exact_lead_policy_first.py",
    "shengji/train/leaf_first_trick.py",
    "shengji/train/policy_value_search.py",
    "shengji/train/pv_encode_prefix.py",
    "shengji/train/pv_native.py",
    "shengji/train/pv_reroot.py",
    "shengji/train/pv_search_policy.py",
    "shengji/train/pv_tree_search.py",
    "shengji/train/pv_two_trick.py",
    "shengji/train/relaxed_play.py",
    "shengji/train/search_free_play.py",
    "shengji/train/unified_serving.py",
    "shengji/train/unified_slots.py",
    "shengji/train/value_declare.py",
)


def check_magic(header: Path) -> None:
    """Refuse incompatible bytecode before modifying the bundle."""
    patch = header.parent.parent / "patchlevel.h"
    version = re.search(r'^#define\s+PY_VERSION\s+"([^"]+)"\s*$', patch.read_text(), re.MULTILINE)
    if not version or version[1] != sys.version.split()[0] or sys.implementation.name != "cpython":
        raise ValueError(f"set PYBOT_PYTHON to the exact CPython version in {patch}")
    match = re.search(r"^#define\s+PYC_MAGIC_NUMBER\s+(\d+)\s*$", header.read_text(), re.MULTILINE)
    expected = int(match[1]).to_bytes(2, "little") + b"\r\n" if match else None
    if expected is None or expected != importlib.util.MAGIC_NUMBER:
        message = f"host Python bytecode does not match {header}"
        raise ValueError(message)


def compile_bundle(bundle: Path) -> None:
    """Compile the boot subset, leaving the rest of the bundle untouched."""
    app = bundle / "app"
    remove = []
    for name in BOOT_MODULES:
        file = app / name
        if file.is_symlink() or not file.resolve().is_relative_to(app.resolve()):
            raise ValueError(f"unexpected source path {file}")
        if not file.is_file():
            continue
        py_compile.compile(str(file), str(file.with_suffix(".pyc")), f"python/app/{name}", doraise=True, optimize=0,
                           invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
        remove.append(file)
    for file in remove:
        file.unlink()
    print(f"pybot bytecode: {len(remove)} boot modules compiled")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("magic_header", type=Path)
    args = parser.parse_args()
    try:
        check_magic(args.magic_header)
        compile_bundle(args.bundle)
    except (OSError, ValueError, py_compile.PyCompileError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
