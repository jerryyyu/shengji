"""Opt-in training recipe upgrades for unified RT6+ training and readout polish.

All helpers are strictly opt-in (disabled by default) so existing recipes remain
unchanged until explicitly enabled via CLI flags.
"""
from __future__ import annotations

import argparse
from collections.abc import Iterable, Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass
import importlib
import math
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    from torch.optim import Optimizer

_NO_DECAY_NAMES = frozenset(("card_id", "null_kv"))
_TRAIN_RECIPE_DEFAULTS: tuple[tuple[str, Any], ...] = (
    ("decoupled_wd", False),
    ("ema_decay", 0.0),
    ("normalize_corpus_weights", False),
    ("end_of_trick_value_only", False),
    ("ordinal_sigma", 0.0),
    ("balance_reply_seats", False),
    ("declare_regret_weight", 0.0),
    ("declare_shuffle", False),
)
POLISH_RECIPE_DEFAULTS: frozenset[tuple[str, Any]] = frozenset((
    ("decoupled_wd", False),
    ("ema_decay", 0.0),
    ("ordinal_sigma", 0.0),
    ("balance_reply_seats", False),
    ("normalize_corpus_weights", False),
    ("warmup_shards", 0),
    ("min_lr_ratio", 0.0),
))


def _torch() -> Any:  # noqa: ANN401 - optional torch runtime loaded lazily for import-walk
    return importlib.import_module("torch")


@dataclass(frozen=True)
class TrainRecipe:
    """Validated opt-in recipe settings for unified readout joint training."""

    decoupled_wd: bool = False
    ema_decay: float = 0.0
    normalize_corpus_weights: bool = False
    end_of_trick_value_only: bool = False
    ordinal_sigma: float = 0.0
    balance_reply_seats: bool = False
    declare_regret_weight: float = 0.0
    declare_shuffle: bool = False


@dataclass(frozen=True)
class PolishRecipe:
    """Validated opt-in recipe settings for cached readout polish."""

    decoupled_wd: bool = False
    ema_decay: float = 0.0
    normalize_corpus_weights: bool = False
    ordinal_sigma: float = 0.0
    balance_reply_seats: bool = False
    warmup_shards: int = 0
    min_lr_ratio: float = 0.0


def validate_train_recipe(args: Any, error_cls: type[Exception]) -> TrainRecipe:  # noqa: ANN401
    """Validate and unpack opt-in joint-training recipe arguments."""
    ema_decay = float(getattr(args, "ema_decay", 0.0))
    if not math.isfinite(ema_decay) or not (0.0 <= ema_decay < 1.0):
        raise error_cls("--ema-decay must be finite and in [0, 1)")
    ordinal_sigma = float(getattr(args, "ordinal_sigma", 0.0))
    if not math.isfinite(ordinal_sigma) or ordinal_sigma < 0.0:
        raise error_cls("--ordinal-sigma must be finite and nonnegative")
    regret_w = float(getattr(args, "declare_regret_weight", 0.0))
    if not math.isfinite(regret_w) or regret_w < 0.0:
        raise error_cls("--declare-regret-weight must be finite and nonnegative")
    return TrainRecipe(
        decoupled_wd=bool(getattr(args, "decoupled_wd", False)),
        ema_decay=ema_decay,
        normalize_corpus_weights=bool(getattr(args, "normalize_corpus_weights", False)),
        end_of_trick_value_only=bool(getattr(args, "end_of_trick_value_only", False)),
        ordinal_sigma=ordinal_sigma,
        balance_reply_seats=bool(getattr(args, "balance_reply_seats", False)),
        declare_regret_weight=regret_w,
        declare_shuffle=bool(getattr(args, "declare_shuffle", False)),
    )


def validate_polish_recipe(args: Any, error_cls: type[Exception]) -> PolishRecipe:  # noqa: ANN401
    """Validate and unpack opt-in polish recipe arguments."""
    ema_decay = float(getattr(args, "ema_decay", 0.0))
    if not math.isfinite(ema_decay) or not (0.0 <= ema_decay < 1.0):
        raise error_cls("--ema-decay must be finite and in [0, 1)")
    ordinal_sigma = float(getattr(args, "ordinal_sigma", 0.0))
    if not math.isfinite(ordinal_sigma) or ordinal_sigma < 0.0:
        raise error_cls("--ordinal-sigma must be finite and nonnegative")
    warmup_shards = int(getattr(args, "warmup_shards", 0))
    if warmup_shards < 0:
        raise error_cls("--warmup-shards must be nonnegative")
    min_lr_ratio = float(getattr(args, "min_lr_ratio", 0.0))
    if not math.isfinite(min_lr_ratio) or not (0.0 <= min_lr_ratio <= 1.0):
        raise error_cls("--min-lr-ratio must be finite and in [0, 1]")
    return PolishRecipe(
        decoupled_wd=bool(getattr(args, "decoupled_wd", False)),
        ema_decay=ema_decay,
        normalize_corpus_weights=bool(getattr(args, "normalize_corpus_weights", False)),
        ordinal_sigma=ordinal_sigma,
        balance_reply_seats=bool(getattr(args, "balance_reply_seats", False)),
        warmup_shards=warmup_shards,
        min_lr_ratio=min_lr_ratio,
    )


def train_recipe_identity_keys(args: Any) -> tuple[str, ...]:  # noqa: ANN401
    """Return only non-default opt-in recipe keys so default-OFF run identity stays identical."""
    return tuple(k for k, default in _TRAIN_RECIPE_DEFAULTS if getattr(args, k, default) != default)


def readout_recipe_identity_keys(args: argparse.Namespace) -> tuple[str, ...]:
    keys = ("data", "init", "init_sha256", "init_ckpt", "init_readout_ckpt", "scratch_arch", "calib_data",
            "store_map", "epochs", "lr", "head_lr", "readout_lr",
            "head_warmup_buffers", "weight_decay", "belief_weight", "q_weight", "policy_weight", "value_weight",
            "reply_weight", "seed", "buffer_chunks", "rounds_per_batch", "max_train_rows", "calib_rows",
            "exclude_seed_window")
    if getattr(args, "outcome_manifest_pin", ()):
        keys += ("outcome_manifest_pin",)
    if getattr(args, "microbatch_rounds", None) is not None:
        keys += ("microbatch_rounds",)
    if getattr(args, "suit_aug", False):
        keys += ("suit_aug",)
    if getattr(args, "smolgen_dim", 0):
        keys += ("smolgen_dim",)
    if getattr(args, "bf16", False):
        keys += ("bf16",)
    if getattr(args, "require_finite_grad", False):
        keys += ("require_finite_grad",)
    if getattr(args, "bind_optimizer_mode", False):
        keys += ("fused_adamw",)
    if getattr(args, "corpus_weight", None):
        keys += ("corpus_weight",)
    return keys + train_recipe_identity_keys(args)


def add_train_recipe_arguments(parser: argparse.ArgumentParser) -> None:
    """Register strictly opt-in training recipe flags on the ``train`` subparser."""
    parser.add_argument("--decoupled-wd", action="store_true",
                        help="exclude biases, norms and embeddings from AdamW weight decay")
    parser.add_argument("--ema-decay", type=float, default=0.0,
                        help="exponential moving average decay in (0, 1) for eval and best.pt (0 disables)")
    parser.add_argument("--normalize-corpus-weights", action="store_true",
                        help="divide weighted head sums by their weight sums instead of unweighted counts")
    parser.add_argument("--end-of-trick-value-only", action="store_true",
                        help="average readout value loss over completed tricks only")
    parser.add_argument("--ordinal-sigma", type=float, default=0.0,
                        help="HL-Gauss Gaussian smoothing sigma (in outcome bins) for leaf value CE (0 disables)")
    parser.add_argument("--balance-reply-seats", action="store_true",
                        help="weight reply CE by exact 1/n_trick inverse multiplicity across trick seats")
    parser.add_argument("--declare-regret-weight", type=float, default=0.0,
                        help="regret-aware expected utility penalty weight on joint declare auxiliary loss")
    parser.add_argument("--declare-shuffle", action="store_true",
                        help="deterministically shuffle joint declare deals per epoch instead of cyclic order")


def add_polish_recipe_arguments(parser: argparse.ArgumentParser) -> None:
    """Register strictly opt-in recipe flags on ``polish`` using SUPPRESS to preserve default identity."""
    parser.add_argument("--decoupled-wd", action="store_true", default=argparse.SUPPRESS,
                        help="exclude biases and LayerNorm weights from AdamW weight decay")
    parser.add_argument("--ema-decay", type=float, default=argparse.SUPPRESS,
                        help="exponential moving average decay in (0, 1) for eval and best.pt")
    parser.add_argument("--normalize-corpus-weights", action="store_true", default=argparse.SUPPRESS,
                        help="divide weighted value and reply sums by their weight sums instead of unweighted counts")
    parser.add_argument("--ordinal-sigma", type=float, default=argparse.SUPPRESS,
                        help="HL-Gauss Gaussian smoothing sigma (in outcome bins) for leaf value CE")
    parser.add_argument("--balance-reply-seats", action="store_true", default=argparse.SUPPRESS,
                        help="weight reply CE by exact 1/n_trick inverse multiplicity across trick seats")
    parser.add_argument("--warmup-shards", type=int, default=argparse.SUPPRESS,
                        help="linear LR warmup over the first N shards before cosine decay")
    parser.add_argument("--min-lr-ratio", type=float, default=argparse.SUPPRESS,
                        help="minimum LR as a fraction of --lr at the end of cosine decay")


def _is_no_decay(name: str, param: Any) -> bool:  # noqa: ANN401
    """Return True for biases, 1-D LayerNorm/scale parameters, and lookup embeddings."""
    if param.ndim < 2:
        return True
    leaf = name.rsplit(".", 1)[-1]
    if leaf in _NO_DECAY_NAMES or leaf == "bias":
        return True
    lower = name.lower()
    return "emb" in lower or "norm" in lower or ".ln" in lower or lower.startswith("ln")


def decoupled_param_groups(
    named_params: Iterable[tuple[str, Any]],
    *,
    lr: float,
    weight_decay: float,
) -> list[dict[str, Any]]:
    """Split parameters into weight-decayed matrix weights and zero-decay norms/biases/embeddings."""
    decay, no_decay = [], []
    for name, param in named_params:
        if not param.requires_grad:
            continue
        if _is_no_decay(name, param):
            no_decay.append(param)
        else:
            decay.append(param)
    groups: list[dict[str, Any]] = []
    if decay:
        groups.append({"params": decay, "lr": lr, "base_lr": lr, "weight_decay": weight_decay})
    if no_decay:
        groups.append({"params": no_decay, "lr": lr, "base_lr": lr, "weight_decay": 0.0})
    return groups


def build_train_param_groups(
    model: Any,  # noqa: ANN401
    args: Any,  # noqa: ANN401
    *,
    has_declare: bool,
    decoupled_wd: bool,
) -> tuple[list[dict[str, Any]], list[int]]:
    """Build optimizer groups and keep warmup roles outside their checkpoint state."""
    specs: list[tuple[list[tuple[str, Any]], float, bool]] = [
        (list(model.trunk.named_parameters()), args.lr, True),
        (list(model.q_head.named_parameters()) + list(model.p_head.named_parameters()), args.head_lr, True),
        (list(model.readout.named_parameters()), args.readout_lr, False),
    ]
    if has_declare:
        specs.append((list(model.declare_head.named_parameters()), args.head_lr, False))
    groups: list[dict[str, Any]] = []
    warmup_frozen = []
    for named, base_lr, freeze in specs:
        if decoupled_wd:
            param_groups = decoupled_param_groups(named, lr=base_lr, weight_decay=args.weight_decay)
        else:
            param_groups = [{"params": [param for _, param in named], "lr": base_lr, "base_lr": base_lr}]
        if freeze:
            warmup_frozen.extend(range(len(groups), len(groups) + len(param_groups)))
        groups.extend(param_groups)
    return groups, warmup_frozen


def restore_train_optimizer(optimizer: Optimizer, state: dict[str, Any]) -> None:
    """Restore optimizer state and discard any serialized warmup role."""
    optimizer.load_state_dict(state)
    for group in optimizer.param_groups:
        group.pop("freeze_in_warmup", None)


def build_polish_optimizer(
    named_body: Iterable[tuple[str, Any]],
    *,
    lr: float,
    weight_decay: float,
    decoupled_wd: bool,
    fused: bool = False,
) -> Any:  # noqa: ANN401
    """Construct AdamW for polish body parameters, optionally decoupling weight decay or fusing on MPS."""
    torch = _torch()
    opt_kw = {"fused": True} if fused else {}
    if decoupled_wd:
        return torch.optim.AdamW(decoupled_param_groups(named_body, lr=lr, weight_decay=weight_decay), **opt_kw)
    return torch.optim.AdamW([param for _, param in named_body], lr=lr, weight_decay=weight_decay, **opt_kw)


class ModelEMA:
    """Exponential moving average over a fixed sequence of trainable parameters."""

    def __init__(self, params: Iterable[Any], decay: float) -> None:
        if not (0.0 < decay < 1.0):
            raise ValueError("EMA decay must lie strictly in (0, 1)")
        self.decay = float(decay)
        self._params = list(params)
        self.shadow = [p.detach().clone().float() for p in self._params]
        self.updates = 0

    def update(self) -> None:
        torch = _torch()
        self.updates += 1
        # Bias-corrected ramp during the first steps so early EMA does not lag initialization.
        eff = min(self.decay, (1.0 + self.updates) / (10.0 + self.updates))
        with torch.no_grad():
            for s, p in zip(self.shadow, self._params, strict=True):
                s.mul_(eff).add_(p.detach().float(), alpha=1.0 - eff)

    def state_dict(self) -> dict[str, Any]:
        return {
            "decay": self.decay,
            "updates": self.updates,
            "shadow": [s.detach().cpu().clone() for s in self.shadow],
        }

    def load_state_dict(self, state: dict[str, Any]) -> None:
        self.decay = float(state["decay"])
        self.updates = int(state["updates"])
        loaded = state["shadow"]
        if len(loaded) != len(self.shadow):
            raise ValueError("EMA shadow parameter count mismatch")
        for s, src in zip(self.shadow, loaded, strict=True):
            s.copy_(src.to(dtype=s.dtype, device=s.device))

    @contextmanager
    def apply(self) -> Iterator[None]:
        """Temporarily swap EMA weights into the tracked parameters, restoring on exit."""
        torch = _torch()
        backup = [p.detach().clone() for p in self._params]
        with torch.no_grad():
            for p, s in zip(self._params, self.shadow, strict=True):
                p.copy_(s.to(dtype=p.dtype, device=p.device))
        try:
            yield
        finally:
            with torch.no_grad():
                for p, b in zip(self._params, backup, strict=True):
                    p.copy_(b)


def apply_eval_context(ema: ModelEMA | None) -> AbstractContextManager[None]:
    """Return EMA weight-swap context when enabled, else a zero-cost no-op context."""
    return ema.apply() if ema is not None else nullcontext()


def hl_gauss_targets(targets: Any, *, num_classes: int = 204, sigma: float = 0.5) -> Any:  # noqa: ANN401
    """Convert integer class targets ``(N,)`` into normalized discrete Gaussian distributions ``(N, C)``.

    Preserves ordinal distance between neighboring signed-level bins while remaining
    compatible with standard 204-class softmax serving.
    """
    torch = _torch()
    if not math.isfinite(sigma) or sigma <= 0.0:
        raise ValueError("ordinal sigma must be finite and > 0")
    centers = torch.arange(num_classes, device=targets.device, dtype=torch.float32)[None, :]
    diff = centers - targets.to(dtype=torch.float32)[:, None]
    log_p = -0.5 * (diff / float(sigma)).square()
    return torch.softmax(log_p, dim=-1)


def soft_cross_entropy(logits: Any, target_probs: Any) -> Any:  # noqa: ANN401
    """Per-row cross-entropy ``-(target_probs * log_softmax(logits)).sum(-1)``."""
    torch = _torch()
    log_p = torch.log_softmax(logits.float(), dim=-1)
    return -(target_probs.to(dtype=log_p.dtype) * log_p).sum(dim=-1)


def value_ce(logits: Any, targets: Any, *, num_classes: int = 204, ordinal_sigma: float = 0.0) -> Any:  # noqa: ANN401
    """Per-leaf value CE: hard integer CE when ``ordinal_sigma <= 0``, else HL-Gauss soft CE."""
    if ordinal_sigma > 0.0:
        return soft_cross_entropy(logits, hl_gauss_targets(targets, num_classes=num_classes, sigma=ordinal_sigma))
    return _torch().nn.functional.cross_entropy(logits, targets, reduction="none")


def reply_seat_weights(leaf_scalars: Any, leaf_has_reply: Any) -> Any:  # noqa: ANN401
    """Exact inverse-multiplicity weights undoing the 3:2:1 reply-seat imbalance in ``leaf_batch``.

    ``leaf_scalars[:, 1] * 4`` equals ``n_trick`` (plays already committed in the trick):
    1 -> predicting 2nd seat's reply (appears 1x/trick, weight 2),
    2 -> predicting 3rd seat's reply (appears 2x/trick, weight 1),
    3 -> predicting 4th seat's reply (appears 3x/trick, weight 2/3).
    The constant factor 2 gives mean 1.0 over every complete trick (1+2+3=6 leaves) while
    staying strictly additive across microbatches.
    """
    torch = _torch()
    has = leaf_has_reply.to(dtype=torch.float32)
    mult = (leaf_scalars[:, 1].to(dtype=torch.float32) * 4.0).round().clamp_min(1.0)
    return torch.where(has > 0, (2.0 / mult) * has, torch.zeros_like(has))


def polish_lr_scale(step_i: int, total: int, *, warmup_shards: int = 0, min_lr_ratio: float = 0.0) -> float:
    """Shard-step LR multiplier: optional linear warmup followed by cosine decay to ``min_lr_ratio``."""
    if total <= 0:
        return 1.0
    if warmup_shards < 0:
        raise ValueError("warmup_shards must be nonnegative")
    if not (math.isfinite(min_lr_ratio) and 0.0 <= min_lr_ratio <= 1.0):
        raise ValueError("min_lr_ratio must be finite and in [0, 1]")
    if warmup_shards > 0 and step_i < warmup_shards:
        return (step_i + 1) / float(warmup_shards)
    decay_total = max(1, total - warmup_shards)
    progress = min(1.0, max(0.0, (step_i - warmup_shards) / float(decay_total)))
    cosine = 0.5 * (1.0 + math.cos(math.pi * progress))
    return min_lr_ratio + (1.0 - min_lr_ratio) * cosine


def shard_lr_scale(step_i: int, total: int, args: Any) -> float:  # noqa: ANN401
    """Match the plain cosine expression when warmup/floor are off, else delegate to ``polish_lr_scale``."""
    warmup_shards = int(getattr(args, "warmup_shards", 0))
    min_lr_ratio = float(getattr(args, "min_lr_ratio", 0.0))
    if warmup_shards or min_lr_ratio:
        return polish_lr_scale(step_i, total, warmup_shards=warmup_shards, min_lr_ratio=min_lr_ratio)
    return 0.5 * (1 + math.cos(math.pi * step_i / total))


DECLARE_REGRET_SCALE = 0.0090
SHUFFLE_ORDER_VERSION = "pcg64-epoch-v1"


def record_declare_run(declare_run: dict[str, Any], declare_data: Any) -> None:  # noqa: ANN401
    """Attach split and optional shuffle-order identity from ``JointLabelBatches`` to ``run['declare']``."""
    declare_run["split"] = declare_data.split
    if getattr(declare_data, "shuffle_seed", None) is not None:
        declare_run["shuffle_order"] = SHUFFLE_ORDER_VERSION
        declare_run["shuffle_seed"] = int(declare_data.shuffle_seed)


def parse_shuffle_lineage(lineage: dict[str, Any]) -> int | None:
    """Validate optional shuffle-order identity in exported declare lineage; fail closed if unknown."""
    order = lineage.get("shuffle_order")
    seed = lineage.get("shuffle_seed")
    if order is None and seed is None:
        return None
    if order != SHUFFLE_ORDER_VERSION or type(seed) is not int:
        raise ValueError("unsupported joint declaration shuffle lineage")
    return seed


def zero_safe_denom(n: Any) -> Any:  # noqa: ANN401
    """Zero-only denominator guard: preserves exact positive fractional weights, maps <=0 to 1.0."""
    torch = _torch()
    if torch.is_tensor(n):
        return torch.where(n > 0, n, torch.ones_like(n))
    return n if n > 0 else 1.0


def head_mean_denominator(n: Any, *, normalized: bool) -> Any:  # noqa: ANN401
    """Return the denominator for ``objective.head_mean`` (zero-only guard when corpus-normalized)."""
    if normalized:
        return zero_safe_denom(n)
    torch = _torch()
    return n.clamp_min(1.0) if torch.is_tensor(n) else max(n, 1.0)


def declare_regret_penalty(
    logits: Any,  # noqa: ANN401
    rows: list[dict[str, Any]],
    choice_idx: Any,  # noqa: ANN401
    *,
    regret_scale: float = DECLARE_REGRET_SCALE,
) -> Any:  # noqa: ANN401
    """Expected positive regret of predicted ballot probabilities against the chosen option."""
    if regret_scale <= 0.0:
        raise ValueError("regret_scale must be positive")
    torch = _torch()
    padded = torch.nn.utils.rnn.pad_sequence(
        [logits.new_tensor(row["values"]) for row in rows], batch_first=True, padding_value=0.0,
    )
    chosen_val = padded.gather(1, choice_idx[:, None])
    pos_regret = (chosen_val - padded).clamp_min(0.0)
    return (logits.softmax(dim=-1) * pos_regret).sum() / (len(rows) * float(regret_scale))


def batch_weighted_totals(batch: dict[str, Any]) -> dict[str, float]:
    """Compute corpus-weighted denominator sums for a full logical training batch."""
    w = np.asarray(batch["row_w"], dtype=np.float64)
    wl = w[batch["leaf_row"]]
    ends_m = np.asarray(batch["leaf_scalars"][:, 2], dtype=np.float64)
    has_m = np.asarray(batch["leaf_has_reply"], dtype=np.float64)
    return {
        "belief_n_wsum": float((w[:, 0, None, None] * batch["Y"]).sum(dtype=np.float64)),
        "rows_q_wsum": float(w[:, 1].sum(dtype=np.float64)),
        "rows_p_wsum": float(w[:, 2].sum(dtype=np.float64)),
        "leaves_wsum": float(wl[:, 3].sum(dtype=np.float64)),
        "ends_wsum": float((wl[:, 3] * ends_m).sum(dtype=np.float64)),
        "replies_wsum": float((wl[:, 4] * has_m).sum(dtype=np.float64)),
    }


def polish_objective_normalized(
    terms: tuple[Any, Any, Any],
    lw: Any,  # noqa: ANN401
    *,
    reply_weight: float,
    end: Any = None,  # noqa: ANN401
) -> Any:  # noqa: ANN401
    """Corpus-weight-normalized polish objective dividing weighted sums by weight sums."""
    v, r, has = terms
    if end is None:
        value = v.sum() / zero_safe_denom(lw[:, 0].sum())
    else:
        value = (v * end).sum() / zero_safe_denom((lw[:, 0] * end).sum())
    reply = r.sum() / zero_safe_denom((lw[:, 1] * has.float()).sum())
    return value + reply_weight * reply


def fit_value_temperature(logits: np.ndarray, targets: np.ndarray, *, lo: float = 0.25, hi: float = 4.0) -> float:
    """Fit a scalar softmax temperature minimizing NLL on calibration value logits."""
    z = np.asarray(logits, dtype=np.float64)
    y = np.asarray(targets, dtype=np.int64)
    if z.ndim != 2 or len(z) != len(y) or len(y) == 0:
        raise ValueError("logits (N, C) and targets (N,) must be non-empty and aligned")

    def nll(temp: float) -> float:
        scaled = z / temp
        scaled = scaled - scaled.max(axis=1, keepdims=True)
        lse = np.log(np.exp(scaled).sum(axis=1))
        chosen = scaled[np.arange(len(y)), y]
        return float((lse - chosen).mean())

    # Golden-section search in log-temperature space for smooth unimodal convergence.
    a, b = math.log(lo), math.log(hi)
    phi = (math.sqrt(5.0) - 1.0) / 2.0
    c = b - phi * (b - a)
    d = a + phi * (b - a)
    fc, fd = nll(math.exp(c)), nll(math.exp(d))
    for _ in range(40):
        if fc < fd:
            b, d, fd = d, c, fc
            c = b - phi * (b - a)
            fc = nll(math.exp(c))
        else:
            a, c, fc = c, d, fd
            d = a + phi * (b - a)
            fd = nll(math.exp(d))
    return float(math.exp(0.5 * (a + b)))
