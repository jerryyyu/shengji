"""S17: a history-input belief model (offline, tier-i DEV).

The #1002 models (``belief_eval``) read one summary row per decision and
plateau near +4% hands log-loss over production's sampler.  This model adds the
ORDERED play history (``belief_history``): who led what, who followed with
what, who was winning when, which throws were refused.

Architecture (``HistoryBelief``):

* **cards** -- a per-round card table: a learned id embedding plus the card's
  role under this round's trump (``belief_history.CARD_FEATURES``);
* **history encoder** -- each play is a token (the card table summed over its
  cards, the refused-throw cards, its public play facts, the seat relative to
  the actor and to the banker, the trick and position); a causal transformer
  encodes the round once per actor frame (4 frames), so a decision at ply ``p``
  reads encoder states ``< p`` only;
* **row context** -- an MLP over the #1002 summary row (``belief_labels``
  features) plus the residual receiver sizes; it also emits direct
  ``54 x 4`` logits (the h256x2 baseline lives inside the model);
* **card queries** -- one query per card (card table + the card's own row
  planes + its feasible mask + the row context) cross-attends to the actor's
  history (plus an always-visible null slot), then a self-attention over the 54
  cards, and adds ``4`` logits per card to the direct ones.

``--no-history`` keeps the same network with every history slot masked (null
only): the ablation that isolates what the play ORDER adds.

Training/eval reuse ``belief_eval``'s target, metrics and baselines exactly:
unknown copies only (``residualize``), per-copy cross-entropy over the feasible
receivers, temperature on calib, log-loss / true-holder mass / ECE vs the
production sampler's smoothed marginals and the uniform reference, deal
bootstrap CIs.  Added here: a per-trick table, the permuted-label control, and
**sampled worlds** -- legal worlds drawn from the model's marginals (every hidden
copy placed, receiver sizes and void masks honoured by a Hall-condition
sequential sampler) scored by v83's card agreement.

``train --init`` warm-starts from a served NumPy package (or a checkpoint this
trainer wrote): the architecture is the package's, its input widths must be
the training data's, and the run records the package's sha256, temperature and
calib loss before any update. With ``--belief-head-only`` and ``--init-sha256`` only the
layers mapping row/card states to belief logits are updated.

CLI: ``python -m shengji.train.belief_seq {train,evaluate,latency}``.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
import queue
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from .belief_eval import (SUBSETS, copy_terms, deal_bootstrap, fit_scalar, masked_softmax,
                          mean_ll, permute_within_strata, reliability, residualize,
                          sampler_probs, strata_of, summarize, uniform_probs)
from .belief_history import MAX_PLAYS, N_CARD_FEATURES, N_TOKEN_FLOAT
from .belief_history import SCHEMA as HIST_SCHEMA
from .belief_labels import FEATURE_BLOCKS, FEATURE_DIM, KITTY, N_RECV, PHASES, ROLES, phase_of_trick

N_CARDS = 54
ROW_KEYS = ("X", "Y", "M", "sizes", "trick", "role", "deal")
EVAL_KEYS = ROW_KEYS + ("S", "S_n", "decision", "cluster")
HIST_KEYS = ("row_round", "row_ply", "row_seat", "tok_int", "tok_f", "tok_cards", "tok_att",
             "round_n", "card_feat", "banker")
#: the 54-wide planes of the summary row a card query reads for its own card
_OBS_PLANES = 9                                   # hand, played rel0..3, trick 0..2, unseen
_CARD_BLOCKS = ("own_kitty", "declared_cards", "pinned_rel1", "pinned_rel2", "pinned_rel3",
                "throw_unplayed_rel1", "throw_unplayed_rel2", "throw_unplayed_rel3")
N_ROW_CARD = _OBS_PLANES + len(_CARD_BLOCKS)
EPS = 1e-12


class BeliefSeqError(ValueError):
    pass


def _block_at(name: str) -> int:
    at = 0
    for block, width in FEATURE_BLOCKS:
        if block == name:
            return at
        at += width
    raise BeliefSeqError(f"no block {name}")


_ROW_CARD_IDX = np.concatenate(
    [np.arange(_OBS_PLANES * N_CARDS)]
    + [np.arange(_block_at(b), _block_at(b) + N_CARDS) for b in _CARD_BLOCKS])


def row_card_planes(X: np.ndarray) -> np.ndarray:
    """``(N, 54, N_ROW_CARD)``: each card's own entries of the summary row."""
    return np.asarray(X[:, _ROW_CARD_IDX], np.float32).reshape(len(X), N_ROW_CARD, N_CARDS
                                                               ).transpose(0, 2, 1)


# ------------------------------------------------------------------ data

def extract_entries(dirs: Sequence[str], split: str, *, exclude_seed_windows=()) -> list[dict[str, Any]]:
    """Every chunk of ``split`` with its history file (and both sha256s)."""
    out = []
    for d in dirs:
        man = json.loads((Path(d) / "manifest.json").read_text())
        hman = json.loads((Path(d) / "hist" / "manifest.json").read_text())
        if hman.get("schema") != HIST_SCHEMA:
            raise BeliefSeqError(f"{d}: no history extract")
        if hman["source_extract_manifest_sha256"] != hashlib.sha256(
                (Path(d) / "manifest.json").read_bytes()).hexdigest():
            raise BeliefSeqError(f"{d}: history was built from another extract")
        for c in man["chunks"]:
            e = c["files"].get(split)
            if e is None:
                continue
            out.append({"path": str(Path(d) / e["file"]), "sha256": e["sha256"],
                        "rows": int(e["rows"]), "hist": str(Path(d) / "hist" / e["file"]),
                        "hist_sha256": hman["files"][e["file"]], "dir": d,
                        "exclude_seed_windows": exclude_seed_windows})
    return out


class _Verified:
    def __init__(self):
        self.seen: set[str] = set()
        self.lock = threading.Lock()

    def read(self, path: str, sha: str) -> bytes:
        b = Path(path).read_bytes()
        with self.lock:
            fresh = path not in self.seen
        if fresh:
            if hashlib.sha256(b).hexdigest() != sha:
                raise BeliefSeqError(f"{path}: sha256 mismatch")
            with self.lock:
                self.seen.add(path)
        return b


def seed_keep(arrays, windows):
    """Exclude all rows of a deal when any of its cached seeds is reserved."""
    if "seed" not in arrays or "deal" not in arrays:
        raise BeliefSeqError("seed exclusions require seed and deal metadata")
    seeds, deals = arrays["seed"], arrays["deal"]
    if (seeds.ndim != 1 or seeds.shape != deals.shape
            or seeds.dtype.kind not in "iu" or np.any(seeds < 0)
            or deals.dtype.kind not in "iu" or np.any(deals < 0)):
        raise BeliefSeqError("seed exclusions require valid per-row seed metadata")
    excluded = np.zeros(len(seeds), dtype=bool)
    for lo, hi in windows:
        excluded |= (seeds >= lo) & (seeds < hi)
    return ~np.isin(deals, deals[excluded])


def load_part(entry: Mapping[str, Any], keys: Sequence[str], verified: _Verified, *,
              sampler_rows_only: bool = False, include_source_rows: bool = False, source_seed_windows=()) -> dict[str, np.ndarray]:
    """One chunk's rows (residualized: unknown copies only) joined with its
    history; round arrays keep their chunk-local indices."""
    with np.load(io.BytesIO(verified.read(entry["path"], entry["sha256"]))) as z:
        part = {k: z[k] for k in keys}
        keep = np.ones(len(part["X"]), dtype=bool)
        source_rows = None
        if source_seed_windows:
            source_keep = seed_keep(z, source_seed_windows)
            if source_keep.shape != keep.shape:
                raise BeliefSeqError("seed metadata row count differs from features")
            source_rows = np.flatnonzero(source_keep)
            keep &= source_keep
        if entry.get("exclude_seed_windows"):
            selected = seed_keep(z, entry["exclude_seed_windows"])
            if selected.shape != keep.shape:
                raise BeliefSeqError("seed metadata row count differs from features")
            keep &= selected
    with np.load(io.BytesIO(verified.read(entry["hist"], entry["hist_sha256"]))) as z:
        hist = {k: z[k] for k in HIST_KEYS}
    n = len(part["X"])
    if n != entry["rows"] or len(hist["row_round"]) != n:
        raise BeliefSeqError(f"{entry['path']}: row count mismatch with manifest/history")
    if part["X"].shape[1] != FEATURE_DIM:
        raise BeliefSeqError("feature width differs")
    part.update({k: hist[k] for k in ("row_round", "row_ply", "row_seat")})
    part["_dir"] = np.full(n, entry["dir"], dtype=object)
    if sampler_rows_only:
        keep &= part["S_n"] > 0
    if not keep.all():
        part = {k: v[keep] for k, v in part.items()}
    if include_source_rows:
        part["source_row"] = np.flatnonzero(keep if source_rows is None else keep[source_rows])
        part["source_count"] = n if source_rows is None else len(source_rows)
    if len(part["X"]):
        residualize(part)
        if np.any((part["Y"] > 0) & ~part["M"]):
            raise BeliefSeqError("a true holder is outside the feasible mask")
        # the actor of a row is the seat of the play it is about to make
        tok_seat = hist["tok_int"][part["row_round"], part["row_ply"], 0]
        if np.any(tok_seat != part["row_seat"]):
            raise BeliefSeqError("history token seat differs from the row's actor")
    part["_rounds"] = {k: hist[k] for k in ("tok_int", "tok_f", "tok_cards", "tok_att", "round_n",
                                           "card_feat", "banker")}
    return part


def concat_parts(parts: Sequence[dict]) -> dict[str, Any]:
    """Rows of several parts with their rounds renumbered into one table."""
    rows: dict[str, list] = {}
    rounds: dict[str, list] = {}
    base = 0
    for p in parts:
        for k, v in p.items():
            if k == "_rounds":
                continue
            rows.setdefault(k, []).append(v + base if k == "row_round" else v)
        for k, v in p["_rounds"].items():
            rounds.setdefault(k, []).append(v)
        base += len(p["_rounds"]["round_n"])
    out = {k: np.concatenate(v) for k, v in rows.items()}
    out["_rounds"] = {k: np.concatenate(v) for k, v in rounds.items()}
    return out


def round_batches(part: Mapping[str, Any], rounds_per_batch: int, rng: np.random.Generator | None,
                  row_frac: float = 1.0):
    """Index batches ``(round ids, row ids)``: whole rounds, shuffled when ``rng``."""
    rr = part["row_round"]
    order = np.argsort(rr, kind="stable")
    uniq, starts = np.unique(rr[order], return_index=True)
    ends = np.append(starts[1:], len(order))
    ids = np.arange(len(uniq))
    if rng is not None:
        ids = rng.permutation(ids)
    for i in range(0, len(ids), rounds_per_batch):
        sel = ids[i:i + rounds_per_batch]
        rows = np.concatenate([order[starts[j]:ends[j]] for j in sel])
        if row_frac < 1.0 and rng is not None:
            rows = rows[rng.random(len(rows)) < row_frac]
            if not len(rows):
                continue
        yield uniq[sel], np.sort(rows)


def make_batch(part: Mapping[str, Any], round_ids: np.ndarray, rows: np.ndarray,
               no_history: bool = False) -> dict[str, np.ndarray]:
    """Numpy tensors for one batch (rounds renumbered 0..R-1)."""
    R = part["_rounds"]
    local = {int(r): i for i, r in enumerate(round_ids)}
    T = int(max(1, R["round_n"][round_ids].max()))
    X = np.asarray(part["X"][rows], np.float32)
    sizes = part["sizes"][rows].astype(np.float32)
    return {
        "tok_int": R["tok_int"][round_ids, :T].astype(np.int64),
        "tok_f": R["tok_f"][round_ids, :T].astype(np.float32),
        "tok_cards": R["tok_cards"][round_ids, :T].astype(np.float32),
        "tok_att": R["tok_att"][round_ids, :T].astype(np.float32),
        "card_feat": R["card_feat"][round_ids].astype(np.float32),
        "banker": R["banker"][round_ids].astype(np.int64),
        "X": np.concatenate([X, sizes / 25.0], axis=1),
        "row_card": row_card_planes(X),
        "M": part["M"][rows],
        "Y": part["Y"][rows].astype(np.float32),
        "rr": np.asarray([local[int(r)] for r in part["row_round"][rows]], np.int64),
        "seat": part["row_seat"][rows].astype(np.int64),
        "ply": (np.zeros(len(rows), np.int64) if no_history
                else part["row_ply"][rows].astype(np.int64)),
    }


# ------------------------------------------------------------------ model

SMOLGEN_COMPRESS = 8
SMOLGEN_WEIGHT_NAMES = (
    "smolgen_compress.weight",
    "smolgen_fc1.weight", "smolgen_fc1.bias",
    "smolgen_ln1.weight", "smolgen_ln1.bias",
    "smolgen_fc2.weight", "smolgen_fc2.bias",
    "smolgen_ln2.weight", "smolgen_ln2.bias",
    "smolgen_out.weight", "smolgen_out.bias",
)


def build_model(*, d: int = 64, heads: int = 4, enc_layers: int = 1, xattn_layers: int = 2,
                x_hidden: int = 256, card_self_attn: bool = True, smolgen_dim: int = 0):
    import torch
    from torch import nn
    if type(smolgen_dim) is not int or smolgen_dim < 0:
        raise ValueError("smolgen_dim must be a non-negative integer")
    if smolgen_dim > 0 and not card_self_attn:
        raise ValueError("smolgen_dim requires card_self_attn=True")

    class Attn(nn.Module):
        """Multi-head attention with separately supplied (precomputed) K/V."""

        def __init__(self):
            super().__init__()
            self.q = nn.Linear(d, d)
            self.o = nn.Linear(d, d)

        def forward(self, x, k, v, mask=None):
            B, L, _ = x.shape
            h = heads
            q = self.q(x).view(B, L, h, d // h).transpose(1, 2)
            out = torch.nn.functional.scaled_dot_product_attention(q, k, v, attn_mask=mask)
            return self.o(out.transpose(1, 2).reshape(B, L, d))

    # Opaque to torch.compile: the per-frame row counts are data, so tracing
    # this loop would specialise (and recompile) on every batch's counts.
    @torch.compiler.disable
    def frame_sdpa(qq, k, v, counts, vis):
        """Cross-attention of frame-sorted rows on their own frame's K/V.

        ``qq`` is ``(B, 54, d)`` with rows sorted by frame, ``k``/``v`` are
        ``(F, h, T+1, d/h)``, ``counts`` the rows per frame (``F``) and ``vis``
        ``(B, T+1)`` each sorted row's visible keys.  Each frame's rows run as
        one SDPA call with ``n * 54`` queries, so a frame's K/V is read in place
        instead of being copied once per row."""
        L = qq.shape[1]
        h = heads
        cl = counts.tolist()
        outs = []
        # split/unbind, not slicing: their backward is one cat/stack, where a
        # slice's backward would zero-fill and add a full-size gradient per frame
        for n, qf, mf, kf, vf in zip(cl, qq.split(cl), vis.split(cl), k.unbind(0), v.unbind(0)):
            if not n:
                continue
            qf = qf.reshape(1, n * L, h, d // h).transpose(1, 2)
            mf = mf[:, None, :].expand(n, L, mf.shape[1]).reshape(1, 1, n * L, -1)
            o = torch.nn.functional.scaled_dot_product_attention(qf, kf[None], vf[None], attn_mask=mf)
            outs.append(o.transpose(1, 2).reshape(n, L, d))
        return torch.cat(outs, 0)

    class HistoryBelief(nn.Module):
        def __init__(self):
            super().__init__()
            #: frame-grouped cross-attention (``frame_sdpa``); a runtime switch,
            #: not part of ``config`` or the state_dict: both paths share weights
            self.grouped_xattn = False
            self.config = dict(d=d, heads=heads, enc_layers=enc_layers, xattn_layers=xattn_layers,
                               x_hidden=x_hidden, card_self_attn=card_self_attn)
            if smolgen_dim > 0:
                self.config["smolgen_dim"] = smolgen_dim
            self.card_id = nn.Parameter(torch.randn(N_CARDS, d) * 0.1)
            self.card_feat = nn.Linear(N_CARD_FEATURES, d)
            self.att_proj = nn.Linear(d, d, bias=False)
            self.tok_meta = nn.Linear(4 + 5 + N_TOKEN_FLOAT + 4, d)
            self.trick_emb = nn.Embedding(25, d)
            self.rel_emb = nn.Embedding(4, d)
            self.pos_emb = nn.Embedding(MAX_PLAYS, d)
            layer = nn.TransformerEncoderLayer(d, heads, 2 * d, dropout=0.0, batch_first=True,
                                               norm_first=True)
            self.encoder = nn.TransformerEncoder(layer, enc_layers, enable_nested_tensor=False)
            self.enc_norm = nn.LayerNorm(d)
            self.null_kv = nn.Parameter(torch.zeros(1, 1, d))
            self.x_mlp = nn.Sequential(nn.Linear(FEATURE_DIM + 4, x_hidden), nn.ReLU(),
                                       nn.Linear(x_hidden, x_hidden), nn.ReLU())
            self.x_logits = nn.Linear(x_hidden, N_CARDS * N_RECV)
            self.x_to_q = nn.Linear(x_hidden, d)
            self.row_card = nn.Linear(N_ROW_CARD + N_RECV, d)
            self.kv = nn.ModuleList(nn.Linear(d, 2 * d) for _ in range(xattn_layers))
            self.xattn = nn.ModuleList(Attn() for _ in range(xattn_layers))
            self.ln_q = nn.ModuleList(nn.LayerNorm(d) for _ in range(xattn_layers))
            self.ff = nn.ModuleList(nn.Sequential(nn.LayerNorm(d), nn.Linear(d, 2 * d), nn.GELU(),
                                                  nn.Linear(2 * d, d)) for _ in range(xattn_layers))
            if card_self_attn:
                self.self_ln = nn.LayerNorm(d)
                self.self_attn = nn.MultiheadAttention(d, heads, batch_first=True)
                self.self_ff = nn.Sequential(nn.LayerNorm(d), nn.Linear(d, 2 * d), nn.GELU(),
                                             nn.Linear(2 * d, d))
                if smolgen_dim > 0:
                    self.smolgen_compress = nn.Linear(d, SMOLGEN_COMPRESS, bias=False)
                    self.smolgen_fc1 = nn.Linear(N_CARDS * SMOLGEN_COMPRESS, smolgen_dim)
                    self.smolgen_ln1 = nn.LayerNorm(smolgen_dim)
                    self.smolgen_fc2 = nn.Linear(smolgen_dim, heads * smolgen_dim)
                    self.smolgen_ln2 = nn.LayerNorm(heads * smolgen_dim)
                    self.smolgen_out = nn.Linear(smolgen_dim, N_CARDS * N_CARDS)
                    # Zero-initialize the final projection so initial attention logits match the control.
                    nn.init.zeros_(self.smolgen_out.weight)
                    nn.init.zeros_(self.smolgen_out.bias)
            self.out = nn.Sequential(nn.LayerNorm(d), nn.Linear(d, N_RECV))

        def _smolgen_bias(self, x):
            """Board-dependent ``(B, heads, 54, 54)`` additive bias for card self-attention."""
            B = x.shape[0]
            u = self.smolgen_compress(x).reshape(B, N_CARDS * SMOLGEN_COMPRESS)
            u = nn.functional.gelu(self.smolgen_ln1(self.smolgen_fc1(u)))
            u = nn.functional.gelu(self.smolgen_ln2(self.smolgen_fc2(u)))
            u = u.view(B, heads, smolgen_dim)
            return self.smolgen_out(u).view(B, heads, N_CARDS, N_CARDS)

        def forward(self, b):
            R, T = b["tok_int"].shape[:2]
            ce = self.card_id[None] + self.card_feat(b["card_feat"])          # R,54,d
            ti = b["tok_int"]
            seat, pos, trick, lead = ti[..., 0], ti[..., 1], ti[..., 2], ti[..., 3]
            role = (seat - b["banker"][:, None]) % 4
            meta = torch.cat([nn.functional.one_hot(pos, 4).float(),
                              nn.functional.one_hot(lead, 5).float(), b["tok_f"],
                              nn.functional.one_hot(role, 4).float()], -1)
            base = (self.tok_meta(meta) + self.trick_emb(trick)
                    + torch.bmm(b["tok_cards"], ce) + self.att_proj(torch.bmm(b["tok_att"], ce))
                    + self.pos_emb.weight[:T][None])                          # R,T,d
            frames = torch.arange(4, device=base.device)
            rel = (seat[:, None, :] - frames[None, :, None]) % 4               # R,4,T
            tok = (base[:, None] + self.rel_emb(rel)).reshape(R * 4, T, d)
            causal = torch.triu(torch.ones(T, T, dtype=torch.bool, device=base.device), 1)
            enc = self.enc_norm(self.encoder(tok, mask=causal, is_causal=True))  # R*4,T,d
            # rows
            g = self.x_mlp(b["X"])
            B = g.shape[0]
            q = (ce[b["rr"]] + self.row_card(torch.cat([b["row_card"], b["M"].float()], -1))
                 + self.x_to_q(g)[:, None])                                   # B,54,d
            frame = b["rr"] * 4 + b["seat"]
            # key t is visible to a row iff t < ply; slot 0 is the always-visible null
            steps = torch.arange(T, device=base.device)
            visible = torch.cat([torch.ones(B, 1, dtype=torch.bool, device=base.device),
                                 steps[None, :] < b["ply"][:, None]], 1)       # B,T+1
            h = heads
            if self.grouped_xattn:
                q = self._xattn_grouped(q, enc, frame, visible, R, T)
            else:
                mask = visible[:, None, None, :]                               # B,1,1,T+1
                for i in range(len(self.xattn)):
                    kv = self.kv[i](torch.cat([self.null_kv.expand(R * 4, 1, d), enc], 1))  # R*4,T+1,2d
                    kv = kv[frame]                                            # B,T+1,2d
                    k, v = kv.split(d, -1)
                    k = k.view(B, T + 1, h, d // h).transpose(1, 2)
                    v = v.view(B, T + 1, h, d // h).transpose(1, 2)
                    q = q + self.xattn[i](self.ln_q[i](q), k, v, mask)
                    q = q + self.ff[i](q)
            if hasattr(self, "self_attn"):
                x = self.self_ln(q)
                if hasattr(self, "smolgen_out"):
                    bias = self._smolgen_bias(x).reshape(B * h, N_CARDS, N_CARDS).to(x.dtype)
                    q = q + self.self_attn(x, x, x, attn_mask=bias, need_weights=False)[0]
                else:
                    q = q + self.self_attn(x, x, x, need_weights=False)[0]
                q = q + self.self_ff(q)
            # the output heads stay fp32 under a bf16 autocast (a no-op in fp32)
            with torch.autocast("cpu", enabled=False):
                return (self.x_logits(g.float()).view(B, N_CARDS, N_RECV)
                        + self.out(q.float()))

        def _xattn_grouped(self, q, enc, frame, visible, R, T):
            """The cross-attention stack with rows grouped by frame: the same
            weights and per-row math as the per-row path (equal up to the
            summation order of the K/V gradients), without materialising each
            row's frame K/V."""
            F = R * 4
            h = heads
            order = torch.argsort(frame, stable=True)
            counts = torch.bincount(frame, minlength=F)
            vis = visible[order]
            qs = q[order]
            for i in range(len(self.xattn)):
                kv = self.kv[i](torch.cat([self.null_kv.expand(F, 1, d), enc], 1))  # F,T+1,2d
                k, v = kv.split(d, -1)
                k = k.reshape(F, T + 1, h, d // h).transpose(1, 2).contiguous()
                v = v.reshape(F, T + 1, h, d // h).transpose(1, 2).contiguous()
                att = self.xattn[i]
                qq = att.q(self.ln_q[i](qs))
                qs = qs + att.o(frame_sdpa(qq, k, v, counts, vis))
                qs = qs + self.ff[i](qs)
            return qs[torch.argsort(order)]

    return HistoryBelief()


def to_torch(b: Mapping[str, np.ndarray]):
    import torch
    return {k: torch.from_numpy(np.ascontiguousarray(v)) for k, v in b.items()}


def batch_loss(model, tb, *, bf16: bool = False, kitty_weight: float = 1.0):
    """Summed per-copy cross-entropy and the copy count.  ``bf16`` runs the
    forward under a CPU bf16 autocast; the logits come back fp32 and the
    mask, log-softmax and sum stay fp32 (as do the parameters and optimizer).
    ``kitty_weight`` scales the copies whose true holder is the kitty, in the
    loss and in the count, so the mean stays a per-copy average."""
    import torch
    with torch.autocast("cpu", dtype=torch.bfloat16, enabled=bf16):
        logits = model(tb)
    logits = logits.float().masked_fill(~tb["M"], -1e9)
    logp = torch.log_softmax(logits, -1)
    y = tb["Y"]
    if kitty_weight != 1.0:
        w = torch.ones(N_RECV, dtype=y.dtype)
        w[KITTY] = kitty_weight
        y = y * w
    return -(y * logp).sum(), y.sum()


def compile_forward(model):
    """``torch.compile`` of ``model`` with dynamic shapes (R, T and B vary per
    batch).  The returned wrapper shares ``model``'s parameters; save
    ``model.state_dict()``, never the wrapper's (its keys carry ``_orig_mod.``).
    Dynamo errors raise instead of falling back to eager."""
    import torch
    import torch._dynamo
    torch._dynamo.config.suppress_errors = False
    return torch.compile(model, dynamic=True)


def apply_speed_flags(model, args):
    """``(forward callable, bf16)`` for ``--grouped-xattn``/``--bf16``/``--compile``;
    every flag off returns ``model`` itself."""
    model.grouped_xattn = bool(getattr(args, "grouped_xattn", False))
    fwd = compile_forward(model) if getattr(args, "compile", False) else model
    return fwd, bool(getattr(args, "bf16", False))


def speed_segment(args, epoch: int, buffer: int, *, inferred: bool = False) -> dict:
    """One training segment's numerical recipe: the speed flags (and threads)
    in force from ``(epoch, buffer)`` on.  ``args`` is a Namespace or a saved
    ``vars(args)`` dict; ``inferred`` marks a segment reconstructed from a
    checkpoint written before segments were recorded (its flags were off)."""
    a = args if isinstance(args, Mapping) else vars(args)
    seg = {"start_epoch": int(epoch), "start_buffer": int(buffer),
           "grouped_xattn": bool(a.get("grouped_xattn", False)), "bf16": bool(a.get("bf16", False)),
           "compile": bool(a.get("compile", False)), "threads": a.get("threads"),
           "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    if inferred:
        seg["inferred"] = True
    return seg


def _segment_text(seg: Mapping[str, Any]) -> str:
    return (f"grouped_xattn={int(seg['grouped_xattn'])} bf16={int(seg['bf16'])} "
            f"compile={int(seg['compile'])} threads={seg['threads']}")


def n_params(model) -> int:
    return int(sum(p.numel() for p in model.parameters()))


#: the architecture of a fresh model when neither ``--init`` nor a flag sets it
DEFAULT_ARCH = {"d": 64, "heads": 4, "enc_layers": 1, "xattn_layers": 2, "x_hidden": 256,
                "card_self_attn": True}


def trainer_dims() -> dict[str, int]:
    """The input widths this trainer builds, under ``ai.belief_numpy.DIMS``'s names."""
    return {"feature_dim": FEATURE_DIM, "n_card_features": N_CARD_FEATURES,
            "n_token_float": N_TOKEN_FLOAT, "n_row_card": N_ROW_CARD, "max_plays": MAX_PLAYS}


def load_init(path: str) -> dict[str, Any]:
    """A warm start's weights, architecture and identity.

    ``path`` is a served NumPy package (``.npz``; this is the inverse of
    ``belief_sampler.export``: the package's float32 arrays under their
    ``state_dict`` names) or a checkpoint this trainer wrote (``best.pt`` /
    ``checkpoint.pt``).  A package is validated by the serving loader itself
    (schema, input widths, shapes, finite weights, temperature range).

    Returns ``kind`` (``package``/``checkpoint``), ``sha256`` of the file,
    ``config``, ``weights`` (name -> float32 array), ``dims`` (the input widths
    the weights were built for) and ``temperature`` (the package's
    calibration temperature; None for a checkpoint)."""
    from ..ai.belief_numpy import CONFIG_KEYS, BeliefNumpyError, load_belief_numpy
    if str(path).endswith(".npz"):
        try:
            pkg = load_belief_numpy(path, dtype=np.float32)
        except (BeliefNumpyError, KeyError) as exc:
            raise BeliefSeqError(f"--init {path}: not a belief package: {exc}") from exc
        return {"kind": "package", "path": str(path), "sha256": pkg.package_sha256,
                "config": dict(pkg.config), "weights": {k: np.array(v) for k, v in pkg.w.items()},
                "dims": dict(pkg.metadata["dims"]), "temperature": pkg.temperature}
    import torch
    raw = Path(path).read_bytes()
    saved = torch.load(io.BytesIO(raw), weights_only=False, map_location="cpu")
    if not isinstance(saved, Mapping) or "model" not in saved or "config" not in saved:
        raise BeliefSeqError(f"--init {path}: not a belief_seq checkpoint (no model/config)")
    config = {k: saved["config"][k] for k in CONFIG_KEYS}
    if saved["config"].get("smolgen_dim", 0):
        config["smolgen_dim"] = int(saved["config"]["smolgen_dim"])
    weights = {k: v.detach().cpu().float().numpy() for k, v in saved["model"].items()}
    # a checkpoint records no widths: its weight shapes are checked against this trainer's
    return {"kind": "checkpoint", "path": str(path), "sha256": hashlib.sha256(raw).hexdigest(),
            "config": config, "weights": weights, "dims": trainer_dims(), "temperature": None}


def check_init_identity(init: Mapping[str, Any], dirs: Sequence[str]) -> None:
    """Refuse a warm start whose inputs are not the training data's: the
    package's input widths must be this trainer's, its weights the shapes its
    config implies at those widths, and every data dir's label extract must be
    the schema, width and feature blocks this trainer reads (the history
    extract's schema is checked by ``extract_entries``)."""
    from ..ai.belief_numpy import expected_shapes
    from .belief_labels import SCHEMA as LABELS_SCHEMA
    dims = trainer_dims()
    if init["dims"] != dims:
        raise BeliefSeqError(f"--init input widths {init['dims']} differ from this trainer's {dims}")
    want = expected_shapes(init["config"], **dims)
    got = {k: tuple(v.shape) for k, v in init["weights"].items()}
    if got != want:
        bad = sorted(set(got) ^ set(want)) or sorted(k for k in want if got[k] != want[k])
        raise BeliefSeqError(f"--init weights differ from its config at this trainer's widths: "
                             f"{bad[:3]}")
    blocks = [[b, w] for b, w in FEATURE_BLOCKS]
    for d in dirs:
        man = json.loads((Path(d) / "manifest.json").read_text())
        ident = (man.get("schema"), man.get("feature_dim"),
                 [list(x) for x in man.get("feature_blocks") or []])
        if ident != (LABELS_SCHEMA, dims["feature_dim"], blocks):
            raise BeliefSeqError(f"{d}: label extract (schema {ident[0]}, feature_dim {ident[1]}) "
                                 f"is not the features the --init model reads")


def resolve_arch(args, init_config: Mapping[str, Any] | None) -> dict[str, Any]:
    """The model architecture: the ``--init`` package's (an architecture flag
    that disagrees with it is refused), else the flags over ``DEFAULT_ARCH``.
    Writes the resolved values back to ``args`` so the saved ``args`` are
    complete."""
    flags = {"d": args.d, "heads": args.heads, "enc_layers": args.enc_layers,
             "xattn_layers": args.xattn_layers, "x_hidden": args.x_hidden,
             "card_self_attn": None if args.no_card_self_attn is None else not args.no_card_self_attn}
    given = {k: v for k, v in flags.items() if v is not None}
    if init_config is not None:
        arch = {k: init_config[k] for k in DEFAULT_ARCH}
        clash = {k: (v, arch[k]) for k, v in given.items() if v != arch[k]}
        if clash:
            raise BeliefSeqError("architecture flags conflict with --init (flag, package): "
                                 + ", ".join(f"{k}={a}/{b}" for k, (a, b) in clash.items()))
    else:
        arch = {**DEFAULT_ARCH, **given}
    args.d, args.heads, args.enc_layers = arch["d"], arch["heads"], arch["enc_layers"]
    args.xattn_layers, args.x_hidden = arch["xattn_layers"], arch["x_hidden"]
    args.no_card_self_attn = not arch["card_self_attn"]
    return arch


def apply_init(model, init: Mapping[str, Any], *, allow_missing_smolgen: bool = False) -> None:
    """Load ``init``'s weights into ``model`` (strict: same names and shapes).

    When ``allow_missing_smolgen`` is True and ``model`` has Smolgen layers while ``init`` does
    not, every non-Smolgen weight must match strictly and the added Smolgen projection stays
    zero-initialized so initial outputs match ``init``."""
    import torch
    sd = model.state_dict()
    w = init["weights"]
    missing = set(sd) - set(w)
    extra = set(w) - set(sd)
    if extra or (missing and not (allow_missing_smolgen and missing == set(SMOLGEN_WEIGHT_NAMES))):
        raise BeliefSeqError(f"--init weights differ from the model: "
                             f"{sorted(missing | extra)[:3]}")
    new = {}
    for k, ref in sd.items():
        if k in missing:
            new[k] = ref.detach().clone()
            continue
        if tuple(w[k].shape) != tuple(ref.shape):
            raise BeliefSeqError(f"--init {k}: shape {tuple(w[k].shape)} != {tuple(ref.shape)}")
        new[k] = torch.from_numpy(np.array(w[k], np.float32)).to(ref.dtype)
    model.load_state_dict(new, strict=True)


# ------------------------------------------------------------------ streaming

class Stream:
    """The train split: chunks in a seeded order per epoch, loaded ahead by
    threads, pooled ``buffer_chunks`` at a time, cut into shuffled whole-round
    batches.  ``permute`` re-permutes labels+masks within (trick, role) strata
    inside each buffer (the permuted control: no real (input, label) pair)."""

    def __init__(self, entries, *, verified: _Verified, threads: int, buffer_chunks: int,
                 rounds_per_batch: int, row_frac: float, no_history: bool, permute: bool):
        self.entries = list(entries)
        self.verified = verified
        self.threads = threads
        self.buffer_chunks = buffer_chunks
        self.rounds_per_batch = rounds_per_batch
        self.row_frac = row_frac
        self.no_history = no_history
        self.permute = permute
        self.rows = sum(e["rows"] for e in self.entries)

    def order(self, seed: int, epoch: int) -> list[int]:
        return np.random.default_rng([seed, epoch]).permutation(len(self.entries)).tolist()

    def batches(self, seed: int, epoch: int, start_buffer: int = 0, prefetch: int = 6):
        """Yield batches from ``start_buffer``; close the iterator when stopping early.

        Closing waits for already submitted chunk reads and releases loader threads.
        """
        order = self.order(seed, epoch)
        groups = [order[i:i + self.buffer_chunks] for i in range(0, len(order), self.buffer_chunks)]
        q: queue.Queue = queue.Queue(maxsize=prefetch)
        done = object()
        stopped = threading.Event()

        def offer(item):
            while not stopped.is_set():
                try:
                    q.put(item, timeout=0.1)
                    return True
                except queue.Full:
                    pass
            return False

        def produce():
            try:
                with ThreadPoolExecutor(self.threads) as ex:
                    pending = []
                    gi = start_buffer
                    def submit(g):
                        return [ex.submit(load_part, self.entries[j], ROW_KEYS, self.verified)
                                for j in groups[g]]
                    if gi < len(groups):
                        pending = submit(gi)
                    while gi < len(groups) and not stopped.is_set():
                        parts = [f.result() for f in pending]
                        if gi + 1 < len(groups):
                            pending = submit(gi + 1)
                        cat = concat_parts(parts)
                        rng = np.random.default_rng([seed, epoch, gi])
                        if self.permute:
                            perm = permute_within_strata(strata_of(cat["trick"], cat["role"]),
                                                         int(rng.integers(2 ** 31)))
                            cat["Y"], cat["M"] = cat["Y"][perm], cat["M"][perm]
                        for rids, rows in round_batches(cat, self.rounds_per_batch, rng,
                                                        self.row_frac):
                            if stopped.is_set() or not offer(
                                    (gi, make_batch(cat, rids, rows, self.no_history))):
                                return
                        gi += 1
                offer(done)
            except BaseException as exc:
                offer(exc)
        th = threading.Thread(target=produce, daemon=True, name="belief-batch-loader")
        th.start()
        try:
            while True:
                item = q.get()
                if item is done:
                    break
                if isinstance(item, BaseException):
                    raise item
                yield item
        finally:
            stopped.set()
            th.join()


#: calib/test row selections: ``sampler`` keeps the rows where the production
#: sampler was drawn (``S_n > 0``; the sampler-relative metrics need them),
#: ``all`` keeps every row of the split (for extracts without sampler draws)
EVAL_ROWS = ("sampler", "all")


def load_eval(dirs, split, verified, *, max_rows: int | None = None, seed: int = 0,
              threads: int = 4, log=print, rows: str = "sampler",
              exclude_seed_windows=()) -> dict[str, Any]:
    """Calib/test rows with history: where the sampler was drawn (as
    ``belief_eval``) for ``rows="sampler"``, every row for ``rows="all"``.
    The split's chunks (deals) are the extract's either way; ``max_rows``
    subsamples whole chunks, seeded.  An empty selection is refused."""
    if rows not in EVAL_ROWS:
        raise BeliefSeqError(f"eval rows {rows!r} not in {EVAL_ROWS}")
    sampler_only = rows == "sampler"
    entries = extract_entries(dirs, split, exclude_seed_windows=exclude_seed_windows)
    if max_rows is not None:
        rng = np.random.default_rng(seed)
        picked, n = [], 0
        # sampler rows are ~1/4 of a chunk's rows
        budget = max_rows * 4 if sampler_only else max_rows
        for i in rng.permutation(len(entries)):
            if n >= budget:
                break
            picked.append(entries[i])
            n += entries[i]["rows"]
        entries = picked
    with ThreadPoolExecutor(threads) as ex:
        parts = list(ex.map(lambda e: load_part(e, EVAL_KEYS, verified,
                                                sampler_rows_only=sampler_only), entries))
    parts = [p for p in parts if len(p["X"])]
    if not parts:
        raise BeliefSeqError(f"{split}: no {rows} rows selected from {len(entries)} chunks of "
                             f"{list(dirs)}" + (" (no sampler-drawn rows; --eval-rows all "
                                                "selects every row)" if sampler_only else ""))
    out = concat_parts(parts)
    log(f"[data] {split}: {len(out['X'])} {rows} rows, {len(np.unique(out['deal']))} deals, "
        f"{len(out['_rounds']['round_n'])} rounds", flush=True)
    return out


def predict_logits(model, part, *, no_history: bool, rounds_per_batch: int = 32) -> np.ndarray:
    import torch
    out = np.empty((len(part["X"]), N_CARDS, N_RECV), np.float32)
    model.eval()
    with torch.no_grad():
        for rids, rows in round_batches(part, rounds_per_batch, None):
            out[rows] = model(to_torch(make_batch(part, rids, rows, no_history))).numpy()
    return out


# ------------------------------------------------------------------ legal worlds from marginals

_SUBSETS = np.array([[(s >> r) & 1 for r in range(N_RECV)] for s in range(16)], bool)   # 16,4
_SUB_OF = np.array([[(t & ~s) == 0 for t in range(16)] for s in range(16)], bool)        # S,t: t ⊆ S


def project_sizes(P: np.ndarray, n_c: np.ndarray, sizes: np.ndarray, M: np.ndarray,
                  iters: int = 20) -> np.ndarray:
    """Sinkhorn: rescale receiver columns so expected copies per receiver equal
    its size, rows staying distributions over the feasible receivers."""
    P = np.where(M, np.maximum(P, 1e-9), 0.0)
    P = P / np.maximum(P.sum(-1, keepdims=True), EPS)
    for _ in range(iters):
        col = (P * n_c[:, None]).sum(0)
        scale = np.where(col > 0, sizes / np.maximum(col, EPS), 1.0)
        P = P * scale[None]
        P = P / np.maximum(P.sum(-1, keepdims=True), EPS)
    return P


def sample_worlds(P: np.ndarray, n_c: np.ndarray, M: np.ndarray, sizes: np.ndarray, W: int,
                  rng: np.random.Generator) -> np.ndarray:
    """``(W, 54, 4)`` copy counts: W legal worlds.  Every hidden copy is placed on
    a feasible receiver, every receiver gets exactly its size.  Copies are drawn
    one at a time (a random order per call) from ``P`` restricted to the
    receivers that keep the rest completable (Hall's condition over the 16
    receiver subsets). If no model mass remains, use uniform completable mass."""
    if not np.isfinite(P).all() or (P < 0).any():
        raise BeliefSeqError("world probabilities must be finite and nonnegative")
    copies = np.repeat(np.arange(N_CARDS), n_c.astype(np.int64))
    copies = copies[rng.permutation(len(copies))]
    types = (M[copies] * (1 << np.arange(N_RECV))).sum(-1)                      # per copy
    tc = np.bincount(types, minlength=16).astype(np.int64)
    cap = np.broadcast_to(sizes.astype(np.int64), (W, N_RECV)).copy()
    out = np.zeros((W, N_CARDS, N_RECV), np.int16)
    eye = np.eye(N_RECV, dtype=np.int64)
    for c, t in zip(copies, types):
        tc[t] -= 1
        need = _SUB_OF.astype(np.int64) @ tc                                      # 16
        capS = (cap[:, None, :] - eye[None]) @ _SUBSETS.T.astype(np.int64)       # W,4,16
        ok = (capS >= need[None, None]).all(-1) & M[c][None] & (cap > 0)          # W,4
        w = np.where(ok, P[c][None], 0.0)
        if not ok.any(-1).all():
            raise BeliefSeqError("no completable receiver (infeasible state)")
        # Normalize relative to the largest remaining mass, not an absolute
        # epsilon: tiny but positive feasible mass must still sum to one.
        peak = w.max(-1, keepdims=True)
        w = np.where(peak > 0, w / np.where(peak > 0, peak, 1), ok)
        cdf = np.cumsum(w, -1)
        cdf /= cdf[:, -1:]
        u = rng.random(W)[:, None]
        # Right-open bins skip leading zero mass even when u is exactly zero.
        # The normalized terminal CDF is one; never clip an invalid index.
        r = (cdf <= u).sum(-1)
        if (r >= N_RECV).any() or not ok[np.arange(W), r].all():
            raise BeliefSeqError("categorical draw selected an infeasible receiver")
        out[np.arange(W), c, r] += 1
        cap[np.arange(W), r] -= 1
    return out


def sample_worlds_capacity(P: np.ndarray, n_c: np.ndarray, M: np.ndarray, sizes: np.ndarray,
                           W: int, rng: np.random.Generator) -> np.ndarray:
    """`sample_worlds` with capacity-aware weights: each copy's receiver
    weights are ``P[c, r] * cap_r / rem_r``, where ``cap_r`` is the receiver's
    open slots in that world and ``rem_r`` the copies ``P`` still expects it to
    take from the copies not yet placed (this one included).

    The plain draw places copies by ``P`` alone, so a receiver that its likely
    copies under-fill is filled at the end by whatever is left: a hidden kitty
    takes trumps the marginals give almost no kitty mass.  The ratio corrects
    that drift as it happens, raising a receiver's weight while it runs behind
    its expected fill, so the leftover-filling tail is rare instead of
    routine; it is a reweighting, not a hard exclusion, and a near-zero mass
    can still be forced in once the other receivers are full.  Sizes, the
    feasible mask, Hall's condition, the uniform completable fallback when no
    weight remains, and the copy order for a seed are exactly
    `sample_worlds`'s."""
    if not np.isfinite(P).all() or (P < 0).any():
        raise BeliefSeqError("world probabilities must be finite and nonnegative")
    copies = np.repeat(np.arange(N_CARDS), n_c.astype(np.int64))
    copies = copies[rng.permutation(len(copies))]
    types = (M[copies] * (1 << np.arange(N_RECV))).sum(-1)                      # per copy
    tc = np.bincount(types, minlength=16).astype(np.int64)
    cap = np.broadcast_to(sizes.astype(np.int64), (W, N_RECV)).copy()
    out = np.zeros((W, N_CARDS, N_RECV), np.int16)
    eye = np.eye(N_RECV, dtype=np.int64)
    Pm = np.where(M, P, 0.0)
    rem = Pm[copies].sum(0)                                                     # 4
    for c, t in zip(copies, types):
        tc[t] -= 1
        need = _SUB_OF.astype(np.int64) @ tc                                      # 16
        capS = (cap[:, None, :] - eye[None]) @ _SUBSETS.T.astype(np.int64)       # W,4,16
        ok = (capS >= need[None, None]).all(-1) & M[c][None] & (cap > 0)          # W,4
        if not ok.any(-1).all():
            raise BeliefSeqError("no completable receiver (infeasible state)")
        w = np.where(ok, Pm[c][None] * (cap / np.maximum(rem, 1e-9)[None]), 0.0)
        peak = w.max(-1, keepdims=True)
        w = np.where(peak > 0, w / np.where(peak > 0, peak, 1), ok)
        cdf = np.cumsum(w, -1)
        cdf /= cdf[:, -1:]
        u = rng.random(W)[:, None]
        r = (cdf <= u).sum(-1)
        if (r >= N_RECV).any() or not ok[np.arange(W), r].all():
            raise BeliefSeqError("categorical draw selected an infeasible receiver")
        out[np.arange(W), c, r] += 1
        cap[np.arange(W), r] -= 1
        rem = np.maximum(rem - Pm[c], 0.0)
    return out


#: plain batches `sample_worlds_faithful` draws per batch it returns, before it
#: keeps the worlds whose mean best matches the projection
FAITHFUL_POOL = 8


def sample_worlds_faithful(P: np.ndarray, n_c: np.ndarray, M: np.ndarray, sizes: np.ndarray,
                           W: int, rng: np.random.Generator, *, pool: int = FAITHFUL_POOL,
                           draw=None) -> np.ndarray:
    """``W`` legal worlds whose mean receiver counts track ``n_c * P``.

    The plain draw places the copies of all ``W`` worlds in one order from
    ``P`` alone, so the copies placed last take whatever slots are left, and
    take them together in every world; its worlds then give the projection's
    likely receivers less than their mass.  This draw takes ``pool`` plain
    batches from ``rng`` (each with its own copy order) and keeps the ``W``
    worlds whose running mean stays closest to ``n_c * P``
    (`select_matching`), in the order chosen.

    Every world is a plain-draw world, so sizes, the feasible mask, Hall's
    condition and the uniform completable fallback are exactly
    `sample_worlds`'s.  ``draw`` stands for `sample_worlds` (the compiled
    `train.pv_native.belief_sample_worlds` gives the same worlds and stream);
    the selection is deterministic, so the worlds are a function of the
    generator's state."""
    if not np.isfinite(P).all() or (P < 0).any():
        raise BeliefSeqError("world probabilities must be finite and nonnegative")
    if int(pool) < 1:
        raise BeliefSeqError("the faithful pool must be at least one batch")
    draw = sample_worlds if draw is None else draw
    worlds = np.concatenate([draw(P, n_c, M, sizes, W, rng) for _ in range(int(pool))])
    return worlds[select_matching(worlds, n_c[:, None] * np.asarray(P, np.float64), W)]


def select_matching(worlds: np.ndarray, target: np.ndarray, W: int) -> np.ndarray:
    """Indices of ``W`` of ``worlds`` (``(N, 54, 4)`` counts), chosen greedily
    so the running mean of the chosen worlds stays closest (squared error) to
    ``target`` (``(54, 4)`` expected counts); ties go to the earliest world."""
    X = worlds.reshape(len(worlds), -1).astype(np.float64)
    T = np.asarray(target, np.float64).reshape(-1)
    norms = (X * X).sum(1)
    total = np.zeros_like(T)
    free = np.ones(len(X), bool)
    chosen = []
    for j in range(W):
        score = 2.0 * (X @ (total - (j + 1) * T)) + norms
        score[~free] = np.inf
        i = int(np.argmin(score))
        chosen.append(i)
        free[i] = False
        total += X[i]
    return np.asarray(chosen, np.int64)


def world_agreement(worlds: np.ndarray, Y: np.ndarray) -> np.ndarray:
    """v83's ``oracle_card_agreement`` per world: unknown copies with their true
    receiver (multiset intersection per receiver) over all unknown copies."""
    return np.minimum(worlds, Y[None]).sum((1, 2)) / max(int(Y.sum()), 1)


# ------------------------------------------------------------------ training

def calib_losses(lc: np.ndarray, part: Mapping[str, Any], temperature: float = 1.0) -> dict:
    """Per-copy log-loss on ``part`` for the all/hands/kitty subsets."""
    t = summarize(copy_terms(masked_softmax(lc, part["M"], temperature), part["Y"]),
                  np.ones(len(part["Y"]), bool))
    return {k: t[k]["logloss"] for k in ("all", "hands", "kitty")}


def _status(path: str | None, msg: str) -> None:
    line = f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {msg}"
    print(line, flush=True)
    if path:
        with open(path, "a") as fh:
            fh.write(line + "\n")


def is_belief_head(name: str) -> bool:
    """Only these layers turn the shared row and card states into belief logits."""
    return name.startswith(("x_logits.", "out."))


def check_frozen_belief_trunk(state, init):
    for name, tensor in state.items():
        if not is_belief_head(name) and not np.array_equal(tensor.detach().cpu().numpy(), init["weights"][name]):
            raise BeliefSeqError(f"belief-only refresh moved frozen parameter {name}")


def train(args) -> int:
    import torch
    if args.belief_head_only and (not str(args.init).endswith(".npz") or not args.init_sha256
                                  or args.no_history or args.permute):
        raise BeliefSeqError("--belief-head-only needs a pinned served --init package and ordinary history labels")
    if args.init_sha256 and not args.init:
        raise BeliefSeqError("--init-sha256 needs --init")
    torch.set_num_threads(args.threads)
    torch.manual_seed(args.seed)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    status = str(out / "status.log")
    verified = _Verified()
    refresh_inputs = None
    if args.belief_head_only:
        refresh_inputs = {
            str(Path(d).resolve() / name): hashlib.sha256((Path(d) / name).read_bytes()).hexdigest()
            for d in args.data for name in ("manifest.json", "hist/manifest.json")
        }
    entries = extract_entries(args.data, "train",
                              exclude_seed_windows=args.exclude_seed_window)
    if args.max_train_rows:
        rng = np.random.default_rng(args.seed)
        picked, n = [], 0
        for i in rng.permutation(len(entries)):
            if n >= args.max_train_rows:
                break
            picked.append(entries[i])
            n += entries[i]["rows"]
        entries = picked
    stream = Stream(entries, verified=verified, threads=args.loader_threads,
                    buffer_chunks=args.buffer_chunks, rounds_per_batch=args.rounds_per_batch,
                    row_frac=args.row_frac, no_history=args.no_history, permute=args.permute)
    calib = load_eval(args.data, "calib", verified, max_rows=args.calib_rows, seed=args.seed,
                      rows=args.eval_rows, exclude_seed_windows=args.exclude_seed_window)
    if args.permute:
        perm = permute_within_strata(strata_of(calib["trick"], calib["role"]), args.seed + 2)
        calib["Y"], calib["M"] = calib["Y"][perm], calib["M"][perm]
    init = None
    if getattr(args, "init", None):
        init = load_init(args.init)
        if args.init_sha256 and init["sha256"] != args.init_sha256:
            raise BeliefSeqError("--init-sha256 differs from the loaded init")
        check_init_identity(init, args.data)
    model = build_model(**resolve_arch(args, init["config"] if init else None))
    init_record = None
    if init is not None:
        apply_init(model, init)
        # the loaded model's calib loss: the fine-tune's EPOCH lines (T = 1) compare to calib_ll
        lc = predict_logits(model, calib, no_history=args.no_history)
        init_record = {"kind": init["kind"], "path": init["path"], "sha256": init["sha256"],
                       "temperature": init["temperature"],
                       "calib_ll": mean_ll(masked_softmax(lc, calib["M"]), calib["Y"]),
                       "calib_subsets": calib_losses(lc, calib)}
        if init["temperature"] is not None:
            init_record["calib_ll_at_temperature"] = mean_ll(
                masked_softmax(lc, calib["M"], init["temperature"]), calib["Y"])
    if args.belief_head_only:
        for name, parameter in model.named_parameters():
            parameter.requires_grad_(is_belief_head(name))
    trainable = [p for p in model.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(trainable, lr=args.lr, weight_decay=args.weight_decay)
    n_buffers = math.ceil(len(stream.entries) / args.buffer_chunks)
    total_steps = args.epochs * n_buffers
    ck = out / "checkpoint.pt"
    state = {"epoch": 0, "buffer": 0, "history": [], "best": float("inf"), "bad": 0}
    if ck.exists():
        saved = torch.load(ck, weights_only=False)
        if saved["args"].get("exclude_seed_window", []) != args.exclude_seed_window:
            raise BeliefSeqError("resume seed exclusions differ from the run")
        if bool(saved["args"].get("belief_head_only")) != args.belief_head_only:
            raise BeliefSeqError("resume belief-head-only mode differs from the run")
        if args.belief_head_only:
            # The checkpoint cursor counts groups of the seeded chunk permutation.
            if (saved["args"].get("buffer_chunks") != args.buffer_chunks
                    or saved["args"].get("seed") != args.seed):
                raise BeliefSeqError("resume belief-head-only training chunk order differs from the run")
            if saved["args"].get("row_frac", 1.0) != args.row_frac:
                raise BeliefSeqError("resume belief-head-only training row fraction differs from the run")
            if saved["args"].get("max_train_rows") != args.max_train_rows:
                raise BeliefSeqError("resume belief-head-only training row cap differs from the run")
            if (saved["args"].get("data") != args.data or
                    saved["state"].get("refresh_inputs") != refresh_inputs):
                raise BeliefSeqError("resume belief-head-only data differs from the run")
            check_frozen_belief_trunk(saved["model"], init)
        model.load_state_dict(saved["model"])
        opt.load_state_dict(saved["opt"])
        state = saved["state"]
        run_kw = saved["args"].get("kitty_weight", 1.0)
        if run_kw != args.kitty_weight:
            raise BeliefSeqError(f"resume --kitty-weight {args.kitty_weight} differs from the run's {run_kw}")
        run_rows = saved["args"].get("eval_rows", "sampler")
        if run_rows != args.eval_rows:
            raise BeliefSeqError(f"resume --eval-rows {args.eval_rows} differs from the run's {run_rows}")
        started = (state.get("init") or {}).get("sha256")
        if started != (init_record or {}).get("sha256"):
            raise BeliefSeqError(f"resume --init sha256 {(init_record or {}).get('sha256')} "
                                 f"differs from the run's {started}")
        # keep every earlier segment's recipe; this invocation's flags start a new one
        segs = state.setdefault("speed_segments", [speed_segment(saved["args"], 0, 0, inferred=True)])
        segs.append(speed_segment(args, state["epoch"], state["buffer"]))
        _status(status, f"RESUME epoch {state['epoch']} buffer {state['buffer']} "
                        f"speed segment {len(segs)}: {_segment_text(segs[-1])}")
    else:
        _status(status, f"START params={n_params(model)} cached_train_rows={stream.rows} "
                        f"chunks={len(stream.entries)} config={json.dumps(vars(args), default=str)}")
        if refresh_inputs is not None:
            state["refresh_inputs"] = refresh_inputs
        if init_record is not None:
            state["init"] = init_record
            _status(status, f"INIT {json.dumps(init_record, sort_keys=True)}")
    # after any checkpoint load: the speed flags change no weight, key or saved state
    fwd, bf16 = apply_speed_flags(model, args)
    state.setdefault("speed_segments", [speed_segment(args, 0, 0)])
    compiled_ok = not args.compile

    def lr_at(step):
        warm = max(1, int(0.02 * total_steps))
        if step < warm:
            return args.lr * (step + 1) / warm
        return args.lr * 0.5 * (1 + math.cos(math.pi * min(1.0, step / total_steps)))

    def save():
        tmp = out / "checkpoint.pt.tmp"
        torch.save({"model": model.state_dict(), "opt": opt.state_dict(), "state": state,
                    "config": model.config, "args": vars(args)}, tmp)
        os.replace(tmp, ck)

    last_save = time.time()
    while state["epoch"] < args.epochs:
        epoch = state["epoch"]
        t0 = time.time()
        tot = cnt = 0.0
        cur_buffer = state["buffer"]
        started_at_beginning = cur_buffer == 0
        model.train()
        for gi, b in stream.batches(args.seed, epoch, state["buffer"]):
            if gi != cur_buffer:
                state["buffer"] = cur_buffer = gi
                if time.time() - last_save > args.save_every:
                    save()
                    last_save = time.time()
                    _status(status, f"epoch {epoch + 1} buffer {gi}/{n_buffers} "
                                    f"train {tot / max(cnt, 1):.4f} ({time.time() - t0:.0f}s)")
                if (out / "STOP").exists():
                    save()
                    _status(status, "STOPPED (STOP file); checkpoint saved")
                    return 3
            for group in opt.param_groups:
                group["lr"] = lr_at(epoch * n_buffers + gi)
            tb = to_torch(b)
            opt.zero_grad()
            try:
                loss, n = batch_loss(fwd, tb, bf16=bf16, kitty_weight=args.kitty_weight)
                (loss / n.clamp_min(1.0)).backward()
            except Exception as exc:
                if compiled_ok:
                    raise
                _status(status, f"REFUSING: --compile failed on the first batch: {exc!r}")
                raise BeliefSeqError(f"--compile failed: {exc!r}") from exc
            compiled_ok = True
            torch.nn.utils.clip_grad_norm_(trainable, 1.0)
            opt.step()
            tot += float(loss.detach())
            cnt += float(n)
        if cnt == 0 and started_at_beginning:
            raise BeliefSeqError("no training targets remain after row selection")
        if args.belief_head_only:
            check_frozen_belief_trunk(model.state_dict(), init)
        lc = predict_logits(model, calib, no_history=args.no_history)
        cll = mean_ll(masked_softmax(lc, calib["M"]), calib["Y"])
        state["history"].append({"epoch": epoch + 1, "train_ll": tot / max(cnt, 1), "calib_ll": cll,
                                 "calib_subsets": calib_losses(lc, calib),
                                 "seconds": time.time() - t0})
        _status(status, f"EPOCH {epoch + 1} train {tot / max(cnt, 1):.4f} calib {cll:.4f} "
                        f"({time.time() - t0:.0f}s)")
        if cll < state["best"] - 1e-5:
            state["best"], state["bad"] = cll, 0
            torch.save({"model": model.state_dict(), "config": model.config, "args": vars(args),
                        "epoch": epoch + 1, "calib_ll": cll,
                        "speed_segments": state["speed_segments"], "init": state.get("init"),
                        "eval_rows": args.eval_rows,
                        **({"refresh_inputs": refresh_inputs} if refresh_inputs is not None else {})},
                       out / "best.pt")
        else:
            state["bad"] += 1
        state["epoch"] += 1
        state["buffer"] = 0
        save()
        last_save = time.time()
        if state["bad"] >= args.patience:
            break
    _status(status, "=== TRAIN DONE ===")
    return 0


# ------------------------------------------------------------------ evaluation

def load_trained(path: str):
    import torch
    saved = torch.load(path, weights_only=False)
    model = build_model(**saved["config"])
    model.load_state_dict(saved["model"])
    model.eval()
    return model, saved


def evaluate(args) -> int:
    import torch
    torch.set_num_threads(args.threads)
    verified = _Verified()
    t_start = time.time()
    calib = load_eval(args.data, "calib", verified, max_rows=args.calib_rows, seed=args.seed,
                      rows=args.eval_rows, exclude_seed_windows=args.exclude_seed_window)
    test = load_eval(args.data, "test", verified, max_rows=args.test_rows, seed=args.seed + 1,
                     rows=args.eval_rows, exclude_seed_windows=args.exclude_seed_window)
    sampler_rows = args.eval_rows == "sampler"
    train_deals = set()
    for e in extract_entries(args.data, "train",
                             exclude_seed_windows=args.exclude_seed_window)[: args.deal_check_chunks]:
        with np.load(io.BytesIO(verified.read(e["path"], e["sha256"]))) as z:
            deals = z["deal"]
            if args.exclude_seed_window:
                deals = deals[seed_keep(z, args.exclude_seed_window)]
            train_deals.update(np.unique(deals).tolist())
    if train_deals & set(np.unique(test["deal"]).tolist()):
        raise BeliefSeqError("a train deal is in the test split")
    Y, Mt = test["Y"], test["M"]
    methods: dict[str, np.ndarray] = {}
    meta: dict[str, Any] = {}
    for spec in args.model:
        name, path = spec.split("=", 1)
        model, saved = load_trained(path)
        nh = bool(saved["args"].get("no_history"))
        perm = bool(saved["args"].get("permute"))
        Mc, Yc = calib["M"], calib["Y"]
        if perm:   # the control is calibrated on permuted calib labels too (belief_eval)
            p = permute_within_strata(strata_of(calib["trick"], calib["role"]),
                                      int(saved["args"]["seed"]) + 2)
            Mc, Yc = Mc[p], Yc[p]
        lc = predict_logits(model, calib, no_history=nh)
        T = fit_scalar(lambda t: mean_ll(masked_softmax(lc, Mc, t), Yc), 0.25, 4.0)
        methods[name] = masked_softmax(predict_logits(model, test, no_history=nh), Mt, T)
        meta[name] = {"path": path, "T": T, "params": n_params(model), "epoch": saved.get("epoch"),
                      "calib_ll_raw": saved.get("calib_ll"), "no_history": nh, "permuted": perm,
                      "config": saved["config"],
                      "training_exclude_seed_windows": saved["args"].get("exclude_seed_window", [])}
        print(f"[eval] {name}: T={T:.3f}", flush=True)
    # the sampler's marginals exist only on rows where it was drawn; on all rows the
    # reference is the constraint-aware uniform and every sampler metric is absent
    alpha = None
    ref_method = "sampler" if sampler_rows else "uniform"
    not_measured = {} if sampler_rows else {
        "sampler": "no sampler draws on all-rows selections",
        "worlds": "sampled-world agreement is reported only on sampler rows"}
    if sampler_rows:
        alpha = fit_scalar(lambda a: mean_ll(sampler_probs(calib["S"], calib["S_n"], calib["M"], a),
                                             calib["Y"]), 1e-3, 64.0)
        methods["sampler"] = sampler_probs(test["S"], test["S_n"], Mt, alpha)
    methods["uniform"] = uniform_probs(test["sizes"], Mt)
    terms = {k: copy_terms(P, Y) for k, P in methods.items()}
    phase = np.asarray([phase_of_trick(int(t)) for t in test["trick"]])
    groups = ([("overall", np.ones(len(Y), bool))] + [(n, phase == n) for n, _, _ in PHASES]
              + [(ROLES[i], test["role"] == i) for i in range(len(ROLES))])
    res: dict[str, Any] = {"models": meta, "alpha_sampler": alpha, "eval_rows": args.eval_rows,
                           "reference": ref_method, "not_measured": not_measured,
                           "test_rows": int(len(Y)),
                           "test_deals": int(len(np.unique(test["deal"]))),
                           "calib_rows": int(len(calib["Y"])), "tables": {}}
    for g, rows in groups:
        res["tables"][g] = {k: summarize(terms[k], rows) for k in methods}
    # per trick: true-holder mass (expected per-copy agreement of a marginal draw)
    tk = test["trick"].astype(int)
    res["by_trick"] = {}
    for t in range(1, 26):
        rows = tk == t
        if rows.sum() < 50:
            continue
        res["by_trick"][t] = {k: summarize(terms[k], rows)["all"] for k in methods}
    res["ece"] = {k: reliability(P, Y, Mt)[0] for k, P in methods.items()}
    res["bootstrap"] = {}
    names = [k for k in methods if k != ref_method]
    for subset, _, ll_key, _ in SUBSETS:
        ci = deal_bootstrap(test["deal"], [terms[k][ll_key] for k in names],
                            terms[ref_method][ll_key], seed=args.seed)
        res["bootstrap"][subset] = dict(zip(names, ci))
    # paired: each model vs the first named model (e.g. history vs no-history)
    if len(args.model) >= 2:
        ref = args.model[0].split("=", 1)[0]
        res["paired_vs"] = {"ref": ref}
        for k in [m.split("=", 1)[0] for m in args.model[1:]]:
            for subset, _, ll_key, _ in SUBSETS:
                ci = deal_bootstrap(test["deal"], [terms[k][ll_key]], terms[ref][ll_key],
                                    seed=args.seed)[0]
                res["paired_vs"].setdefault(k, {})[subset] = ci
    # sampled legal worlds: v83 agreement
    rng = np.random.default_rng(args.seed)
    pick = rng.choice(len(Y), size=min(args.world_states, len(Y)), replace=False)
    res["worlds"] = {}
    world_methods = [m.split("=", 1)[0] for m in args.model] + ["sampler", "uniform"]
    for k in world_methods if sampler_rows else ():
        agree, best, distinct, ms = [], [], [], []
        per_phase: dict[str, list] = {n: [] for n, _, _ in PHASES}
        for i in pick:
            n_c = Y[i].sum(-1).astype(np.int64)
            if not n_c.sum():
                continue
            sizes = test["sizes"][i].astype(np.int64)
            t0 = time.perf_counter()
            P = project_sizes(methods[k][i], n_c, sizes, Mt[i]) if args.project else methods[k][i]
            W = sample_worlds(P, n_c, Mt[i], sizes, args.worlds, rng)
            ms.append((time.perf_counter() - t0) * 1e3)
            a = world_agreement(W, Y[i])
            agree.append(a.mean())
            best.append(a.max())
            distinct.append(len({w.tobytes() for w in W}))
            per_phase[phase[i]].append(a.mean())
        agree = np.asarray(agree)
        res["worlds"][k] = {
            "states": int(len(agree)), "mean": float(agree.mean()),
            "quantiles": {q: float(np.quantile(agree, q)) for q in (0.1, 0.25, 0.5, 0.75, 0.9)},
            "best_of_W_mean": float(np.mean(best)), "distinct_mean": float(np.mean(distinct)),
            "sample_ms_p50": float(np.median(ms)),
            "by_phase": {n: float(np.mean(v)) if v else float("nan") for n, v in per_phase.items()}}
        print(f"[worlds] {k}: mean {agree.mean():.4f}", flush=True)
    res["exclude_seed_windows"] = args.exclude_seed_window
    res["exposure_note"] = ("Row filtering does not establish checkpoint exposure clearance; "
                            "verify each model and its initialization lineage separately.")
    res["seconds"] = time.time() - t_start
    Path(args.out_json).write_text(json.dumps(res, indent=1, default=float))
    md = report(res)
    Path(args.out_md).write_text(md)
    print(md)
    return 0


def _pct(x: float) -> str:
    return "nan" if x != x else f"{100 * x:+.2f}%"


def report(res: Mapping[str, Any]) -> str:
    models = list(res["models"])
    rows = res.get("eval_rows", "sampler")
    base = res.get("reference", "sampler")
    methods = models + (["sampler", "uniform"] if base == "sampler" else ["uniform"])
    ref_name = "the production sampler" if base == "sampler" else "the constraint-aware uniform"
    alpha = (f"; sampler alpha {res['alpha_sampler']:.3f}" if res["alpha_sampler"] is not None
             else "")
    L = ["# S17 history-input belief: offline test (unknown copies only)\n",
         "Generated by `python -m shengji.train.belief_seq evaluate`. Tier-i DEV: offline "
         "log-loss / agreement only; no strength claim.\n",
         f"- test: {res['test_rows']} {rows} rows, {res['test_deals']} deals; calib "
         f"{res['calib_rows']} rows{alpha}"]
    for k, why in res.get("not_measured", {}).items():
        L.append(f"- NOT MEASURED: {k} ({why})")
    for k, m in res["models"].items():
        L.append(f"- {k}: params {m['params']}, epoch {m['epoch']}, T {m['T']:.3f}, "
                 f"no_history={m['no_history']}, permuted={m['permuted']}")
    L.append("")
    ov = res["tables"]["overall"]
    L.append(f"## Log-loss gain over {ref_name} (overall)\n")
    L.append("| method | hands LL | hands gain [95% deal CI] | kitty gain | all gain | hands mass | all mass |")
    L.append("|---|---:|---|---:|---:|---:|---:|")
    for k in methods:
        t = ov[k]
        s = ov[base]
        ci = res["bootstrap"]["hands"].get(k)
        cis = f" [{_pct(ci[0])} .. {_pct(ci[1])}]" if ci else ""
        L.append(f"| {k} | {t['hands']['logloss']:.4f} | "
                 f"{_pct(1 - t['hands']['logloss'] / s['hands']['logloss'])}{cis} | "
                 f"{_pct(1 - t['kitty']['logloss'] / s['kitty']['logloss'])} | "
                 f"{_pct(1 - t['all']['logloss'] / s['all']['logloss'])} | "
                 f"{t['hands']['mass']:.4f} | {t['all']['mass']:.4f} |")
    if "paired_vs" in res:
        ref = res["paired_vs"]["ref"]
        L.append(f"\nPaired deal-bootstrap log-loss gain over **{ref}**:\n")
        L.append("| model | hands | kitty | all |")
        L.append("|---|---|---|---|")
        for k, v in res["paired_vs"].items():
            if k == "ref":
                continue
            L.append(f"| {k} | " + " | ".join(f"{_pct(v[s][0])} .. {_pct(v[s][1])}"
                                              for s in ("hands", "kitty", "all")) + " |")
    L.append(f"\n## Hands log-loss gain over {ref_name} by phase and role\n")
    gs = [g for g in res["tables"] if g != "overall"]
    L.append("| method | " + " | ".join(gs) + " |")
    L.append("|---|" + "---:|" * len(gs))
    for k in methods:
        L.append(f"| {k} | " + " | ".join(
            _pct(1 - res["tables"][g][k]["hands"]["logloss"] / res["tables"][g][base]["hands"]["logloss"])
            for g in gs) + " |")
    L.append("\n## True-holder mass (all unknown copies, = expected per-copy agreement) by phase\n")
    L.append("| method | overall | " + " | ".join(gs) + " |")
    L.append("|---|---:|" + "---:|" * len(gs))
    for k in methods:
        L.append(f"| {k} | {ov[k]['all']['mass']:.4f} | " + " | ".join(
            f"{res['tables'][g][k]['all']['mass']:.4f}" for g in gs) + " |")
    L.append("\n## True-holder mass by trick (all unknown copies)\n")
    L.append("| trick | copies | " + " | ".join(methods) + " |")
    L.append("|---:|---:|" + "---:|" * len(methods))
    for t, row in res["by_trick"].items():
        L.append(f"| {t} | {int(row[methods[0]]['copies'])} | " +
                 " | ".join(f"{row[k]['mass']:.4f}" for k in methods) + " |")
    L.append("\n## Sampled legal worlds: v83 card agreement\n")
    if "worlds" in res.get("not_measured", {}):
        L.append(f"Not measured: {res['not_measured']['worlds']}.\n")
    L.append("v83 arms (mean agreement): production-drawn ~0.42, K4 ~0.46, K16 ~0.57, Q50 ~0.72.\n")
    L.append("| method | states | mean | p10 | p25 | p50 | p75 | p90 | best-of-W | distinct/W | early | mid | late | sample ms p50 |")
    L.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for k, w in res["worlds"].items():
        qs = w["quantiles"]
        bp = w["by_phase"]
        L.append(f"| {k} | {w['states']} | {w['mean']:.4f} | " +
                 " | ".join(f"{qs[q]:.3f}" for q in sorted(qs)) +
                 f" | {w['best_of_W_mean']:.3f} | {w['distinct_mean']:.1f} | "
                 f"{bp['early']:.3f} | {bp['mid']:.3f} | {bp['late']:.3f} | {w['sample_ms_p50']:.1f} |")
    L.append("\n## Calibration (ECE)\n")
    L.append("| method | ECE |")
    L.append("|---|---:|")
    for k in methods:
        L.append(f"| {k} | {res['ece'][k]:.4f} |")
    L.append(f"\nWall time {res['seconds']:.0f} s.")
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------ latency

def latency(args) -> int:
    """One decision at a time (batch 1), CPU, ``--threads`` torch threads."""
    import torch
    torch.set_num_threads(args.threads)
    verified = _Verified()
    test = load_eval(args.data, "test", verified, max_rows=2000, seed=args.seed,
                     exclude_seed_windows=args.exclude_seed_window)
    model, _ = load_trained(args.model)
    rng = np.random.default_rng(args.seed)
    rows = rng.choice(len(test["X"]), size=args.n, replace=False)
    times, plies = [], []
    with torch.no_grad():
        for i in rows:
            rr = test["row_round"][i]
            b = make_batch(test, np.asarray([rr]), np.asarray([i]))
            tb = to_torch(b)
            t0 = time.perf_counter()
            model(tb)
            times.append((time.perf_counter() - t0) * 1e3)
            plies.append(int(b["ply"][0]))
    times = np.asarray(times[5:])
    out = {"threads": args.threads, "n": len(times), "p50_ms": float(np.median(times)),
           "p90_ms": float(np.quantile(times, 0.9)), "p99_ms": float(np.quantile(times, 0.99)),
           "mean_ms": float(times.mean())}
    print(json.dumps(out))
    if args.out_json:
        Path(args.out_json).write_text(json.dumps(out, indent=1))
    return 0


# ------------------------------------------------------------------ production worlds

def _production_cluster(task) -> list[dict]:
    """Replay one test cluster and draw production's worlds at the chosen decisions."""
    from ..ai.cwv_policy import sample_worlds as prod_sample
    from ..ai.memory import Memory
    from ..ai.mcbot import MCBot
    from ..ai.refusal import sample_worlds_refusal_aware
    from ..rl.encode import CARD_INDEX
    from .belief_eval import known_counts
    from .belief_labels import _read_records, iter_decisions
    shard, wanted, W, seed = task
    recs = [r for r in _read_records(Path(shard)) if r.get("decision_kind") == "play"]
    out = []
    for d in iter_decisions(recs):
        if d.decision_index not in wanted:
            continue
        X, Y = wanted[d.decision_index]
        bot = MCBot(seed=seed + d.decision_index)
        mem = Memory(d.rnd, d.seat, own_kitty=getattr(bot, "BANKER_KITTY", True))
        t0 = time.perf_counter()
        if d.refusals:
            worlds, _, _ = sample_worlds_refusal_aware(bot, d.rnd, d.seat, W, list(d.refusals), mem=mem)
        else:
            worlds, _ = prod_sample(bot, d.rnd, d.seat, W, mem=mem)
        ms = (time.perf_counter() - t0) * 1e3
        K = known_counts(X[None])[0]
        agree = []
        for hands, buried in worlds:
            c = np.zeros((N_CARDS, N_RECV), np.int64)
            for rel in (1, 2, 3):
                for card in hands[(d.seat + rel) % 4]:
                    c[CARD_INDEX[card], rel - 1] += 1
            if not mem.own_kitty_known:
                for card in buried:
                    c[CARD_INDEX[card], KITTY] += 1
            agree.append(np.minimum(np.maximum(c - K, 0), Y).sum() / max(int(Y.sum()), 1))
        out.append({"decision": d.decision_index, "trick": len(d.rnd.history) + 1,
                    "mean": float(np.mean(agree)), "best": float(np.max(agree)),
                    "worlds": len(worlds), "ms": ms})
    return out


def production_worlds(args) -> int:
    """v83 agreement of production's own drawn worlds on test states (the same
    states ``evaluate`` samples: ``--seed``/``--world-states`` must match)."""
    from concurrent.futures import ProcessPoolExecutor
    from .belief_labels import cluster_paths
    verified = _Verified()
    test = load_eval(args.data, "test", verified, max_rows=args.test_rows, seed=args.seed + 1,
                     exclude_seed_windows=args.exclude_seed_window)
    rng = np.random.default_rng(args.seed)
    pick = rng.choice(len(test["Y"]), size=min(args.world_states, len(test["Y"])), replace=False)
    # rows -> (dir, cluster, decision): dirs from the store column of each chunk
    tasks: dict[tuple[str, int], dict] = {}
    for i in pick:
        if not test["Y"][i].sum():
            continue
        d = test["_dir"][i]
        key = (d, int(test["cluster"][i]))
        tasks.setdefault(key, {})[int(test["decision"][i])] = (test["X"][i].astype(np.float32),
                                                               test["Y"][i].astype(np.int64))
    shard_cache: dict[str, list] = {}
    work = []
    for (d, c), wanted in tasks.items():
        if d not in shard_cache:
            man = json.loads((Path(d) / "manifest.json").read_text())
            store = Path(args.stores_root) / Path(man["stores"][0]).name
            shard_cache[d] = [str(p) for p in cluster_paths(store)]
        work.append((shard_cache[d][c], wanted, args.worlds, args.seed))
    rows = []
    with ProcessPoolExecutor(args.workers) as ex:
        for got in ex.map(_production_cluster, work):
            rows += got
    a = np.asarray([r["mean"] for r in rows])
    ph = np.asarray([phase_of_trick(r["trick"]) for r in rows])
    res = {"states": len(rows), "mean": float(a.mean()),
           "quantiles": {q: float(np.quantile(a, q)) for q in (0.1, 0.25, 0.5, 0.75, 0.9)},
           "best_of_W_mean": float(np.mean([r["best"] for r in rows])),
           "worlds_mean": float(np.mean([r["worlds"] for r in rows])),
           "sample_ms_p50": float(np.median([r["ms"] for r in rows])),
           "by_phase": {n: float(a[ph == n].mean()) for n, _, _ in PHASES if (ph == n).any()}}
    print(json.dumps(res, indent=1))
    Path(args.out_json).write_text(json.dumps(res, indent=1))
    return 0


# ------------------------------------------------------------------ CLI

def seed_window(value: str) -> tuple[int, int]:
    """Parse a nonempty, half-open interval of known round seeds."""
    try:
        lo, hi = map(int, value.split(":"))
        if not 0 <= lo < hi:
            raise ValueError
        return lo, hi
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected nonnegative START:END with START < END") from exc


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="belief_seq", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    t = sub.add_parser("train")
    t.add_argument("--data", nargs="+", required=True)
    t.add_argument("--out", required=True)
    t.add_argument("--epochs", type=int, default=3)
    t.add_argument("--lr", type=float, default=1e-3)
    t.add_argument("--weight-decay", type=float, default=0.01)
    t.add_argument("--seed", type=int, default=0)
    t.add_argument("--threads", type=int, default=12)
    t.add_argument("--loader-threads", type=int, default=3)
    t.add_argument("--buffer-chunks", type=int, default=24)
    t.add_argument("--rounds-per-batch", type=int, default=16)
    t.add_argument("--row-frac", type=float, default=1.0)
    t.add_argument("--max-train-rows", type=int, default=None)
    t.add_argument("--calib-rows", type=int, default=60000)
    t.add_argument("--eval-rows", choices=EVAL_ROWS, default="sampler",
                   help="calib rows: sampler-drawn rows only (default) or every row of the split")
    t.add_argument("--patience", type=int, default=2)
    t.add_argument("--kitty-weight", type=float, default=1.0,
                   help="training-loss weight of the copies whose true holder is the kitty "
                        "(calib selection and evaluate stay unweighted)")
    t.add_argument("--save-every", type=float, default=600.0)
    t.add_argument("--no-history", action="store_true")
    t.add_argument("--permute", action="store_true")
    t.add_argument("--init", default=None,
                   help="warm start: a served belief package (.npz) or a belief_seq checkpoint; "
                        "the architecture comes from it and a conflicting flag is refused")
    t.add_argument("--init-sha256", help="require this SHA-256 for --init")
    t.add_argument("--belief-head-only", action="store_true",
                   help="fit only the two belief logit layers on a hash-pinned warm start")
    # architecture flags default to None so a flag given with --init can be told apart;
    # without --init an unset flag takes DEFAULT_ARCH
    t.add_argument("--d", type=int, default=None, help="default 64")
    t.add_argument("--heads", type=int, default=None, help="default 4")
    t.add_argument("--enc-layers", type=int, default=None, help="default 1")
    t.add_argument("--xattn-layers", type=int, default=None, help="default 2")
    t.add_argument("--x-hidden", type=int, default=None, help="default 256")
    t.add_argument("--no-card-self-attn", action="store_true", default=None)
    t.add_argument("--grouped-xattn", action="store_true",
                   help="frame-grouped cross-attention (same weights, equal up to summation order)")
    t.add_argument("--bf16", action="store_true",
                   help="CPU bf16 autocast for forward/backward; loss, params and AdamW stay fp32")
    t.add_argument("--compile", action="store_true",
                   help="torch.compile the forward (dynamic shapes); refuses if compiling fails")
    e = sub.add_parser("evaluate")
    e.add_argument("--data", nargs="+", required=True)
    e.add_argument("--model", action="append", required=True, help="name=path/best.pt")
    e.add_argument("--threads", type=int, default=12)
    e.add_argument("--seed", type=int, default=0)
    e.add_argument("--calib-rows", type=int, default=None)
    e.add_argument("--test-rows", type=int, default=None)
    e.add_argument("--eval-rows", choices=EVAL_ROWS, default="sampler",
                   help="calib/test rows: sampler-drawn rows only (default; every metric) or "
                        "every row (no sampler metrics; gains are over the uniform)")
    e.add_argument("--deal-check-chunks", type=int, default=10 ** 9)
    e.add_argument("--world-states", type=int, default=4000)
    e.add_argument("--worlds", type=int, default=64)
    e.add_argument("--project", action="store_true", help="Sinkhorn the marginals to the sizes first")
    e.add_argument("--out-json", required=True)
    e.add_argument("--out-md", required=True)
    pw = sub.add_parser("production-worlds")
    pw.add_argument("--data", nargs="+", required=True)
    pw.add_argument("--stores-root", required=True)
    pw.add_argument("--seed", type=int, default=0)
    pw.add_argument("--test-rows", type=int, default=None)
    pw.add_argument("--world-states", type=int, default=4000)
    pw.add_argument("--worlds", type=int, default=64)
    pw.add_argument("--workers", type=int, default=12)
    pw.add_argument("--out-json", required=True)
    la = sub.add_parser("latency")
    la.add_argument("--data", nargs="+", required=True)
    la.add_argument("--model", required=True)
    la.add_argument("--threads", type=int, default=1)
    la.add_argument("--n", type=int, default=300)
    la.add_argument("--seed", type=int, default=0)
    la.add_argument("--out-json", default=None)
    for parser in (t, e, pw, la):
        parser.add_argument("--exclude-seed-window", type=seed_window, action="append", default=[],
                            help="exclude deals with seeds in START:END from every loaded split; "
                                 "repeat for multiple half-open windows")
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return {"train": train, "evaluate": evaluate, "latency": latency,
            "production-worlds": production_worlds}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
