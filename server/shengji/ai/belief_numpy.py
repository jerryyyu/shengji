"""NumPy runtime for the S17 history belief model (``train.belief_seq.HistoryBelief``).

One decision at a time: per hidden card copy, the probability that each
seat-relative receiver (next, partner, previous, kitty) holds it.  The module
imports only NumPy and the standard library at load time; the live featurizer
(``decision_inputs``) imports the engine-side feature code lazily.

Package (``.npz``): ``schema``, ``config`` and ``metadata`` (JSON strings) plus
one array per torch parameter under its ``state_dict`` name.  ``metadata``
carries the source checkpoint's sha256 and the calibration temperature.

The forward is the torch model specialised to one row:

* the history encoder runs on the actor's frame only, over the plays before the
  decision (``T = ply``); the encoder is causal and the cross-attention masks
  every slot at or after ``ply``, so the later tokens a training batch carries
  never reach a row and dropping them leaves the output unchanged;
* inputs are rounded through float16 exactly as the extract stores them.
"""
from __future__ import annotations

import functools
import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

try:
    from ._cwv_math import erf_array as _native_erf
except ImportError:
    _native_erf = None

SCHEMA = "shengji-belief-numpy-v1"
N_CARDS = 54
N_RECV = 4
SMOLGEN_COMPRESS = 8
LAYERNORM_EPS = 1e-5
PACKAGE_MAX_BYTES = 64 * 1024 * 1024
CONFIG_KEYS = ("d", "heads", "enc_layers", "xattn_layers", "x_hidden", "card_self_attn")


def _parse_smolgen_dim(config: Mapping[str, Any]) -> int:
    raw = config.get("smolgen_dim", 0)
    if type(raw) is not int or raw < 0:
        raise BeliefNumpyError(f"invalid smolgen_dim: {raw!r}")
    if raw > 0 and not config["card_self_attn"]:
        raise BeliefNumpyError("smolgen_dim requires card_self_attn=True")
    return raw


class BeliefNumpyError(ValueError):
    """The belief model or proposal could not be used."""


class BeliefPreparationTimeout(BeliefNumpyError):
    """The proposal exceeded its preparation time limit."""


def _ln(x: np.ndarray, w: np.ndarray, b: np.ndarray) -> np.ndarray:
    mu = x.mean(-1, keepdims=True)
    var = ((x - mu) ** 2).mean(-1, keepdims=True)
    return (x - mu) / np.sqrt(var + LAYERNORM_EPS) * w + b


def _gelu(x: np.ndarray) -> np.ndarray:
    erf = _native_erf if _native_erf is not None else np.vectorize(math.erf, otypes=[np.float64])
    return x * (1.0 + erf(x / math.sqrt(2.0)).astype(x.dtype, copy=False)) * 0.5


def _softmax(z: np.ndarray) -> np.ndarray:
    z = z - z.max(-1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(-1, keepdims=True)


def _attend(q: np.ndarray, k: np.ndarray, v: np.ndarray, heads: int,
            mask: np.ndarray | None, attn_bias: np.ndarray | None = None) -> np.ndarray:
    """Scaled dot-product attention over the last two axes, with optional leading batch axes."""
    L, d = q.shape[-2:]
    dh = d // heads
    qh = q.reshape(*q.shape[:-1], heads, dh).swapaxes(-3, -2)
    kh = k.reshape(*k.shape[:-1], heads, dh).swapaxes(-3, -2)
    vh = v.reshape(*v.shape[:-1], heads, dh).swapaxes(-3, -2)
    s = qh @ kh.swapaxes(-1, -2) / math.sqrt(dh)
    if attn_bias is not None:
        s = s + attn_bias
    if mask is not None:
        s = np.where(mask, s, -np.inf)
    return (_softmax(s) @ vh).swapaxes(-3, -2).reshape(*q.shape[:-2], L, d)


def expected_shapes(config: Mapping[str, Any], *, feature_dim: int, n_card_features: int,
                    n_token_float: int, n_row_card: int, max_plays: int) -> dict[str, tuple]:
    d = int(config["d"])
    xh = int(config["x_hidden"])
    out: dict[str, tuple] = {
        "card_id": (N_CARDS, d), "null_kv": (1, 1, d),
        "card_feat.weight": (d, n_card_features), "card_feat.bias": (d,),
        "att_proj.weight": (d, d),
        "tok_meta.weight": (d, 4 + 5 + n_token_float + 4), "tok_meta.bias": (d,),
        "trick_emb.weight": (25, d), "rel_emb.weight": (4, d), "pos_emb.weight": (max_plays, d),
        "enc_norm.weight": (d,), "enc_norm.bias": (d,),
        "x_mlp.0.weight": (xh, feature_dim + 4), "x_mlp.0.bias": (xh,),
        "x_mlp.2.weight": (xh, xh), "x_mlp.2.bias": (xh,),
        "x_logits.weight": (N_CARDS * N_RECV, xh), "x_logits.bias": (N_CARDS * N_RECV,),
        "x_to_q.weight": (d, xh), "x_to_q.bias": (d,),
        "row_card.weight": (d, n_row_card + N_RECV), "row_card.bias": (d,),
        "out.0.weight": (d,), "out.0.bias": (d,), "out.1.weight": (N_RECV, d),
        "out.1.bias": (N_RECV,),
    }
    for i in range(int(config["enc_layers"])):
        p = f"encoder.layers.{i}."
        out.update({p + "self_attn.in_proj_weight": (3 * d, d), p + "self_attn.in_proj_bias": (3 * d,),
                    p + "self_attn.out_proj.weight": (d, d), p + "self_attn.out_proj.bias": (d,),
                    p + "linear1.weight": (2 * d, d), p + "linear1.bias": (2 * d,),
                    p + "linear2.weight": (d, 2 * d), p + "linear2.bias": (d,),
                    p + "norm1.weight": (d,), p + "norm1.bias": (d,),
                    p + "norm2.weight": (d,), p + "norm2.bias": (d,)})
    for i in range(int(config["xattn_layers"])):
        out.update({f"kv.{i}.weight": (2 * d, d), f"kv.{i}.bias": (2 * d,),
                    f"xattn.{i}.q.weight": (d, d), f"xattn.{i}.q.bias": (d,),
                    f"xattn.{i}.o.weight": (d, d), f"xattn.{i}.o.bias": (d,),
                    f"ln_q.{i}.weight": (d,), f"ln_q.{i}.bias": (d,),
                    f"ff.{i}.0.weight": (d,), f"ff.{i}.0.bias": (d,),
                    f"ff.{i}.1.weight": (2 * d, d), f"ff.{i}.1.bias": (2 * d,),
                    f"ff.{i}.3.weight": (d, 2 * d), f"ff.{i}.3.bias": (d,)})
    if config["card_self_attn"]:
        out.update({"self_ln.weight": (d,), "self_ln.bias": (d,),
                    "self_attn.in_proj_weight": (3 * d, d), "self_attn.in_proj_bias": (3 * d,),
                    "self_attn.out_proj.weight": (d, d), "self_attn.out_proj.bias": (d,),
                    "self_ff.0.weight": (d,), "self_ff.0.bias": (d,),
                    "self_ff.1.weight": (2 * d, d), "self_ff.1.bias": (2 * d,),
                    "self_ff.3.weight": (d, 2 * d), "self_ff.3.bias": (d,)})
    smolgen_dim = _parse_smolgen_dim(config)
    if smolgen_dim > 0:
        heads = int(config["heads"])
        out.update({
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
        })
    return out


#: the input widths this runtime is built for (``train.belief_history`` /
#: ``train.belief_labels`` / ``train.belief_seq``); a package records them and
#: the loader refuses a package whose widths differ
DIMS = {"feature_dim": 1111, "n_card_features": 11, "n_token_float": 10, "n_row_card": 17,
        "max_plays": 100}


class BeliefNumpy:
    """A validated, read-only S17 belief model."""

    def __init__(self, config: Mapping[str, Any], weights: Mapping[str, np.ndarray],
                 metadata: Mapping[str, Any], dtype=np.float32):
        self.config = {k: config[k] for k in CONFIG_KEYS}
        self.smolgen_dim = _parse_smolgen_dim(config)
        if self.smolgen_dim > 0:
            self.config["smolgen_dim"] = self.smolgen_dim
        self.metadata = dict(metadata)
        self.temperature = float(self.metadata.get("temperature", 1.0))
        if not (0.1 <= self.temperature <= 10.0):
            raise BeliefNumpyError("temperature out of range")
        want = expected_shapes(self.config, **DIMS)
        if set(weights) != set(want):
            raise BeliefNumpyError(f"weights differ from the config: "
                                   f"missing {sorted(set(want) - set(weights))[:3]}, "
                                   f"extra {sorted(set(weights) - set(want))[:3]}")
        w = {}
        for k, shape in want.items():
            a = np.asarray(weights[k], dtype)
            if a.shape != shape or not np.isfinite(a).all():
                raise BeliefNumpyError(f"{k}: shape {a.shape} != {shape} or non-finite")
            # Shared package weights need immutable storage, even through ndarray.setflags.
            w[k] = np.ndarray(a.shape, dtype=a.dtype, buffer=a.tobytes(order="C"))
        self.w = w
        self.dtype = np.dtype(dtype)
        self._eye = {n: np.eye(n, dtype=dtype) for n in (4, 5)}
        self.d = int(self.config["d"])
        self.heads = int(self.config["heads"])
        self._smolgen_t = None
        if self.smolgen_dim > 0:
            self._smolgen_t = {}
            for k in ("smolgen_compress.weight", "smolgen_fc1.weight",
                      "smolgen_fc2.weight", "smolgen_out.weight"):
                t = np.ascontiguousarray(w[k].T)
                self._smolgen_t[k] = np.ndarray(t.shape, dtype=t.dtype, buffer=t.tobytes(order="C"))
        self.package_sha256: str | None = None

    def __deepcopy__(self, memo):
        # immutable (read-only weights): a bot snapshot shares it
        return self

    # ---------------------------------------------------------------- forward
    def _mha(self, prefix: str, x: np.ndarray, mask: np.ndarray | None,
             attn_bias: np.ndarray | None = None) -> np.ndarray:
        w = self.w
        d = self.d
        qkv = x @ w[prefix + "in_proj_weight"].T + w[prefix + "in_proj_bias"]
        out = _attend(qkv[..., :d], qkv[..., d:2 * d], qkv[..., 2 * d:], self.heads, mask,
                      attn_bias=attn_bias)
        return out @ w[prefix + "out_proj.weight"].T + w[prefix + "out_proj.bias"]

    def _smolgen_bias(self, x: np.ndarray, activation=_gelu) -> np.ndarray | None:
        """Board-dependent ``(..., heads, 54, 54)`` attention bias for card self-attention."""
        smolgen_dim = self.smolgen_dim
        if not smolgen_dim:
            return None
        w = self.w
        t = self._smolgen_t
        lead = x.shape[:-2]
        u = (x @ t["smolgen_compress.weight"]).reshape(*lead, N_CARDS * SMOLGEN_COMPRESS)
        u = activation(_ln(u @ t["smolgen_fc1.weight"] + w["smolgen_fc1.bias"],
                           w["smolgen_ln1.weight"], w["smolgen_ln1.bias"]))
        u = activation(_ln(u @ t["smolgen_fc2.weight"] + w["smolgen_fc2.bias"],
                           w["smolgen_ln2.weight"], w["smolgen_ln2.bias"]))
        u = u.reshape(*lead, self.heads, smolgen_dim)
        bias = u @ t["smolgen_out.weight"] + w["smolgen_out.bias"]
        return bias.reshape(*lead, self.heads, N_CARDS, N_CARDS)

    def encode_history(self, inp: Mapping[str, np.ndarray]) -> np.ndarray:
        """``(T, d)``: the actor-frame encoder states of the plays before the decision."""
        w = self.w
        ti = np.asarray(inp["tok_int"], np.int64)
        T = len(ti)
        if T == 0:
            return np.zeros((0, self.d), self.dtype)
        if T > DIMS["max_plays"]:
            raise BeliefNumpyError("too many plays")
        ce = self._card_table(inp)
        seat, pos, trick, lead = ti[:, 0], ti[:, 1], ti[:, 2], ti[:, 3]
        role = (seat - int(inp["banker"])) % 4
        f = self.dtype
        meta = np.concatenate([self._eye[4][pos], self._eye[5][lead],
                               np.asarray(inp["tok_f"], f), self._eye[4][role]], -1)
        x = (meta @ w["tok_meta.weight"].T + w["tok_meta.bias"] + w["trick_emb.weight"][trick]
             + np.asarray(inp["tok_cards"], f) @ ce
             + (np.asarray(inp["tok_att"], f) @ ce) @ w["att_proj.weight"].T
             + w["pos_emb.weight"][:T])
        x = x + w["rel_emb.weight"][(seat - int(inp["seat"])) % 4]
        causal = np.tril(np.ones((T, T), bool))
        for i in range(int(self.config["enc_layers"])):
            p = f"encoder.layers.{i}."
            x = x + self._mha(p + "self_attn.", _ln(x, w[p + "norm1.weight"], w[p + "norm1.bias"]),
                              causal)
            h = _ln(x, w[p + "norm2.weight"], w[p + "norm2.bias"])
            h = np.maximum(h @ w[p + "linear1.weight"].T + w[p + "linear1.bias"], 0.0)
            x = x + h @ w[p + "linear2.weight"].T + w[p + "linear2.bias"]
        return _ln(x, w["enc_norm.weight"], w["enc_norm.bias"])

    def _card_table(self, inp) -> np.ndarray:
        w = self.w
        return (w["card_id"] + np.asarray(inp["card_feat"], self.dtype) @ w["card_feat.weight"].T
                + w["card_feat.bias"])

    def logits(self, inp: Mapping[str, np.ndarray], enc: np.ndarray | None = None) -> np.ndarray:
        """``(54, 4)`` raw logits for one decision (``decision_inputs``)."""
        w = self.w
        d, h = self.d, self.heads
        if enc is None:
            enc = self.encode_history(inp)
        ce = self._card_table(inp)
        X = np.asarray(inp["X"], self.dtype)
        g = np.maximum(X @ w["x_mlp.0.weight"].T + w["x_mlp.0.bias"], 0.0)
        g = np.maximum(g @ w["x_mlp.2.weight"].T + w["x_mlp.2.bias"], 0.0)
        out = (g @ w["x_logits.weight"].T + w["x_logits.bias"]).reshape(N_CARDS, N_RECV)
        M = np.asarray(inp["M"], bool)
        rc = np.concatenate([np.asarray(inp["row_card"], self.dtype), M.astype(self.dtype)], -1)
        q = ce + rc @ w["row_card.weight"].T + w["row_card.bias"] + (
            g @ w["x_to_q.weight"].T + w["x_to_q.bias"])
        mem = np.concatenate([w["null_kv"][0], enc], 0)                      # T+1, d
        for i in range(int(self.config["xattn_layers"])):
            kv = mem @ w[f"kv.{i}.weight"].T + w[f"kv.{i}.bias"]
            qi = _ln(q, w[f"ln_q.{i}.weight"], w[f"ln_q.{i}.bias"])
            qi = qi @ w[f"xattn.{i}.q.weight"].T + w[f"xattn.{i}.q.bias"]
            a = _attend(qi, kv[:, :d], kv[:, d:], h, None)
            q = q + a @ w[f"xattn.{i}.o.weight"].T + w[f"xattn.{i}.o.bias"]
            f = _ln(q, w[f"ff.{i}.0.weight"], w[f"ff.{i}.0.bias"])
            f = _gelu(f @ w[f"ff.{i}.1.weight"].T + w[f"ff.{i}.1.bias"])
            q = q + f @ w[f"ff.{i}.3.weight"].T + w[f"ff.{i}.3.bias"]
        if self.config["card_self_attn"]:
            x = _ln(q, w["self_ln.weight"], w["self_ln.bias"])
            q = q + self._mha("self_attn.", x, None, attn_bias=self._smolgen_bias(x))
            f = _ln(q, w["self_ff.0.weight"], w["self_ff.0.bias"])
            f = _gelu(f @ w["self_ff.1.weight"].T + w["self_ff.1.bias"])
            q = q + f @ w["self_ff.3.weight"].T + w["self_ff.3.bias"]
        o = _ln(q, w["out.0.weight"], w["out.0.bias"])
        return out + o @ w["out.1.weight"].T + w["out.1.bias"]

    def marginals(self, inp: Mapping[str, np.ndarray]) -> np.ndarray:
        """``(54, 4)``: per hidden copy, a distribution over its feasible
        receivers (temperature applied); a card with no unknown copy is all zero."""
        M = np.asarray(inp["M"], bool)
        z = np.where(M, self.logits(inp).astype(np.float64) / self.temperature, -np.inf)
        top = z.max(-1, keepdims=True)
        top = np.where(np.isfinite(top), top, 0.0)
        e = np.where(M, np.exp(z - top), 0.0)
        s = e.sum(-1, keepdims=True)
        return np.where(s > 0, e / np.where(s > 0, s, 1.0), 0.0)


# ------------------------------------------------------------------ package

def save_package(path: str | os.PathLike, config: Mapping[str, Any],
                 weights: Mapping[str, np.ndarray], metadata: Mapping[str, Any]) -> str:
    """Write a package (validated by constructing it first); returns its sha256."""
    model = BeliefNumpy(config, weights, metadata)
    arrays = {f"w:{k}": np.asarray(v, np.float32) for k, v in weights.items()}
    arrays["schema"] = np.asarray(SCHEMA)
    arrays["config"] = np.asarray(json.dumps(model.config, sort_keys=True))
    arrays["metadata"] = np.asarray(json.dumps(dict(metadata, dims=DIMS), sort_keys=True))
    tmp = Path(str(path) + ".tmp")
    with open(tmp, "wb") as fh:
        np.savez(fh, **arrays)
    os.replace(tmp, path)
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_belief_numpy(path: str | os.PathLike, sha256: str | None = None,
                      dtype=np.float32) -> BeliefNumpy:
    """Load and validate a package; ``sha256`` (when given) must match its bytes."""
    p = Path(path)
    if p.stat().st_size > PACKAGE_MAX_BYTES:
        raise BeliefNumpyError("package too large")
    raw = p.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if sha256 is not None and digest != sha256:
        raise BeliefNumpyError(f"package sha256 {digest} != expected {sha256}")
    import io
    with np.load(io.BytesIO(raw), allow_pickle=False) as z:
        if str(z["schema"]) != SCHEMA:
            raise BeliefNumpyError(f"schema {z['schema']} != {SCHEMA}")
        config = json.loads(str(z["config"]))
        metadata = json.loads(str(z["metadata"]))
        if metadata.get("dims") != DIMS:
            raise BeliefNumpyError("package input widths differ from this runtime")
        weights = {k[2:]: z[k] for k in z.files if k.startswith("w:")}
    model = BeliefNumpy(config, weights, metadata, dtype=dtype)
    model.package_sha256 = digest
    return model


# ------------------------------------------------------------------ live inputs

def history_tokens(rnd, refusals: Sequence[Any] = ()) -> dict[str, np.ndarray]:
    """The round's plays so far as tokens (``train.belief_history`` columns),
    rebuilt from ``rnd.history`` and ``rnd.trick``.  A refused throw's attempt
    comes from the actor's refusal ledger (``ai.refusal.Refusal``)."""
    from collections import Counter
    from ..engine.cards import SUITS, TRUMP, points
    from ..rl.encode import CARD_INDEX
    from ..train.belief_history import N_TOKEN_FLOAT, _winner_so_far
    eff_order = tuple(SUITS) + (TRUMP,)
    o = rnd.ordering
    attempts = {(int(r.trick_index), int(r.seat)): tuple(r.attempted) for r in refusals}
    tricks = list(rnd.history) + ([rnd.trick] if rnd.trick is not None and rnd.trick.plays else [])
    ints, fs, cards, atts = [], [], [], []
    for t_index, trick in enumerate(tricks):
        lead_eff = o.eff_suit(trick.plays[0].cards[0])
        for pos, tp in enumerate(trick.plays):
            played = list(tp.cards)
            before = type(trick)(leader=trick.leader, plays=list(trick.plays[:pos]))
            after = type(trick)(leader=trick.leader, plays=list(trick.plays[:pos + 1]))
            prev_winner = _winner_so_far(before, o) if pos else None
            now_winner = _winner_so_far(after, o)
            attempted = attempts.get((t_index, int(tp.seat))) if pos == 0 else None
            failed = attempted is not None and Counter(attempted) != Counter(played)
            n_lead = sum(o.eff_suit(c) == lead_eff for c in played)
            f = np.zeros(N_TOKEN_FLOAT, np.float32)
            f[0] = len(played) / 8.0
            f[1] = n_lead / len(played)
            f[2] = all(o.eff_suit(c) == TRUMP for c in played)
            f[3] = pos > 0 and n_lead < len(played)
            f[4] = pos > 0 and now_winner == tp.seat
            if prev_winner is not None:
                f[5] = (prev_winner - tp.seat) % 4 == 2
                f[6] = (prev_winner - tp.seat) % 2 == 1
            f[7] = sum(points(c) for c in played) / 25.0
            f[8] = sum(points(c) for p in trick.plays[:pos] for c in p.cards) / 50.0
            f[9] = failed
            c = np.zeros(N_CARDS, np.float32)
            for code in played:
                c[CARD_INDEX[code]] += 1
            a = np.zeros(N_CARDS, np.float32)
            if failed:
                for code in attempted:
                    a[CARD_INDEX[code]] += 1
            ints.append((int(tp.seat), pos, t_index, eff_order.index(lead_eff)))
            fs.append(f)
            cards.append(c)
            atts.append(a)
    T = len(ints)
    return {"tok_int": np.asarray(ints, np.int64).reshape(T, 4),
            # the extract stores token floats at float16
            "tok_f": np.asarray(fs, np.float16).astype(np.float32).reshape(T, N_TOKEN_FLOAT),
            "tok_cards": np.asarray(cards, np.float32).reshape(T, N_CARDS),
            "tok_att": np.asarray(atts, np.float32).reshape(T, N_CARDS)}


@functools.lru_cache(maxsize=65)
def _live_card_features(trump_suit: str | None, trump_rank: str) -> np.ndarray:
    from ..engine.cards import Ordering
    from ..train.belief_history import card_features

    values = card_features(Ordering(trump_suit, trump_rank)).astype(np.float16).astype(np.float32)
    return np.frombuffer(values.tobytes(), dtype=values.dtype).reshape(values.shape)


def decision_inputs(rnd, seat: int, refusals: Sequence[Any] = (), mem=None, *,
                    reuse_card_features: bool = True) -> dict[str, Any]:
    """Everything the model reads at one live decision, plus the residual
    bookkeeping a world sampler needs: ``n_c`` (unknown copies per card),
    ``sizes`` (unknown slots per receiver) and ``K`` (pinned copies per card and
    receiver, placed with their holder in every world)."""
    from ..train.belief_eval import known_counts
    from ..train.belief_labels import (actor_memory, belief_features, feasible_mask,
                                       hidden_counts, receiver_sizes)
    from ..train.belief_seq import row_card_planes
    if mem is None:
        mem = actor_memory(rnd, seat, refusals)
    x = belief_features(rnd, seat, refusals, mem=mem).astype(np.float16).astype(np.float32)
    K = known_counts(x[None])[0]
    n_c = hidden_counts(mem) - K.sum(-1)
    sizes = receiver_sizes(rnd, seat, mem).astype(np.int64) - K.sum(0)
    if (n_c < 0).any() or (sizes < 0).any():
        raise BeliefNumpyError("pinned copies exceed the hidden copies or a receiver")
    M = feasible_mask(rnd, seat, mem) & (n_c > 0)[:, None] & (sizes > 0)[None, :]
    if reuse_card_features:
        card_feat = _live_card_features(rnd.ordering.trump_suit, rnd.ordering.trump_rank).copy()
    else:
        from ..train.belief_history import card_features
        card_feat = card_features(rnd.ordering).astype(np.float16).astype(np.float32)
    inp = history_tokens(rnd, refusals)
    inp.update({
        "card_feat": card_feat,
        "banker": None if rnd.banker is None else int(rnd.banker), "seat": int(seat),
        "X": np.concatenate([x, sizes.astype(np.float32) / 25.0]),
        "row_card": row_card_planes(x[None])[0], "M": M,
        "n_c": n_c, "sizes": sizes, "K": K,
    })
    return inp


def belief_memory(rnd, seat: int, refusals: Sequence[Any], *, declarations: bool = False):
    """Build the proposal's actor memory, including optional overcalled shows."""
    from ..train.belief_labels import actor_memory
    mem = actor_memory(rnd, seat, refusals)
    if declarations:
        from .declaration_pins import pin_prior_declarations
        pin_prior_declarations(mem, rnd, seat)
    return mem


# ------------------------------------------------------------------ served proposal

#: the proposal's identity in a recipe: the marginals, projected to the receiver
#: sizes, drawn copy by copy under Hall's condition (sizes, voids, pins exact)
PROPOSAL = "s17-marginals-sinkhorn-hall-v1"
#: the same proposal with the capacity-aware draw
#: (`train.belief_seq.sample_worlds_capacity`): each copy's receiver weights
#: are scaled by open slots over expected remaining demand, so a receiver its
#: likely copies under-fill is not filled at the end with whatever is left
PROPOSAL_CAPACITY = "s17-marginals-sinkhorn-hall-capacity-v1"
#: the same proposal with the faithful draw
#: (`train.belief_seq.sample_worlds_faithful`): several plain batches, of which
#: the worlds whose mean best matches the projection are kept, so the worlds'
#: receiver frequencies track the projection instead of drifting on the copies
#: placed last
PROPOSAL_FAITHFUL = "s17-marginals-sinkhorn-hall-faithful-v1"
#: the slow-preparation threshold for featurization, forward and projection;
#: the legacy proposal treats this threshold as a fallback trigger
PREP_SECONDS = 0.25

_CODES: list[str] | None = None


def _codes() -> list[str]:
    global _CODES
    if _CODES is None:
        from ..rl.encode import CARD_INDEX
        _CODES = sorted(CARD_INDEX, key=CARD_INDEX.get)
    return _CODES


def draw_mask(inp: Mapping[str, Any], rnd, seat: int, forbidden: Mapping | None) -> np.ndarray:
    """``inp["M"]`` with every forbidden (card, seat) receiver removed."""
    M = np.array(inp["M"], bool)
    if not forbidden:
        return M
    from ..rl.encode import CARD_INDEX
    for (other, _suit), codes in forbidden.items():
        rel = (int(other) - int(seat)) % 4
        if rel == 0:
            raise BeliefNumpyError("a draw constraint names the acting seat")
        for code in codes:
            M[CARD_INDEX[code], rel - 1] = False
    return M


def _condition_accepted_throws(mask, rnd, seat):
    from ..rl.encode import CARD_INDEX
    from .history_legality import accepted_throw_forbidden

    for other, codes in accepted_throw_forbidden(rnd, seat, _codes()).items():
        receiver = (other - seat) % 4 - 1
        mask[[CARD_INDEX[code] for code in codes], receiver] = False


def _condition_single_refusals(inp, mask, rnd, seat, refusals):
    """Restrict a unique hidden witness of a refused throw of singles.

    A higher in-suit single must have been in an opponent's hand when the
    throw was refused. If no played, owned or pinned card can explain the
    notice and only one single-copy code can, that copy cannot be buried or
    held by the thrower. General refusal consistency still uses the engine.
    """
    from ..engine.combos import decompose
    from .refusal import plays_since

    ordering = rnd.ordering
    codes = _codes()
    for refusal in refusals:
        if len(refusal.forced) != 1 or any(
            component.pair_len for component in decompose(list(refusal.attempted), ordering).components
        ):
            continue
        forced, = refusal.forced
        suit, level = ordering.eff_suit(forced), ordering.level(forced)
        beating_rows = [i for i, code in enumerate(codes)
                        if ordering.eff_suit(code) == suit and ordering.level(code) > level]
        opponents = [other for other in range(4) if other != refusal.seat]
        allowed_receivers = [(other - seat) % 4 - 1 for other in opponents if other != seat]
        played = plays_since(rnd, refusal.trick_index)
        beating_cards = {codes[i] for i in beating_rows}
        if (any(beating_cards.intersection(played[other]) for other in opponents)
                or (seat in opponents and beating_cards.intersection(rnd.hands[seat]))
                or inp["K"][np.ix_(beating_rows, allowed_receivers)].any()):
            continue
        candidates = [i for i in beating_rows if inp["n_c"][i] and mask[i, allowed_receivers].any()]
        if len(candidates) == 1:
            i, = candidates
            if inp["n_c"][i] == 1:
                mask[i, [r for r in range(N_RECV) if r not in allowed_receivers]] = False


def apply_draw_conditioning(inp, mask, rnd, seat, refusals, *, singles, throws):
    """Restrict the proposal mask in place before projecting the marginals."""
    if throws:
        _condition_accepted_throws(mask, rnd, seat)
    if singles and refusals:
        _condition_single_refusals(inp, mask, rnd, seat, refusals)


def _apply_receiver_exclusions(mask, exclusions):
    """Apply the receipt's removed (card index, receiver index) edges."""
    if not isinstance(exclusions, list) or len(exclusions) > mask.size:
        raise BeliefNumpyError("invalid belief receiver exclusions")
    for pair in exclusions:
        if (not isinstance(pair, list) or len(pair) != 2
                or any(type(i) is not int for i in pair)):
            raise BeliefNumpyError("invalid belief receiver exclusion")
        card, receiver = pair
        if not (0 <= card < N_CARDS and 0 <= receiver < N_RECV and mask[card, receiver]):
            raise BeliefNumpyError("belief receiver exclusion is outside the available mask")
        mask[card, receiver] = False


def _native_plain_draw(P, n_c, M, sizes, W, rng):
    """`train.belief_seq.sample_worlds` through its compiled kernel when it
    takes these arrays (the same worlds and generator stream), else itself."""
    from ..train import belief_seq
    from ..train.pv_native import belief_sample_worlds
    out = belief_sample_worlds(P, n_c, M, sizes, W, rng)
    return belief_seq.sample_worlds(P, n_c, M, sizes, W, rng) if out is None else out


class BeliefProposal:
    """One decision's world proposal for ``ai.history_legality``'s ``propose``
    hook: ``(rnd, seat, mem) -> (hands, buried)`` with ``hands`` a dict over the
    three other seats (the shape of ``MCBot._sample_hands``).

    The marginals are computed once (at construction); worlds are drawn
    ``batch`` at a time and handed out one per call.  Every world places each
    unknown copy on a receiver the public facts allow, fills every receiver to
    its size, keeps the public pins with their holders and the actor's own
    burial when it is known.  ``capacity`` selects the capacity-aware draw
    (``PROPOSAL_CAPACITY``) and ``faithful`` the faithful draw
    (``PROPOSAL_FAITHFUL``); both off, the draw is ``PROPOSAL``'s, unchanged.
    ``declarations`` also pins cards from overcalled declarations.
    Errors propagate: the caller falls back."""

    #: the faithful draw is off for a proposal that predates the option
    faithful = False

    def __init__(self, model: BeliefNumpy, rnd, seat: int, refusals: Sequence[Any] = (), *,
                 seed: int, batch: int, forbidden: Mapping | None = None,
                 check_budget=None, capacity: bool = False, native: bool = False,
                 declarations: bool = False, faithful: bool = False,
                 condition_single_refusals: bool = False, condition_accepted_throws: bool = False,
                 replay_receiver_exclusions: list | None = None, prep_telemetry: bool = False):
        from ..train.belief_seq import project_sizes
        import time
        t0 = time.perf_counter()
        if check_budget is not None:
            check_budget()
        self.rnd, self.seat = rnd, int(seat)
        self.declarations = bool(declarations)
        mem = belief_memory(rnd, seat, refusals, declarations=self.declarations)
        self.inp = decision_inputs(rnd, seat, refusals, mem=mem)
        if check_budget is not None:
            check_budget()
        P = model.marginals(self.inp)
        # the model's own prediction, before the draw's masking and projection
        # (read by the belief log, never by the draw)
        self.P = P
        # the model reads the public mask; the draw also honours the forbidden
        # cards (``ai.history_legality.draw_constraints``: {(seat, effective
        # suit): codes}) by masking those receivers after the model
        if check_budget is not None:
            check_budget()
        self.kitty_hidden = bool(self.inp["M"][:, 3].any()) or int(self.inp["sizes"][3]) > 0
        mask = draw_mask(self.inp, rnd, seat, forbidden)
        self._unconditioned_mask = None
        if condition_single_refusals or condition_accepted_throws:
            self._unconditioned_mask = mask.copy()
            apply_draw_conditioning(self.inp, mask, rnd, seat, refusals,
                                    singles=condition_single_refusals, throws=condition_accepted_throws)
        if replay_receiver_exclusions is not None:
            _apply_receiver_exclusions(mask, replay_receiver_exclusions)
        self.inp, self.M = self._draw_inputs(self.inp, mask)
        P = np.where(self.M, P, 0.0)
        self.Q = project_sizes(P, self.inp["n_c"], self.inp["sizes"], self.M)
        if check_budget is not None:
            check_budget()
        self.rng = np.random.default_rng(int(seed))
        self.batch = int(batch)
        self.capacity = bool(capacity)
        self.faithful = bool(faithful)
        if self.capacity and self.faithful:
            raise BeliefNumpyError("the capacity and faithful draws are exclusive")
        #: draw the plain proposal through `train.pv_native.belief_sample_worlds`
        #: (the same worlds and generator stream, compiled)
        self.native = bool(native)
        self.queue: list = []
        self.drawn = 0
        self.prep_seconds = time.perf_counter() - t0
        if self.prep_seconds > PREP_SECONDS and not prep_telemetry:
            raise BeliefPreparationTimeout(f"belief preparation took {self.prep_seconds:.3f}s")
        if prep_telemetry and check_budget is not None:
            check_budget()

    def preparation_fields(self, prefix="belief"):
        return {f"{prefix}_prep_ms": round(1e3 * self.prep_seconds, 3),
                f"{prefix}_prep_slow": int(self.prep_seconds > PREP_SECONDS)}

    def _draw_inputs(self, inp, mask):
        """Residual draw inputs after the model has read the visible position."""
        return inp, mask

    def draw_constraints_receipt(self) -> dict | None:
        """Extra inputs for a versioned draw beyond the receiver mask."""
        return None

    def _draw_world_counts(self) -> np.ndarray:
        """Draw batches of free-copy counts before restoring public pins."""
        from ..train import belief_seq
        inp = self.inp
        if self.faithful:
            draw = belief_seq.sample_worlds_faithful
            if self.native:
                draw = functools.partial(draw, draw=_native_plain_draw)
        elif self.capacity:
            draw = belief_seq.sample_worlds_capacity
        else:
            draw = belief_seq.sample_worlds
        W = None
        if self.native and not self.capacity and not self.faithful:
            from ..train.pv_native import belief_sample_worlds, is_reference_belief_draw
            if is_reference_belief_draw(draw):
                W = belief_sample_worlds(self.Q, inp["n_c"], self.M, inp["sizes"],
                                         self.batch, self.rng)
        if W is None:
            W = draw(self.Q, inp["n_c"], self.M, inp["sizes"], self.batch, self.rng)
        return W

    def _refill(self) -> None:
        inp, rnd, seat = self.inp, self.rnd, self.seat
        codes = _codes()
        idx = np.arange(N_CARDS)
        K = inp["K"]
        for w in self._draw_world_counts():
            hands = {}
            for rel in (1, 2, 3):
                cnt = w[:, rel - 1].astype(np.int64) + K[:, rel - 1]
                hands[(seat + rel) % 4] = [codes[c] for c in np.repeat(idx, cnt)]
            if self.kitty_hidden:
                cnt = w[:, 3].astype(np.int64) + K[:, 3]
                buried = [codes[c] for c in np.repeat(idx, cnt)]
            else:
                buried = list(rnd.buried)
            self.queue.append((hands, buried))
        self.queue.reverse()

    def __call__(self, rnd, seat, mem):
        if rnd is not self.rnd or int(seat) != self.seat:
            raise BeliefNumpyError("a proposal serves the decision it was built for")
        if not self.queue:
            self._refill()
        self.drawn += 1
        return self.queue.pop()


# ------------------------------------------------------------------ belief log

#: the compact snapshot's version: ``rows`` is the 54-bit mask (hex) of the
#: cards with a hidden copy, ``p`` the base64 of their marginals (row-major,
#: four receivers -- next, partner, previous, kitty -- per card) quantised to
#: uint8 as ``round(255 * p)``
SNAPSHOT_VERSION = 1
SNAPSHOT_SCALE = 255


def encode_snapshot(P: np.ndarray) -> dict[str, Any]:
    """The marginals ``P`` (54 x 4) as a compact JSON object."""
    import base64
    P = np.asarray(P, np.float64)
    if P.shape != (N_CARDS, N_RECV):
        raise BeliefNumpyError("a snapshot is the 54 x 4 marginals")
    rows = np.flatnonzero(P.sum(-1) > 0)
    mask = sum(1 << int(i) for i in rows)
    q = np.clip(np.rint(P[rows] * SNAPSHOT_SCALE), 0, SNAPSHOT_SCALE).astype(np.uint8)
    return {"v": SNAPSHOT_VERSION, "rows": f"{mask:014x}",
            "p": base64.b64encode(q.tobytes()).decode("ascii")}


def decode_snapshot(snapshot: Mapping[str, Any]) -> np.ndarray:
    """The (54 x 4) marginals of an ``encode_snapshot`` object, dequantised;
    a card without a hidden copy is all zero."""
    import base64
    if not isinstance(snapshot, Mapping) or snapshot.get("v") != SNAPSHOT_VERSION:
        raise BeliefNumpyError("unknown belief snapshot version")
    mask = int(snapshot["rows"], 16)
    rows = [i for i in range(N_CARDS) if mask >> i & 1]
    if mask >> N_CARDS:
        raise BeliefNumpyError("snapshot row mask names a card beyond the deck")
    q = np.frombuffer(base64.b64decode(snapshot["p"], validate=True), np.uint8)
    if q.size != N_RECV * len(rows):
        raise BeliefNumpyError("snapshot payload does not match its row mask")
    P = np.zeros((N_CARDS, N_RECV))
    P[rows] = q.reshape(len(rows), N_RECV) / SNAPSHOT_SCALE
    return P


def snapshot_summary(P: np.ndarray, n_c: np.ndarray) -> dict[str, Any]:
    """Per-copy means over the hidden copies: the entropy (bits) of a copy's
    receiver distribution and the mass of its most likely receiver."""
    P = np.asarray(P, np.float64)
    n = np.asarray(n_c, np.float64)
    live = (P.sum(-1) > 0) & (n > 0)
    copies = float(n[live].sum())
    if copies == 0:
        return {"belief_entropy_bits": 0.0, "belief_top_mass": 0.0, "belief_hidden_copies": 0}
    p = P[live]
    logs = np.log2(np.where(p > 0, p, 1.0))
    entropy = -(p * logs).sum(-1)
    return {"belief_entropy_bits": round(float((n[live] * entropy).sum() / copies), 4),
            "belief_top_mass": round(float((n[live] * p.max(-1)).sum() / copies), 4),
            "belief_hidden_copies": int(copies)}


def log_fields(proposal: BeliefProposal) -> dict[str, Any]:
    """The belief-log record fields of one built proposal: the snapshot of
    the model's marginals, its summary and enabled proposal options."""
    fields = {"belief_snapshot": encode_snapshot(proposal.P),
              **snapshot_summary(proposal.P, proposal.inp["n_c"])}
    if proposal.capacity:
        fields["belief_proposal"] = PROPOSAL_CAPACITY
    if proposal.faithful:
        fields["belief_proposal"] = PROPOSAL_FAITHFUL
    if proposal.declarations:
        fields["belief_declarations"] = 1
    constraints = proposal.draw_constraints_receipt()
    if constraints is not None:
        fields.setdefault("belief_proposal", PROPOSAL)
        fields["belief_draw_constraints"] = constraints
    if proposal._unconditioned_mask is not None:
        # The model snapshot precedes draw conditioning. Record even an empty
        # change so the replay can distinguish it from an unversioned draw.
        fields["belief_receiver_exclusions"] = np.argwhere(
            proposal._unconditioned_mask & ~proposal.M).tolist()
    return fields
