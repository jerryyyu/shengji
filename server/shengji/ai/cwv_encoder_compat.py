"""Narrow compatibility for source moves that provably do not change tensors.

New checkpoints hash the actual closure. Older full-closure identities can
substitute exact, differential-tested round revisions or restore the public
history import once the extracted helper's computation and dependencies match.
Every identity includes the current digests for all other sources.
"""
from __future__ import annotations

import ast
import copy
import hashlib


def _function(tree, error_name):
    functions = [n for n in tree.body if isinstance(n, ast.FunctionDef)
                 and n.name == "encode_public_history"]
    if len(functions) != 1:
        return None
    function = copy.deepcopy(functions[0])
    function.returns = None
    for arg in function.args.args:
        arg.annotation = None
    if (function.body and isinstance(function.body[0], ast.Expr)
            and isinstance(function.body[0].value, ast.Constant)
            and isinstance(function.body[0].value.value, str)):
        function.body.pop(0)
    for node in ast.walk(function):
        if isinstance(node, ast.Name) and node.id == error_name:
            node.id = "HistoryError"
    return ast.dump(function, include_attributes=False)


def _constant(tree, name):
    nodes = [n.value for n in tree.body if isinstance(n, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)]
    return ast.dump(nodes[0], include_attributes=False) if len(nodes) == 1 else None


def _source_identity(current):
    parts = [current["identity_schema"], current["afterstate_schema"]]
    version = current.get("enc_version", 1)
    if version != 1:
        parts.append(f"enc_version:{version}")
    sources = current["source_sha256s"]
    payload = "|".join(parts + [f"{name}:{sha}" for name, sha in sorted(sources.items())])
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def history_import_move_identity(current, paths):
    """Return the exact legacy full identity, or None if migration is unsafe."""
    try:
        old = ast.parse(paths["douzero_micro"].read_text())
        new = ast.parse(paths["public_history"].read_text())
        if _function(old, "DouZeroMicroError") != _function(new, "PublicHistoryError"):
            return None
        if any(_constant(old, key) != _constant(new, key)
               for key in ("HISTORY_MAX_EVENTS", "HISTORY_EVENT_DIM")):
            return None
        imports = {ast.unparse(node) for node in new.body
                   if isinstance(node, (ast.Import, ast.ImportFrom))}
        if imports != {"from __future__ import annotations", "from typing import Any",
                       "import numpy as np", "from ..engine.cards import points",
                       "from .encode import CARD_INDEX, N_CARDS"}:
            return None
        source = paths["value_afterstate"].read_bytes()
        moved = b"from .public_history import HISTORY_EVENT_DIM, encode_public_history"
        original = b"from .douzero_micro import HISTORY_EVENT_DIM, encode_public_history"
        if source.count(moved) != 1:
            return None
        sources = dict(current["source_sha256s"])
        if "public_history" not in sources:
            return None
        sources.pop("public_history")
        sources["value_afterstate"] = hashlib.sha256(source.replace(moved, original)).hexdigest()
        return _source_identity(dict(current, source_sha256s=sources))
    except (OSError, KeyError, SyntaxError, TypeError, ValueError):
        return None


# The failed-throw notice migration covers the versions its differential
# exercises. The separate declaration-history differential also compares the
# v6 observation directly and the widened v7 tensors.
PROVEN_VERSIONS = (1, 2, 4, 5)
DECLARATION_PROVEN_VERSIONS = (1, 2, 4, 5, 6, 7)
ROUND_WITH_DECLARATION_HISTORY = "089fe1c8e13013e3945c2323467eb012d933c708e9df74c2199ed2f882f4af0b"
ROUND_WITH_NOTICE = "2ec9c5677e80449560f69abac53db271710cf8a64b2afe7ae15949698d3a4e95"
ROUND_EQUIVALENT_SOURCES = {
    ROUND_WITH_DECLARATION_HISTORY: ROUND_WITH_NOTICE,
    ROUND_WITH_NOTICE: "02e7831ec58c224dc1eee83cab465c9e4b3002e1f52eff03125cd84809c2432c",
}


def _preceding_round_identity(current, revision, versions):
    try:
        if current.get("enc_version", 1) not in versions:
            return None
        sources = dict(current["source_sha256s"])
        if sources.get("round") != revision:
            return None
        sources["round"] = ROUND_EQUIVALENT_SOURCES[revision]
        return dict(current, source_sha256s=sources)
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def _pre_declaration_history(current):
    return _preceding_round_identity(
        current, ROUND_WITH_DECLARATION_HISTORY, DECLARATION_PROVEN_VERSIONS)


def _pre_notice(current):
    previous = _pre_declaration_history(current)
    return _preceding_round_identity(
        previous or current, ROUND_WITH_NOTICE, PROVEN_VERSIONS)


def _legacy_round_sha(current):
    try:
        return _source_identity(current) if current is not None else None
    except (KeyError, TypeError, ValueError):
        return None


def round_notice_identity(current, paths=None):
    """Return the identity for the round source before failed-throw notices."""
    return _legacy_round_sha(_pre_notice(current))


def round_notice_history_import_identity(current, paths):
    """Compose the round and history-import migrations when both apply."""
    legacy = _pre_notice(current)
    return history_import_move_identity(legacy, paths) if legacy is not None else None


def legacy_encoder_identities(current, paths):
    """Yield compatible identities for every recognized source combination."""
    yield history_import_move_identity(current, paths)
    previous = _pre_declaration_history(current)
    if previous is not None:
        yield _legacy_round_sha(previous)
        yield history_import_move_identity(previous, paths)
    yield round_notice_identity(current)
    yield round_notice_history_import_identity(current, paths)
