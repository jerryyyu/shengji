"""NumPy Smolgen board-dependent card self-attention bias helpers."""
from __future__ import annotations

from collections.abc import Callable, Mapping
import math
from typing import Any

import numpy as np

N_CARDS = 54
SMOLGEN_COMPRESS = 8
SMOLGEN_TRANSPOSE_KEYS = (
    "smolgen_compress.weight",
    "smolgen_fc1.weight",
    "smolgen_fc2.weight",
    "smolgen_out.weight",
)


def parse_smolgen_dim(config: Mapping[str, Any], error_cls: type[Exception]) -> int:
    """Validate optional ``smolgen_dim`` in trunk config (0/absent disables)."""
    raw = config.get("smolgen_dim", 0)
    if type(raw) is not int or raw < 0:
        raise error_cls(f"invalid smolgen_dim: {raw!r}")
    if raw > 0 and not config["card_self_attn"]:
        raise error_cls("smolgen_dim requires card_self_attn=True")
    return raw


def smolgen_expected_shapes(config: Mapping[str, Any], error_cls: type[Exception]) -> dict[str, tuple[int, ...]]:
    """Return expected Smolgen weight shapes for ``config`` (empty when disabled)."""
    smolgen_dim = parse_smolgen_dim(config, error_cls)
    if smolgen_dim == 0:
        return {}
    d = int(config["d"])
    heads = int(config["heads"])
    return {
        "smolgen_compress.weight": (SMOLGEN_COMPRESS, d),
        "smolgen_fc1.weight": (smolgen_dim, N_CARDS * SMOLGEN_COMPRESS),
        "smolgen_fc1.bias": (smolgen_dim,),
        "smolgen_ln1.weight": (smolgen_dim,),
        "smolgen_ln1.bias": (smolgen_dim,),
        "smolgen_fc2.weight": (heads * smolgen_dim, smolgen_dim),
        "smolgen_fc2.bias": (heads * smolgen_dim,),
        "smolgen_ln2.weight": (heads * smolgen_dim,),
        "smolgen_ln2.bias": (heads * smolgen_dim,),
        "smolgen_out.weight": (N_CARDS * N_CARDS, smolgen_dim),
        "smolgen_out.bias": (N_CARDS * N_CARDS,),
    }


def build_smolgen_transposes(weights: Mapping[str, np.ndarray], smolgen_dim: int) -> dict[str, np.ndarray]:
    """Pre-transpose Smolgen matrices into contiguous read-only arrays (empty when disabled)."""
    if smolgen_dim == 0:
        return {}
    transposes: dict[str, np.ndarray] = {}
    for key in SMOLGEN_TRANSPOSE_KEYS:
        arr = np.ascontiguousarray(weights[key].T).copy()
        arr.setflags(write=False)
        transposes[key] = arr
    return transposes


def compute_smolgen_bias(
    x: np.ndarray,
    *,
    params: tuple[Mapping[str, np.ndarray], Mapping[str, np.ndarray]],
    dims: tuple[int, int],
    ops: tuple[Callable[[np.ndarray, np.ndarray, np.ndarray], np.ndarray], Callable[[np.ndarray], np.ndarray]],
) -> np.ndarray | None:
    """Compute ``(..., heads, 54, 54)`` additive attention bias for card self-attention."""
    heads, smolgen_dim = dims
    if not smolgen_dim:
        return None
    weights, transposes = params
    ln_fn, activation = ops
    lead = x.shape[:-2]
    u = (x @ transposes["smolgen_compress.weight"]).reshape(*lead, N_CARDS * SMOLGEN_COMPRESS)
    u = activation(ln_fn(u @ transposes["smolgen_fc1.weight"] + weights["smolgen_fc1.bias"],
                         weights["smolgen_ln1.weight"], weights["smolgen_ln1.bias"]))
    u = activation(ln_fn(u @ transposes["smolgen_fc2.weight"] + weights["smolgen_fc2.bias"],
                         weights["smolgen_ln2.weight"], weights["smolgen_ln2.bias"]))
    u = u.reshape(*lead, heads, smolgen_dim)
    bias = u @ transposes["smolgen_out.weight"] + weights["smolgen_out.bias"]
    return bias.reshape(*lead, heads, N_CARDS, N_CARDS)


def attend_biased(
    qkv: np.ndarray,
    heads: int,
    attn_bias: np.ndarray,
    *,
    softmax: Callable[[np.ndarray], np.ndarray],
) -> np.ndarray:
    """Scaled dot-product self-attention with an additive ``(..., heads, L, L)`` bias."""
    d = qkv.shape[-1] // 3
    seq_len = qkv.shape[-2]
    dh = d // heads
    qh = qkv[..., :d].reshape(*qkv.shape[:-1], heads, dh).swapaxes(-3, -2)
    kh = qkv[..., d:2 * d].reshape(*qkv.shape[:-1], heads, dh).swapaxes(-3, -2)
    vh = qkv[..., 2 * d:].reshape(*qkv.shape[:-1], heads, dh).swapaxes(-3, -2)
    scores = qh @ kh.swapaxes(-1, -2) / math.sqrt(dh) + attn_bias
    return (softmax(scores) @ vh).swapaxes(-3, -2).reshape(*qkv.shape[:-2], seq_len, d)
