"""PyTorch Smolgen card self-attention helpers and warm-start/declare guards."""
from __future__ import annotations

from collections.abc import Callable, Mapping
import importlib
from typing import Any

import numpy as np

N_CARDS = 54
SMOLGEN_COMPRESS = 8
SMOLGEN_WEIGHT_NAMES = (
    "smolgen_compress.weight",
    "smolgen_fc1.weight",
    "smolgen_fc1.bias",
    "smolgen_ln1.weight",
    "smolgen_ln1.bias",
    "smolgen_fc2.weight",
    "smolgen_fc2.bias",
    "smolgen_ln2.weight",
    "smolgen_ln2.bias",
    "smolgen_out.weight",
    "smolgen_out.bias",
)


def _torch() -> Any:  # noqa: ANN401 - lazy torch import for import-walk and basedpyright
    return importlib.import_module("torch")


def validate_smolgen_dim(smolgen_dim: int, *, card_self_attn: bool) -> int:
    """Validate ``smolgen_dim`` for trunk construction."""
    if type(smolgen_dim) is not int or smolgen_dim < 0:
        raise ValueError("smolgen_dim must be a non-negative integer")
    if smolgen_dim > 0 and not card_self_attn:
        raise ValueError("smolgen_dim requires card_self_attn=True")
    return smolgen_dim


def refuse_smolgen_with_declare(smolgen_dim: int, *, has_declare: bool, error_cls: type[Exception]) -> None:
    """Fail closed when joint declaration training is requested on a Smolgen trunk."""
    if has_declare and int(smolgen_dim or 0) > 0:
        raise error_cls("Smolgen trunk is not supported with joint declaration training")


def init_smolgen_modules(module: Any, *, d: int, heads: int, smolgen_dim: int) -> None:  # noqa: ANN401
    """Attach zero-initialized Smolgen projection layers to a trunk module."""
    nn = _torch().nn
    module.smolgen_compress = nn.Linear(d, SMOLGEN_COMPRESS, bias=False)
    module.smolgen_fc1 = nn.Linear(N_CARDS * SMOLGEN_COMPRESS, smolgen_dim)
    module.smolgen_ln1 = nn.LayerNorm(smolgen_dim)
    module.smolgen_fc2 = nn.Linear(smolgen_dim, heads * smolgen_dim)
    module.smolgen_ln2 = nn.LayerNorm(heads * smolgen_dim)
    module.smolgen_out = nn.Linear(smolgen_dim, N_CARDS * N_CARDS)
    # Zero-initialize the final projection so initial attention logits match the control.
    nn.init.zeros_(module.smolgen_out.weight)
    nn.init.zeros_(module.smolgen_out.bias)


def compute_smolgen_bias(module: Any, x: Any, *, heads: int, smolgen_dim: int) -> Any:  # noqa: ANN401
    """Compute ``(B, heads, 54, 54)`` additive attention bias for card self-attention."""
    nn = _torch().nn
    batch = x.shape[0]
    u = module.smolgen_compress(x).reshape(batch, N_CARDS * SMOLGEN_COMPRESS)
    u = nn.functional.gelu(module.smolgen_ln1(module.smolgen_fc1(u)))
    u = nn.functional.gelu(module.smolgen_ln2(module.smolgen_fc2(u)))
    u = u.view(batch, heads, smolgen_dim)
    return module.smolgen_out(u).view(batch, heads, N_CARDS, N_CARDS)


def apply_card_self_attn(module: Any, q: Any, heads: int) -> Any:  # noqa: ANN401
    """Apply card self-attention (with optional Smolgen attention bias) and FFN."""
    x = module.self_ln(q)
    if hasattr(module, "smolgen_out"):
        bias = module._smolgen_bias(x).reshape(x.shape[0] * heads, N_CARDS, N_CARDS).to(x.dtype)
        q = q + module.self_attn(x, x, x, attn_mask=bias, need_weights=False)[0]
    else:
        q = q + module.self_attn(x, x, x, need_weights=False)[0]
    return q + module.self_ff(q)


def apply_init_weights(
    model: Any,  # noqa: ANN401
    init: Mapping[str, Any],
    *,
    allow_missing_smolgen: bool = False,
    error_cls: type[Exception] = ValueError,
) -> None:
    """Load ``init``'s weights into ``model`` (strict, optionally permitting fresh Smolgen keys)."""
    torch = _torch()
    sd = model.state_dict()
    weights = init["weights"]
    missing = set(sd) - set(weights)
    extra = set(weights) - set(sd)
    if extra or (missing and not (allow_missing_smolgen and missing == set(SMOLGEN_WEIGHT_NAMES))):
        raise error_cls(f"--init weights differ from the model: {sorted(missing | extra)[:3]}")
    new = {}
    for key, ref in sd.items():
        if key in missing:
            new[key] = ref.detach().clone()
            continue
        if tuple(weights[key].shape) != tuple(ref.shape):
            raise error_cls(f"--init {key}: shape {tuple(weights[key].shape)} != {tuple(ref.shape)}")
        new[key] = torch.from_numpy(np.array(weights[key], np.float32)).to(ref.dtype)
    model.load_state_dict(new)


def attach_zero_smolgen(
    saved_init: Mapping[str, Any],
    smolgen_dim: int,
    *,
    build_fn: Callable[..., Any],
    error_cls: type[Exception],
) -> Any:  # noqa: ANN401
    """Attach zero-initialized Smolgen layers to a non-Smolgen unified readout checkpoint."""
    torch = _torch()
    trunk_cfg = dict(saved_init["config"]["trunk"])
    base_dim = int(trunk_cfg.get("smolgen_dim", 0))
    if base_dim:
        raise error_cls(f"--smolgen-dim {smolgen_dim} conflicts with checkpoint smolgen_dim={base_dim}")
    trunk_cfg["smolgen_dim"] = smolgen_dim
    heads = saved_init["config"].get("heads", {})
    model = build_fn(trunk_cfg, saved_init["config"]["readout"],
                     outcome_history_width=heads.get("outcome_history_width"),
                     declare_width=heads.get("declare_width"))
    sd = model.state_dict()
    src = saved_init["model"]
    expected_new = {f"trunk.{k}" for k in SMOLGEN_WEIGHT_NAMES}
    missing = set(sd) - set(src)
    extra = set(src) - set(sd)
    if extra or missing != expected_new:
        raise error_cls(f"cannot attach Smolgen to checkpoint: diff={sorted(missing | extra)[:3]}")
    merged = {k: (sd[k] if k in expected_new else src[k]) for k in sd}
    model.load_state_dict(merged)
    if (torch.count_nonzero(model.trunk.smolgen_out.weight) != 0
            or torch.count_nonzero(model.trunk.smolgen_out.bias) != 0):
        raise error_cls("Smolgen output projection must start at zero")
    return model


def check_warm_trunk_match(model: Any, warm: Any, error_cls: type[Exception]) -> None:  # noqa: ANN401
    """Verify ``--init-ckpt``'s trunk matches ``model``'s trunk (allowing fresh Smolgen keys)."""
    torch = _torch()
    msd = model.trunk.state_dict()
    wsd = warm.trunk.state_dict()
    extra_keys = set(msd) - set(wsd)
    if (set(wsd) - set(msd)
            or (extra_keys and extra_keys != set(SMOLGEN_WEIGHT_NAMES))
            or any(not torch.equal(msd[k], wsd[k]) for k in wsd)):
        raise error_cls("--init-ckpt's trunk is not --init's trunk")


def merge_init_smolgen(
    arch: dict[str, Any],
    init_config: Mapping[str, Any],
    smolgen_dim: int,
    *,
    error_cls: type[Exception],
) -> bool:
    """Resolve ``--smolgen-dim`` against ``init_config``; return ``allow_missing_smolgen``."""
    base_smolgen = int(init_config.get("smolgen_dim", 0))
    if smolgen_dim:
        if base_smolgen and base_smolgen != smolgen_dim:
            raise error_cls(f"--smolgen-dim {smolgen_dim} conflicts with --init smolgen_dim={base_smolgen}")
        arch["smolgen_dim"] = smolgen_dim
    elif base_smolgen:
        arch["smolgen_dim"] = base_smolgen
    return bool(smolgen_dim and not base_smolgen)


def parse_scratch_arch(
    spec: str,
    default_arch: Mapping[str, Any],
    smolgen_dim: int,
    *,
    error_cls: type[Exception],
) -> tuple[dict[str, Any], int | None]:
    """Parse ``--scratch-arch`` key=value pairs and merge optional ``smolgen_dim``."""
    arch = dict(default_arch)
    outcome_history_width: int | None = None
    scratch_smolgen: int | None = None
    for item in spec.split(","):
        key, val = item.split("=")
        if key == "outcome_history_width":
            outcome_history_width = int(val)
        elif key == "smolgen_dim":
            scratch_smolgen = int(val)
        elif key not in arch:
            raise error_cls(f"--scratch-arch: unknown key {key}")
        else:
            arch[key] = type(arch[key])(int(val))
    merge_scratch_smolgen(arch, scratch_smolgen, smolgen_dim, error_cls=error_cls)
    return arch, outcome_history_width


def prepare_readout_ckpt_init(
    loaded: tuple[Any, Mapping[str, Any]],
    smolgen_dim: int,
    *,
    has_declare: bool,
    build_fn: Callable[..., Any],
    error_cls: type[Exception],
) -> Any:  # noqa: ANN401
    """Validate and optionally attach zero-init Smolgen to a readout checkpoint initializer."""
    model, saved_init = loaded
    if hasattr(model, "declare_head"):
        raise error_cls("readout initializer must precede joint declaration training")
    base_smolgen = int(saved_init["config"]["trunk"].get("smolgen_dim", 0))
    refuse_smolgen_with_declare(smolgen_dim or base_smolgen, has_declare=has_declare, error_cls=error_cls)
    if smolgen_dim and smolgen_dim != base_smolgen:
        return attach_zero_smolgen(saved_init, smolgen_dim, build_fn=build_fn, error_cls=error_cls)
    return model


def validate_smolgen_arg(args: Any, error_cls: type[Exception]) -> int:  # noqa: ANN401
    """Read and validate non-negative ``--smolgen-dim`` from parsed trainer args."""
    dim = int(getattr(args, "smolgen_dim", 0) or 0)
    if dim < 0:
        raise error_cls("--smolgen-dim must be non-negative")
    return dim


def merge_scratch_smolgen(
    arch: dict[str, Any],
    scratch_smolgen: int | None,
    smolgen_dim: int,
    *,
    error_cls: type[Exception],
) -> None:
    """Resolve ``--smolgen-dim`` against ``--scratch-arch smolgen_dim=...``."""
    if scratch_smolgen is not None:
        if smolgen_dim and smolgen_dim != scratch_smolgen:
            raise error_cls(f"--smolgen-dim {smolgen_dim} conflicts with --scratch-arch smolgen_dim={scratch_smolgen}")
        smolgen_dim = scratch_smolgen
    if smolgen_dim:
        arch["smolgen_dim"] = smolgen_dim
