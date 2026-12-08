"""Refuse to measure or generate on a checkout missing a compiled extension.

Every compiled module has a pure-Python twin that takes over silently when the
``.so`` is absent.  The twin gives the same answers, but several times slower,
so a time-capped search reaches different decisions and a run built that way
measures a different bot from the one production serves (production builds all
five in the ``Dockerfile``).  A run entry point that measures, generates or
times therefore calls :func:`require_all_native` first.

``SHENGJI_ALLOW_PURE=1`` skips the check, with a line on stderr, for the
pure-engine test jobs; nothing that produces evidence sets it.
"""
from __future__ import annotations

import importlib
import os
import sys

#: every extension ``setup.py`` builds and the ``Dockerfile`` copies
NATIVE_MODULES = (
    "shengji.engine._fast",
    "shengji.ai._cwv_math",
    "shengji.ai._endgame_fast",
    "shengji.train._pv_fast",
    "shengji.train._reply_fast",
)
OPT_OUT_ENV = "SHENGJI_ALLOW_PURE"
BUILD_HINT = "cd server && uv run python setup.py build_ext --inplace"

#: ``passed`` once a check succeeds (later calls return at once); ``logged`` once the opt-out is printed
_state = {"passed": False, "logged": False}


class NativeExtensionsMissing(RuntimeError):
    """A compiled extension is absent or the compiled engine is not active."""


def missing_native() -> list[str]:
    """The compiled modules that do not import, in ``NATIVE_MODULES`` order."""
    missing = []
    for name in NATIVE_MODULES:
        try:
            importlib.import_module(name)
        except ImportError:
            missing.append(name)
    return missing


def require_all_native(where: str = "") -> None:
    """Raise :class:`NativeExtensionsMissing` unless all five extensions import
    and ``SHENGJI_FAST=1`` has activated the compiled engine (the compiled
    endgame solver runs only under it).  ``where`` names the caller in the
    message and the opt-out line."""
    if _state["passed"]:
        return
    if os.environ.get(OPT_OUT_ENV) == "1":
        if not _state["logged"]:
            print(f"native check skipped{' in ' + where if where else ''}: "
                  f"{OPT_OUT_ENV}=1 (pure-Python fallbacks allowed)", file=sys.stderr, flush=True)
            _state["logged"] = True
        return
    problems = []
    missing = missing_native()
    if missing:
        problems.append(f"missing compiled extensions: {', '.join(missing)}; build them with: "
                        f"{BUILD_HINT}")
    # activation imports engine.fast; importing it here would load _fast into a pure process
    fast = sys.modules.get("shengji.engine.fast")
    if fast is None or not fast.is_active():
        problems.append("the compiled engine is not active: start the process with SHENGJI_FAST=1")
    if problems:
        raise NativeExtensionsMissing(
            f"refusing to run{' ' + where if where else ''} on pure-Python fallbacks "
            f"(slower, so time-capped decisions differ from the served bot): "
            + "; ".join(problems) + f". {OPT_OUT_ENV}=1 skips this check for tests only.")
    _state["passed"] = True
