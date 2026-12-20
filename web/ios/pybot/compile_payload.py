"""Compile the staged app's Python files with the embedded interpreter's format."""

from __future__ import annotations

import argparse
import importlib.util
import py_compile
import re
from pathlib import Path


# Model identity checks hash these sources at runtime. A regular, unchecked
# hash cache preserves the loader's __file__ and the source bytes.
SOURCE_REQUIRED = frozenset({
    "app/shengji/ai/cwv_static_encoding.py",
    "app/shengji/ai/mcbot.py",
    "app/shengji/ai/memory.py",
    "app/shengji/engine/cards.py",
    "app/shengji/engine/combos.py",
    "app/shengji/engine/round.py",
    "app/shengji/harvest/rebuild.py",
    "app/shengji/rl/actions.py",
    "app/shengji/rl/douzero_micro.py",
    "app/shengji/rl/encode.py",
    "app/shengji/rl/encode_banker_kitty.py",
    "app/shengji/rl/encode_banker_kitty_corrected.py",
    "app/shengji/rl/encode_next_actor.py",
    "app/shengji/rl/encode_opponent_pairs.py",
    "app/shengji/rl/encode_versions.py",
    "app/shengji/rl/exact_resume.py",
    "app/shengji/rl/public_history.py",
    "app/shengji/rl/selfplay_contract.py",
    "app/shengji/rl/synchronous_selfplay.py",
    "app/shengji/rl/value_afterstate.py",
    "app/shengji/teacher_v1.py",
})


def check_magic(header: Path) -> None:
    """Refuse incompatible bytecode before modifying the bundle."""
    match = re.search(r"^#define\s+PYC_MAGIC_NUMBER\s+(\d+)\s*$", header.read_text(), re.MULTILINE)
    expected = int(match[1]).to_bytes(2, "little") + b"\r\n" if match else None
    if expected is None or expected != importlib.util.MAGIC_NUMBER:
        message = f"host Python bytecode does not match {header}"
        raise ValueError(message)


def compile_bundle(bundle: Path) -> None:
    """Use adjacent bytecode for ordinary modules and caches for source pins."""
    files = sorted(bundle.rglob("*.py"))
    if any(file.is_symlink() for file in files):
        message = f"unexpected Python source symlink under {bundle}"
        raise ValueError(message)
    remove = []
    for file in files:
        name = file.relative_to(bundle).as_posix()
        if name in SOURCE_REQUIRED:
            bytecode = Path(importlib.util.cache_from_source(str(file), optimization=""))
        else:
            bytecode = file.with_suffix(".pyc")
            remove.append(file)
        py_compile.compile(str(file), str(bytecode), f"python/{name}", doraise=True, optimize=0,
                           invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
    for file in remove:
        file.unlink()
    print(f"pybot bytecode: {len(files)} compiled, {len(files) - len(remove)} sources retained")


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
