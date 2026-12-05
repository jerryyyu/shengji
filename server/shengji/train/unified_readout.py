"""DEV: a per-world readout on the unified model's trunk, for the search's value slot and reply prior.

The unified model (``unified_seq``: the served belief trunk + an information-set outcome head + a root
policy head) runs once per decision on the actor's own information.  The search's value slot and its
reply prior score FULL-INFORMATION states instead: a sampled world after the candidate play and up to
three replies of the same trick.  This module adds the head for those, trained through the trunk:

* per decision (once): the 54 card states are projected to ``dp`` dims, and the row context joined
  with their mean to ``dc``;
* per leaf: nine 54-wide count planes in the actor's frame -- where every card is in the leaf's world
  (actor, the three other seats in play order, kitty) and what each seat has played since the
  decision -- pool the projected card states (a count-weighted sum per plane), and join the raw
  planes, twelve trick scalars and the decision context in a small residual MLP with two outputs:
  the 204-category outcome from the actor's side (the served value's target) and 54 card log-odds
  for the seat to act next (the reply prior; scored over that seat's hand).

Training leaves come from the belief extracts themselves: a row's true world is its hand, the hidden
copies' labels, the public pins and the actor's own burial; the leaf after ``k`` further plays of the
same trick (k = 0..3) subtracts those plays, all read from the round's tokens.  Every row gives one
leaf per remaining play of its trick.  Losses: the unified model's three (belief, Q, root policy,
unchanged weights) + leaf outcome cross-entropy + listwise reply cross-entropy over the next seat's
hand (the reply actually played).

CLI: ``python -m shengji.train.unified_readout {train,export}``.  Status lines (``OUT/status.log``):
``UTR START`` / ``RESUME`` / ``buffer`` / ``EPOCH`` / ``UTR DONE ...`` / ``UTR ABORT ...``.

``train``, ``cache`` and ``polish`` take ``--device {cpu,mps}`` (default ``cpu``, the path every earlier run
took).  Batches are built on the CPU and moved to the device; every checkpoint is written with CPU tensors.
A non-CPU run records its device in its identity, so a resume on another device refuses.  An op the MPS
backend lacks raises; PyTorch's CPU fallback runs only when ``PYTORCH_ENABLE_MPS_FALLBACK=1`` is set by the
caller, and the run's status log says so.
Pass ``--device mps --fused-adamw`` to ``train`` to select fused AdamW for a throughput comparison.
"""
from __future__ import annotations

import argparse
import errno
import hashlib
import json
import math
import os
import re
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from . import belief_seq as bs
from . import unified_seq as us
from .belief_eval import _block_slice, known_counts, masked_softmax, mean_ll
from .belief_history import TOKEN_FLOAT

N_CARDS = 54
OUTCOME_CLASSES = 204
LANE = "UTR"
CKPT_SCHEMA = "shengji-unified-readout-ckpt-v1"
#: the readout's architecture (recorded in every checkpoint and package)
READOUT_ARCH = {"dp": 48, "dc": 96, "width": 288, "hidden": 576, "blocks": 3}
N_PLANES = 9                     # 5 locations (actor, rel 1..3, kitty) + 4 played-since-the-decision
N_SCALARS = 12
POOL_SCALE = 0.25
_TAKES_LEAD = TOKEN_FLOAT.index("takes_lead")


class UnifiedReadoutError(ValueError):
    pass


def card_points() -> np.ndarray:
    """``(54,)`` points of each card index."""
    from ..engine.cards import points
    from ..rl.encode import CARD_INDEX
    out = np.zeros(N_CARDS, np.float32)
    for code, i in CARD_INDEX.items():
        out[i] = points(code)
    return out


def leaf_scalars(n_delta, n_trick, points, winner, nxt) -> np.ndarray:
    """``(L, 12)``: plays since the decision / 4, plays in the current trick / 4, the trick is
    complete, its points / 50, its winner so far (one-hot, actor's frame), the seat to act next
    (one-hot; the winner when the trick is complete).  A complete trick is the one just finished."""
    n = len(n_delta)
    out = np.zeros((n, N_SCALARS), np.float32)
    out[:, 0] = np.asarray(n_delta, np.float32) / 4.0
    out[:, 1] = np.asarray(n_trick, np.float32) / 4.0
    out[:, 2] = np.asarray(n_trick) == 4
    out[:, 3] = np.asarray(points, np.float32) / 50.0
    out[np.arange(n), 4 + np.asarray(winner, np.int64)] = 1.0
    out[np.arange(n), 8 + np.asarray(nxt, np.int64)] = 1.0
    return out


def root_locations(b: Mapping[str, np.ndarray]) -> np.ndarray:
    """``(B, 5, 54)`` card counts of each row's TRUE world at its decision, actor's frame: the
    actor's hand, the three other seats (hidden copies + public pins), the kitty (hidden copies, or
    the actor's own burial)."""
    X = b["X"]
    hand = 2.0 * X[:, :N_CARDS]
    hidden = b["Y"] + known_counts(X)
    kitty = hidden[:, :, 3] + np.round(np.asarray(X[:, _block_slice("own_kitty")], np.float32))
    loc = np.stack([hand, hidden[:, :, 0], hidden[:, :, 1], hidden[:, :, 2], kitty], 1).astype(np.float32)
    if np.any(loc != np.round(loc)) or np.any(loc < 0):
        raise UnifiedReadoutError("a world location is not a whole card count")
    return loc


def leaf_batch(b: Mapping[str, np.ndarray]) -> dict[str, np.ndarray]:
    """Every row's leaves (one per remaining play of its trick, the row's own play first):
    ``row`` (L,), ``planes`` (L, 9, 54), ``scalars`` (L, 12), ``k`` (L,), and the reply played at the
    leaf: ``reply`` (L, 54) card counts, ``reply_hand`` (L, 54) the next seat's hand, ``has_reply``."""
    rr, ply, seat = b["rr"], b["ply"], b["seat"]
    ti, tc, tf = b["tok_int"], b["tok_cards"], b["tok_f"]
    B, T = len(rr), ti.shape[1]
    pts = card_points()
    loc = root_locations(b)
    before = np.concatenate([np.zeros_like(tc[:, :1]), np.cumsum(tc, 1)], 1)
    played = before[rr, ply]                             # every card is somewhere: 2 copies each
    if np.any(loc.sum(1) + played != 2):
        raise UnifiedReadoutError("a row's world and the plays before it do not make two decks")
    pos = ti[rr, ply, 1].astype(np.int64)
    trick = ti[rr, ply, 2]
    winner = np.zeros(B, np.int64)
    points = np.zeros(B, np.float32)
    for m in range(3):                                   # the trick's plays before the decision
        on = np.nonzero(pos > m)[0]
        t = ply[on] - pos[on] + m
        rel = (ti[rr[on], t, 0] - seat[on]) % 4
        takes = (tf[rr[on], t, _TAKES_LEAD] > 0) | (m == 0)
        winner[on] = np.where(takes, rel, winner[on])
        points[on] += tc[rr[on], t] @ pts
    delta = np.zeros((B, 4, N_CARDS), np.float32)
    out = {k: [] for k in ("row", "planes", "scalars", "k", "reply", "reply_hand", "has_reply")}
    alive = np.arange(B)
    for k in range(4):
        t = ply[alive] + k
        ok = (pos[alive] + k <= 3) & (t < T)
        alive, t = alive[ok], t[ok]
        ok = (tc[rr[alive], t].sum(-1) > 0) & (ti[rr[alive], t, 2] == trick[alive]) \
            & (ti[rr[alive], t, 1] == pos[alive] + k)
        alive, t = alive[ok], t[ok]
        if not len(alive):
            break
        rel = (ti[rr[alive], t, 0] - seat[alive]) % 4
        cards = tc[rr[alive], t].astype(np.float32)
        loc[alive, rel] -= cards
        delta[alive, rel] += cards
        if np.any(loc[alive, rel] < 0):
            raise UnifiedReadoutError("a play is not in its seat's hand in the row's world")
        takes = (tf[rr[alive], t, _TAKES_LEAD] > 0) | (pos[alive] + k == 0)
        winner[alive] = np.where(takes, rel, winner[alive])
        points[alive] += cards @ pts
        n_trick = pos[alive] + k + 1
        nxt = np.where(n_trick == 4, winner[alive], (rel + 1) % 4)
        t1 = np.minimum(t + 1, T - 1)
        has = (n_trick < 4) & (t + 1 < T) & (ti[rr[alive], t1, 2] == trick[alive]) & (tc[rr[alive], t1].sum(-1) > 0)
        reply = np.where(has[:, None], tc[rr[alive], t1], 0).astype(np.float32)
        hand = loc[alive, nxt]
        if np.any((reply > 0) & (hand < reply)):
            raise UnifiedReadoutError("a reply is not in the next seat's hand in the row's world")
        out["row"].append(alive.copy())
        out["planes"].append(np.concatenate([loc[alive], delta[alive]], 1))
        out["scalars"].append(leaf_scalars(np.full(len(alive), k + 1), n_trick, points[alive], winner[alive], nxt))
        out["k"].append(np.full(len(alive), k, np.int64))
        out["reply"].append(reply)
        out["reply_hand"].append(hand > 0)
        out["has_reply"].append(has)
    return {k: np.concatenate(v) for k, v in out.items()}


def make_batch(part, round_ids, rows, *, perm=None) -> dict[str, np.ndarray]:
    b = us.make_unified_batch(part, round_ids, rows, perm=perm)
    for k, v in leaf_batch(b).items():
        b["leaf_" + k] = v
    return b


# ------------------------------------------------------------------ model

def build(arch: Mapping[str, Any], readout_arch: Mapping[str, Any] = READOUT_ARCH, *, outcome_history_width=None,
          declare_width=None):
    import torch
    from torch import nn
    base = us.build_unified(arch, outcome_history_width=outcome_history_width, declare_width=declare_width)
    d, xh = int(arch["d"]), int(arch["x_hidden"])
    ra = {k: int(readout_arch[k]) for k in READOUT_ARCH}
    dp, dc, width, hidden = ra["dp"], ra["dc"], ra["width"], ra["hidden"]

    class Readout(nn.Module):
        def __init__(self):
            super().__init__()
            self.card_ln = nn.LayerNorm(d)
            self.card_proj = nn.Linear(d, dp)
            self.ctx = nn.Linear(xh + d, dc)
            self.stem = nn.Linear(N_PLANES * N_CARDS + N_SCALARS + N_PLANES * dp + dc, width)
            self.ln = nn.ModuleList([nn.LayerNorm(width) for _ in range(ra["blocks"])])
            self.up = nn.ModuleList([nn.Linear(width, hidden) for _ in range(ra["blocks"])])
            self.down = nn.ModuleList([nn.Linear(hidden, width) for _ in range(ra["blocks"])])
            self.out_ln = nn.LayerNorm(width)
            self.value = nn.Linear(width, OUTCOME_CLASSES)
            self.reply = nn.Linear(width, N_CARDS)

        def project(self, q, g):
            """The per-decision projections: ``(B, 54, dp)`` card states and ``(B, dc)`` context."""
            n = self.card_ln(q.float())
            return self.card_proj(n), torch.relu(self.ctx(torch.cat([g.float(), n.mean(1)], -1)))

        def body(self, S, c, planes, scalars):
            """The per-leaf part: each leaf's own ``(54, dp)`` card states and ``(dc,)`` context."""
            pooled = torch.bmm(planes, S) * POOL_SCALE                   # L,9,dp
            x = torch.cat([planes.flatten(1), scalars, pooled.flatten(1), c], -1)
            h = torch.relu(self.stem(x))
            for ln, up, down in zip(self.ln, self.up, self.down):
                h = h + down(torch.relu(up(ln(h))))
            h = self.out_ln(h)
            return self.value(h), self.reply(h)

        def forward(self, q, g, row, planes, scalars):
            S, c = self.project(q, g)
            return self.body(S[row], c[row], planes, scalars)

    class UnifiedReadout(nn.Module):
        def __init__(self):
            super().__init__()
            self.trunk = base.trunk
            self.q_head = base.q_head
            self.p_head = base.p_head
            self.readout = Readout()
            if declare_width is not None:
                self.declare_head = base.declare_head
            self.config = {"trunk": dict(base.trunk.config), "heads": dict(base.config["heads"]), "readout": ra}

        def forward(self, b):
            logits, enc, q, g = us.trunk_forward(self.trunk, b)
            frame = b["rr"] * 4 + b["seat"]
            ql = self.q_head(torch.cat([enc[frame, b["ply"], :outcome_history_width], g], -1).float())
            pl = self.p_head(q.float()).squeeze(-1)
            rv, rp = self.readout(q, g, b["leaf_row"], b["leaf_planes"], b["leaf_scalars"])
            return {"belief": logits, "q": ql, "policy": pl, "leaf_value": rv, "leaf_reply": rp}

    return UnifiedReadout()


def losses(model, tb, *, bf16=False) -> dict:
    """Sums and counts of the five losses, and the outputs."""
    import torch
    if bf16:
        device = tb["X"].device.type
        with torch.autocast(device, dtype=torch.bfloat16):
            if not torch.is_autocast_enabled(device):
                raise UnifiedReadoutError(f"bf16 autocast is unavailable on {device}")
            out = model(tb)
        out = {key: tensor.float() for key, tensor in out.items()}
    else:
        out = model(tb)
    logp = torch.log_softmax(out["belief"].float().masked_fill(~tb["M"], -1e9), -1)
    y = tb["Y"]
    q_ce = torch.nn.functional.cross_entropy(out["q"], tb["q_target"], reduction="none")
    p_ce = us.policy_loss_terms(out["policy"], tb)
    v_ce = torch.nn.functional.cross_entropy(out["leaf_value"], tb["q_target"][tb["leaf_row"]], reduction="none")
    has = tb["leaf_has_reply"]
    rl = torch.log_softmax(out["leaf_reply"].masked_fill(~tb["leaf_reply_hand"], -1e9), -1)
    t = tb["leaf_reply"]
    r_ce = -((t / t.sum(-1, keepdim=True).clamp_min(1.0)) * rl).sum(-1) * has
    res = {"belief_sum": -(y * logp).sum(), "belief_n": y.sum(), "q_sum": q_ce.sum(), "p_sum": p_ce.sum(),
           "rows": torch.tensor(float(len(q_ce))), "v_sum": v_ce.sum(), "leaves": torch.tensor(float(len(v_ce))),
           "v0_sum": (v_ce * (tb["leaf_k"] == 0)).sum(), "ve_sum": (v_ce * tb["leaf_scalars"][:, 2]).sum(),
           "ends": tb["leaf_scalars"][:, 2].sum(), "r_sum": r_ce.sum(), "replies": has.float().sum(), "out": out}
    if "row_w" in tb:
        # each row's (and leaf's) loss times its corpus weight; the counts stay unweighted
        w = tb["row_w"].float()
        wl = w[tb["leaf_row"]]
        res.update({"belief_sum_w": -(w[:, 0, None, None] * y * logp).sum(), "q_sum_w": (w[:, 1] * q_ce).sum(),
                    "p_sum_w": (w[:, 2] * p_ce).sum(), "v_sum_w": (wl[:, 3] * v_ce).sum(),
                    "r_sum_w": (wl[:, 4] * r_ce).sum()})
    return res


SUM_KEYS = ("belief_sum", "belief_n", "q_sum", "p_sum", "rows", "v_sum", "leaves", "v0_sum", "ve_sum", "ends", "r_sum", "replies")


def objective(L, args):
    """The training loss: the five head means (corpus-weighted sums over unweighted counts when the
    batch carries ``row_w``), times the head weights."""
    import torch

    def head_mean(total, count):
        n = L[count]
        denominator = n.clamp_min(1.0) if torch.is_tensor(n) else max(n, 1.0)
        return L.get(total + "_w", L[total]) / denominator

    return (args.belief_weight * head_mean("belief_sum", "belief_n")
            + args.q_weight * head_mean("q_sum", "rows") + args.policy_weight * head_mean("p_sum", "rows")
            + args.value_weight * head_mean("v_sum", "leaves") + args.reply_weight * head_mean("r_sum", "replies"))


def _loss_vector(loss):
    import torch
    values = {k: loss[k].detach() for k in SUM_KEYS}
    # Shape counts are CPU scalars in the objective. Create their stats slots on device.
    for key, output in (("rows", "q"), ("leaves", "leaf_value")):
        values[key] = values["belief_sum"].new_full((), len(loss["out"][output]))
    return torch.stack([values[k] for k in SUM_KEYS])


def _buffer_totals(vectors):
    import torch
    return torch.stack(vectors).cpu().numpy().sum(axis=0, dtype=np.float64)


def _backward_batch(model, b, device, args, *, pending_stats=None):
    """Accumulate one logical batch's gradient before the caller clips and steps."""
    limit = getattr(args, "microbatch_rounds", None)
    rounds = len(b["banker"])
    totals = dict(belief_n=float(b["Y"].sum(dtype=np.float64)), rows=len(b["rr"]),
                  leaves=len(b["leaf_row"]), replies=int(b["leaf_has_reply"].sum()))
    vectors = [] if pending_stats is None else pending_stats
    round_fields = {"tok_int", "tok_f", "tok_cards", "tok_att", "card_feat", "banker"}
    leaf_rounds = b["rr"][b["leaf_row"]]
    for start in range(0, rounds, limit):
        end = min(rounds, start + limit)
        rows = np.flatnonzero((b["rr"] >= start) & (b["rr"] < end))
        leaves = np.flatnonzero((leaf_rounds >= start) & (leaf_rounds < end))
        micro = {}
        for key, value in b.items():
            if key in round_fields:
                micro[key] = value[start:end]
            elif key.startswith("leaf_"):
                micro[key] = value[leaves]
            else:
                micro[key] = value[rows]
        micro["rr"] -= start
        micro["leaf_row"] = np.searchsorted(rows, micro["leaf_row"])
        loss = losses(model, us.to_device(micro, device), bf16=getattr(args, "bf16", False))
        objective({**loss, **totals}, args).backward()
        vectors.append(_loss_vector(loss))
        del loss
    if pending_stats is None:
        return _buffer_totals(vectors)


#: the heads a corpus weight names, in the column order of ``row_w``
CORPUS_HEADS = ("belief", "q", "policy", "value", "reply")


def parse_corpus_weights(items: Sequence[str]) -> list[tuple[str, list[float]]]:
    """``PREFIX=head:w[,head:w...]`` items: rows of every data dir whose path starts with PREFIX weigh
    their loss on each named head by ``w`` (unnamed heads 1)."""
    spec = []
    for item in items:
        prefix, sep, rest = item.partition("=")
        if not sep or not prefix or not rest:
            raise UnifiedReadoutError(f"--corpus-weight {item!r}: expected PREFIX=head:w[,head:w...]")
        w = dict.fromkeys(CORPUS_HEADS, 1.0)
        for kv in rest.split(","):
            k, sep, v = kv.partition(":")
            if k not in w or not sep:
                raise UnifiedReadoutError(f"--corpus-weight {item!r}: unknown head {k!r} (heads {CORPUS_HEADS})")
            x = float(v)
            if not (math.isfinite(x) and x >= 0):
                raise UnifiedReadoutError(f"--corpus-weight {item!r}: weight {v!r} is not a finite number >= 0")
            w[k] = x
        spec.append((prefix.rstrip("/"), [w[h] for h in CORPUS_HEADS]))
    return spec


def weight_entries(entries, spec):
    """Tag every entry with its corpus weights (all ones where no prefix matches); refuses a dir that
    two prefixes match and a prefix that matches no dir.  No spec leaves the entries untouched."""
    if not spec:
        return entries
    unused = {p for p, _ in spec}
    for e in entries:
        hits = [(p, w) for p, w in spec if str(e["dir"]).rstrip("/").startswith(p)]
        if len(hits) > 1:
            raise UnifiedReadoutError(f"{e['dir']}: matched by more than one --corpus-weight prefix")
        e["corpus_w"] = list(hits[0][1]) if hits else [1.0] * len(CORPUS_HEADS)
        unused -= {p for p, _ in hits}
    if unused:
        raise UnifiedReadoutError(f"--corpus-weight prefixes match no data dir: {sorted(unused)}")
    return entries


def weight_summary(entries) -> dict[str, int]:
    """Rows per distinct weight vector (for the status line)."""
    out: dict[str, int] = {}
    for e in entries:
        k = ",".join(f"{h}:{w:g}" for h, w in zip(CORPUS_HEADS, e.get("corpus_w", [1.0] * len(CORPUS_HEADS))))
        out[k] = out.get(k, 0) + int(e["rows"])
    return out


def means(s) -> dict[str, float]:
    s = dict(zip(SUM_KEYS, s))
    return {"belief": s["belief_sum"] / max(s["belief_n"], 1.0), "q": s["q_sum"] / max(s["rows"], 1.0),
            "policy": s["p_sum"] / max(s["rows"], 1.0), "leaf_value": s["v_sum"] / max(s["leaves"], 1.0),
            "leaf_value_k0": s["v0_sum"] / max(s["rows"], 1.0), "leaf_value_end": s["ve_sum"] / max(s["ends"], 1.0), "reply": s["r_sum"] / max(s["replies"], 1.0)}


def evaluate(model, part, *, rounds_per_batch: int = 32, device="cpu") -> dict[str, float]:
    """Calibration-split means of every loss (identity relabeling) and the belief log-loss."""
    import torch
    sums = np.zeros(len(SUM_KEYS))
    n = len(part["X"])
    belief = np.empty((n, N_CARDS, 4), np.float32)
    model.eval()
    with torch.no_grad():
        for rids, rows in bs.round_batches(part, rounds_per_batch, None):
            L = losses(model, us.to_device(make_batch(part, rids, rows), device))
            sums += np.asarray([float(L[k]) for k in SUM_KEYS])
            belief[rows] = L["out"]["belief"].float().cpu().numpy()
    model.train()
    out = {k: round(float(v), 6) for k, v in means(sums).items()}
    out["belief_ll"] = mean_ll(masked_softmax(belief, part["M"]), part["Y"])
    return out


def _device(name: str, status: str | None = None):
    """The torch device of ``--device``; refuses ``mps`` where the backend is missing."""
    import torch
    if name == "cpu":
        return torch.device("cpu")
    if name != "mps":
        raise UnifiedReadoutError(f"--device {name}: not cpu or mps")
    if not torch.backends.mps.is_available():
        raise UnifiedReadoutError("--device mps: MPS is not available on this host")
    if os.environ.get("PYTORCH_ENABLE_MPS_FALLBACK") == "1":
        msg = "DEVICE mps with PYTORCH_ENABLE_MPS_FALLBACK=1: ops the MPS backend lacks run on the CPU"
        if status:
            _status(status, msg)
        else:
            print(msg, file=sys.stderr, flush=True)
    return torch.device("mps")


def _on_cpu(obj):
    """``obj`` (a state dict, optimizer state or nested container) with every tensor moved to the CPU."""
    import torch
    if isinstance(obj, torch.Tensor):
        return obj.detach().cpu()
    if isinstance(obj, dict):
        return {k: _on_cpu(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return type(obj)(_on_cpu(v) for v in obj)
    return obj


def _train_optimizer(groups, *, weight_decay, device, fused_adamw=False):
    import torch

    if device.type != "mps":
        return torch.optim.AdamW(groups, weight_decay=weight_decay)

    fused = True if fused_adamw else None
    optimizer = torch.optim.AdamW(groups, weight_decay=weight_decay, fused=fused)

    def restore_mode(_optimizer, state):
        # The saved group flags determine where PyTorch restores the step counters.
        state["param_groups"] = [dict(group, fused=fused) for group in state["param_groups"]]

    optimizer.register_load_state_dict_pre_hook(restore_mode)
    return optimizer


def _status(path: str, msg: str) -> None:
    line = f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {msg}"
    print(line, flush=True)
    with open(path, "a") as fh:
        fh.write(line + "\n")



def _outcome_manifest_pins(args):
    pins = {}
    for item in getattr(args, "outcome_manifest_pin", ()):
        path, sep, digest = item.rpartition("=")
        if not sep or not Path(path).is_absolute() or not re.fullmatch(r"[0-9a-f]{64}", digest) or path in pins:
            raise UnifiedReadoutError("--outcome-manifest-pin requires distinct absolute STORE=SHA256 entries")
        pins[path] = digest
    return pins


def _outcome_index(args, train_entries, *, excluded_deal_keys=()):
    pins = _outcome_manifest_pins(args)
    index = us.OutcomeIndex(us.parse_store_map(args.store_map), pinned_manifests=pins,
                            excluded_deal_keys=excluded_deal_keys)
    if pins:
        calibration = us.calibration_entries(
            getattr(args, "calib_data", None) or args.data, max_rows=args.calib_rows,
            seed=args.seed, exclude_seed_windows=args.exclude_seed_window,
        )
        # Cache workers share one binding, including the calibration produced by worker zero.
        stores = {index.resolve(store, entry["dir"]) for entry in (*train_entries, *calibration)
                  for store in entry["stores"]}
        if pins.keys() != stores:
            raise UnifiedReadoutError(
                "--outcome-manifest-pin must cover exactly the resolved stores: "
                f"unused={sorted(pins.keys() - stores)}, missing={sorted(stores - pins.keys())}"
            )
    return index


def _run_identity(args, *, declare_data=None) -> dict:
    keys = ("data", "init", "init_sha256", "init_ckpt", "init_readout_ckpt", "scratch_arch", "calib_data", "store_map", "epochs", "lr", "head_lr", "readout_lr",
            "head_warmup_buffers", "weight_decay", "belief_weight", "q_weight", "policy_weight", "value_weight",
            "reply_weight", "seed", "buffer_chunks", "rounds_per_batch", "max_train_rows", "calib_rows",
            "exclude_seed_window")
    if getattr(args, "outcome_manifest_pin", ()):
        keys += ("outcome_manifest_pin",)
    if getattr(args, "microbatch_rounds", None) is not None:
        keys += ("microbatch_rounds",)
    if getattr(args, "suit_aug", False):
        keys += ("suit_aug",)
    if getattr(args, "bf16", False):
        keys += ("bf16",)
    if getattr(args, "require_finite_grad", False):
        keys += ("require_finite_grad",)
    if getattr(args, "bind_optimizer_mode", False):
        keys += ("fused_adamw",)
    if getattr(args, "corpus_weight", None):
        keys += ("corpus_weight",)
    if getattr(args, "expected_epoch_updates", None) is not None:
        keys += ("expected_epoch_updates",)
    run = {k: getattr(args, k) for k in keys}
    if getattr(args, "device", "cpu") != "cpu":
        run["device"] = args.device          # absent means cpu: a CPU run keeps the identity it always had
    if getattr(args, "report_buffer", None) is not None:
        run["report_buffer"] = args.report_buffer
    declare = us._declare_settings(args)
    if declare is not None:
        run["declare"] = dict(declare, play_holdout_checked=True)
        if declare_data is not None:
            run["declare"]["split"] = declare_data.split
    return json.loads(json.dumps(run, default=str))


def _training_entries(args):
    entries = us._pick_entries(us.entries_for(args.data, "train", exclude_seed_windows=args.exclude_seed_window),
                               args.max_train_rows, args.seed)
    if not entries:
        raise UnifiedReadoutError("no train chunks")
    return entries


def _repeat_play_entries(control, repeat, control_train):
    repeat_train = _training_entries(repeat)

    def calibration(args):
        return us.calibration_entries(
            args.calib_data or args.data, max_rows=args.calib_rows, seed=args.seed,
            exclude_seed_windows=args.exclude_seed_window,
        )

    def paths(entries):
        return sorted(entry["path"] for entry in entries)

    control_calib = calibration(control)
    if (paths(control_train) != paths(repeat_train) or not control_calib
            or paths(control_calib) != paths(calibration(repeat))):
        raise UnifiedReadoutError("control seed repeat changed selected training or calibration chunks")
    return repeat_train, len(control_calib)


def _preview_training(args, repeat_seed):
    if min(args.epochs, args.buffer_chunks, args.rounds_per_batch) < 1 or (args.max_steps or 0) < 0:
        raise UnifiedReadoutError("the update preview requires positive epoch and batch sizes")

    def updates(entries, seed):
        stream = bs.Stream(entries, verified=bs._Verified(), threads=1, buffer_chunks=args.buffer_chunks,
                           rounds_per_batch=args.rounds_per_batch, row_frac=1.0, no_history=False,
                           permute=False)
        counts = us.planned_updates(stream, seed=seed, epochs=args.epochs, max_steps=args.max_steps)
        if not all(counts):
            raise UnifiedReadoutError("no optimizer updates in the proposed training schedule")
        return counts

    entries = _training_entries(args)
    result = dict(training_chunks=len(entries))
    if repeat_seed is None:
        result["expected_epoch_updates"] = updates(entries, args.seed)
    else:
        if repeat_seed < 0 or repeat_seed == args.seed:
            raise UnifiedReadoutError("the repeat preview needs a distinct nonnegative seed")
        repeat_args = argparse.Namespace(**dict(vars(args), seed=repeat_seed))
        repeat_train, calibration_chunks = _repeat_play_entries(args, repeat_args, entries)
        counts = updates(entries, args.seed)
        if updates(repeat_train, repeat_seed) != counts:
            raise UnifiedReadoutError("control seed repeat changed the optimizer update schedule")
        result.update(expected_epoch_updates=counts, control_seed=args.seed, repeat_seed=repeat_seed,
                      calibration_chunks=calibration_chunks)
    print(json.dumps(result))
    return 0


def train(args) -> int:
    repeat_seed = getattr(args, "preview_repeat_seed", None)
    if getattr(args, "preview_epoch_updates", False):
        return _preview_training(args, repeat_seed)
    if repeat_seed is not None:
        raise UnifiedReadoutError("--preview-repeat-seed requires --preview-epoch-updates")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    status = str(out / "status.log")
    if (out / "status.log").exists() and f" {LANE} DONE" in (out / "status.log").read_text():
        print(f"refusing: {status} already has {LANE} DONE", file=sys.stderr)
        return 2
    try:
        return _train(args, out, status)
    except Exception as exc:
        _status(status, f"{LANE} ABORT {type(exc).__name__}: {str(exc)[:300]}")
        traceback.print_exc()
        return 1


def _train(args, out: Path, status: str) -> int:
    expected_updates = getattr(args, "expected_epoch_updates", None)
    if expected_updates is not None and (len(expected_updates) != args.epochs or min(expected_updates) < 1):
        raise UnifiedReadoutError("--expected-epoch-updates requires one positive count per epoch")
    if getattr(args, "microbatch_rounds", None) is not None and args.microbatch_rounds < 1:
        raise UnifiedReadoutError("--microbatch-rounds must be positive")
    calib_rounds = min(getattr(args, "microbatch_rounds", None) or 32, 32)
    report_buffer = getattr(args, "report_buffer", None)
    pause_at_report = getattr(args, "pause_at_report", False)
    expect_resume_buffer = getattr(args, "expect_resume_buffer", None)
    capture_capacity = getattr(args, "capacity_stats", False)
    require_finite_grad = getattr(args, "require_finite_grad", False)
    ck = out / "checkpoint.pt"
    window = getattr(args, "capacity_window_seconds", None)
    if window is not None and (not math.isfinite(window) or window <= 0 or not capture_capacity
                               or args.max_steps is not None or args.epochs != 1 or ck.exists()
                               or pause_at_report or getattr(args, "recover_checkpoint_sha256", None) is not None):
        raise UnifiedReadoutError("a timed capacity window requires one fresh capacity epoch without a step cap")
    if expect_resume_buffer is not None and (expect_resume_buffer < 0 or not ck.is_file()):
        raise UnifiedReadoutError("--expect-resume-buffer requires a nonnegative cursor and an existing checkpoint")
    if pause_at_report and report_buffer is None:
        raise UnifiedReadoutError("--pause-at-report requires --report-buffer")
    import torch
    torch.set_num_threads(args.threads)
    torch.manual_seed(args.seed)
    device = _device(args.device, status)
    verified = bs._Verified()
    entries = _training_entries(args)
    declare = us._declare_settings(args)
    declare_data = None
    excluded = ()
    if declare is not None:
        from .declare_aux import (auxiliary_loss_terms, backward_with_trunk_gradient_witness, declare_loss_summary,
                                  declare_loss_vector, make_head)
        from .rt6_declare_labels import read_excluded_keys

        if not args.init_readout_ckpt or not args.init_sha256:
            raise UnifiedReadoutError("joint declare requires an exact whole-readout initializer")
        excluded = read_excluded_keys(*declare["excluded_keys"])
        declare_data = us._open_declare_data(args, declare, excluded)
    index = _outcome_index(args, entries, excluded_deal_keys=excluded)
    weight_entries(entries, parse_corpus_weights(args.corpus_weight))
    if args.scratch_arch:
        # a trunk of another size, from random weights: no package can warm it
        if args.init or args.init_ckpt or args.init_readout_ckpt:
            raise UnifiedReadoutError("--scratch-arch takes no init")
        arch = dict(bs.DEFAULT_ARCH)
        outcome_history_width = None
        for item in args.scratch_arch.split(","):
            k, v = item.split("=")
            if k == "outcome_history_width":
                outcome_history_width = int(v)
                continue
            if k not in arch:
                raise UnifiedReadoutError(f"--scratch-arch: unknown key {k}")
            arch[k] = type(arch[k])(int(v))
        model = build(arch, outcome_history_width=outcome_history_width)
        layout = dict(arch)
        if "outcome_history_width" in model.config["heads"]:
            layout["outcome_history_width"] = outcome_history_width
        init = {"sha256": "scratch:" + json.dumps(layout, sort_keys=True)}
    elif args.init_readout_ckpt:
        if args.init or args.init_ckpt:
            raise UnifiedReadoutError("--init-readout-ckpt is the whole init")
        if args.init_sha256:
            with Path(args.init_readout_ckpt).open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
                if digest != args.init_sha256:
                    raise UnifiedReadoutError(f"--init readout sha256 {digest} != --init-sha256 {args.init_sha256}")
                stream.seek(0)
                model, _ = load_checkpoint(stream)
        else:
            model, _ = load_checkpoint(args.init_readout_ckpt)
            digest = us.sha256_file(args.init_readout_ckpt)
        if hasattr(model, "declare_head"):
            raise UnifiedReadoutError("readout initializer must precede joint declaration training")
        if declare is not None:
            model.declare_head = make_head(model.config["trunk"], declare["width"])
            model.config["heads"]["declare_width"] = declare["width"]
        model.train()
        init = {"sha256": "readout-ckpt:" + digest}
    else:
        init = bs.load_init(args.init)
        if args.init_sha256 and init["sha256"] != args.init_sha256:
            raise UnifiedReadoutError(f"--init sha256 {init['sha256']} != --init-sha256 {args.init_sha256}")
        bs.check_init_identity(init, args.data)
        arch = {k: init["config"][k] for k in bs.DEFAULT_ARCH}
        model = build(arch)
        bs.apply_init(model.trunk, init)
    if args.init_ckpt:
        warm, _ = us.load_checkpoint(args.init_ckpt)
        for a, b_ in zip(model.trunk.state_dict().values(), warm.trunk.state_dict().values()):
            if not torch.equal(a, b_):
                raise UnifiedReadoutError("--init-ckpt's trunk is not --init's trunk")
        model.q_head.load_state_dict(warm.q_head.state_dict())
        model.p_head.load_state_dict(warm.p_head.state_dict())
    if device.type != "cpu":
        model.to(device)

    stream = us.Stream(entries, index=index, suit_aug=getattr(args, "suit_aug", False), verified=verified, threads=args.loader_threads,
                       buffer_chunks=args.buffer_chunks, rounds_per_batch=args.rounds_per_batch,
                       row_frac=1.0, batch_builder=make_batch)
    calib = us.load_calib(args.calib_data or args.data, verified, index, max_rows=args.calib_rows, seed=args.seed,
                          exclude_seed_windows=args.exclude_seed_window)
    started = time.time()
    groups = [{"params": list(model.trunk.parameters()), "base_lr": args.lr},
              {"params": list(model.q_head.parameters()) + list(model.p_head.parameters()), "base_lr": args.head_lr},
              {"params": list(model.readout.parameters()), "base_lr": args.readout_lr}]
    if declare_data is not None:
        groups.append({"params": list(model.declare_head.parameters()), "base_lr": args.head_lr})
    for g in groups:
        g["lr"] = g["base_lr"]
    opt = _train_optimizer(groups, weight_decay=args.weight_decay, device=device,
                           fused_adamw=getattr(args, "fused_adamw", False))
    n_buffers = math.ceil(len(stream.entries) / args.buffer_chunks)
    if report_buffer is not None and not 0 < report_buffer < n_buffers:
        raise UnifiedReadoutError("--report-buffer must be an interior buffer boundary")
    if expect_resume_buffer is not None and expect_resume_buffer >= n_buffers:
        raise UnifiedReadoutError("--expect-resume-buffer must be within the selected epoch")
    total = args.epochs * n_buffers

    def lr_scale(step):
        warm = max(1, int(0.02 * total))
        return (step + 1) / warm if step < warm else 0.5 * (1 + math.cos(math.pi * min(1.0, step / total)))

    declare_witness = None

    def step_on(b, step, pending_stats, pending_declare):
        nonlocal declare_witness
        scale = lr_scale(step)
        for g in opt.param_groups:
            g["lr"] = g["base_lr"] * scale
        if step < args.head_warmup_buffers and not args.scratch_arch and not args.init_readout_ckpt:
            opt.param_groups[0]["lr"] = 0.0             # the new readout fits a frozen trunk first
            opt.param_groups[1]["lr"] = 0.0
        if getattr(args, "microbatch_rounds", None) is None:
            loss = losses(model, us.to_device(b, device), bf16=args.bf16)
            opt.zero_grad()
            objective(loss, args).backward()
            pending_stats.append(_loss_vector(loss))
        else:
            opt.zero_grad()
            _backward_batch(model, b, device, args, pending_stats=pending_stats)
        if declare_data is not None:
            rows, next_cursor = declare_data.read(state["declare_cursor"])
            detached = step < args.head_warmup_buffers
            ce, mse, candidates = auxiliary_loss_terms(
                model.trunk, model.declare_head, rows, detach_trunk=detached)
            weighted = declare["weight"] * (ce + mse)
            needs_witness = "declare_warmup_witness" not in state if detached else declare_witness is None
            if capture_capacity and needs_witness:
                witness = backward_with_trunk_gradient_witness(weighted, model.trunk)
                witness.update(global_buffer_index=step, declare_weight=declare["weight"],
                               declare_ballots=len(rows), declare_candidates=candidates)
                if detached:
                    state["declare_warmup_witness"] = witness
                else:
                    declare_witness = witness
            else:
                weighted.backward()
            pending_declare.append(declare_loss_vector(ce, mse, len(rows), candidates))
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0, error_if_nonfinite=require_finite_grad)
        opt.step()
        if expected_updates is not None:
            state["epoch_updates"] += 1
        if declare_data is not None:
            state["declare_cursor"] = next_cursor

    state = {"epoch": 0, "buffer": 0, "history": [], "best": float("inf")}
    if expected_updates is not None:
        state["epoch_updates"] = 0
    if declare_data is not None:
        state["declare_cursor"] = 0
    run = _run_identity(args, declare_data=declare_data)
    recovery_digest = getattr(args, "recover_checkpoint_sha256", None)
    if ck.exists() or expect_resume_buffer is not None or recovery_digest is not None:
        with ck.open("rb") as checkpoint_file:
            if recovery_digest is not None:
                if hashlib.file_digest(checkpoint_file, "sha256").hexdigest() != recovery_digest:
                    raise UnifiedReadoutError("resume: checkpoint SHA256 mismatch")
                checkpoint_file.seek(0)
            saved = torch.load(checkpoint_file, weights_only=False, map_location="cpu")
        was = (saved.get("run") or {}).get("device", "cpu")
        if was != args.device:
            raise UnifiedReadoutError(f"resume: the checkpoint was trained with --device {was}, not --device {args.device}")
        if saved.get("run") != run:
            raise UnifiedReadoutError("resume: the run's settings differ from the checkpoint's")
        state = saved["state"]
        if recovery_digest is not None and (state["epoch"] != 0 or not 0 < state["buffer"] < n_buffers):
            raise UnifiedReadoutError("resume: recovery requires an interior first-epoch checkpoint")
        if expect_resume_buffer is not None and (state["epoch"] != 0 or state["buffer"] != expect_resume_buffer):
            raise UnifiedReadoutError(f"resume: expected epoch 0 buffer {expect_resume_buffer}, "
                                      f"found epoch {state['epoch']} buffer {state['buffer']}")
        model.load_state_dict(saved["model"])
        opt.load_state_dict(saved["opt"])
        _status(status, f"RESUME epoch {state['epoch']} buffer {state['buffer']}"
                        + ("" if device.type == "cpu" else f" device={args.device}"))
    else:
        state["init_calib"] = evaluate(model, calib, rounds_per_batch=calib_rounds, device=device)
        _status(status, f"{LANE} START params={sum(p.numel() for p in model.parameters())} "
                        f"readout_params={sum(p.numel() for p in model.readout.parameters())} rows={stream.rows} "
                        f"chunks={len(entries)} buffers={n_buffers} init={init['sha256']}"
                        + (f" corpus_weights={json.dumps(weight_summary(entries))}" if args.corpus_weight else "")
                        + ("" if device.type == "cpu" else f" device={args.device}"))
        (out / "run.json").write_text(json.dumps(run, indent=1))
        _status(status, f"INIT calib {json.dumps(state['init_calib'])}")
        if args.expect_init_belief_ll is not None and abs(state["init_calib"]["belief_ll"] - args.expect_init_belief_ll) > 5e-4:
            raise UnifiedReadoutError(f"init calib belief_ll {state['init_calib']['belief_ll']} != expected")

    def weights():
        return model.state_dict() if device.type == "cpu" else _on_cpu(model.state_dict())

    def save():
        tmp = out / "checkpoint.pt.tmp"
        torch.save({"model": weights(), "opt": opt.state_dict() if device.type == "cpu" else _on_cpu(opt.state_dict()),
                    "state": state, "config": model.config, "run": run}, tmp)
        os.replace(tmp, ck)

    def save_best(epoch, cm):
        from .declare_aux import declare_checkpoint_run

        torch.save({"schema": CKPT_SCHEMA, "model": weights(), "config": model.config, "epoch": epoch,
                    "calib": cm, "init_calib": state.get("init_calib"),
                    "run": declare_checkpoint_run(run, state)}, out / "best.pt")

    def train_metrics(sums, declare_sums):
        result = means(sums)
        if declare_data is not None:
            result.update(declare_loss_summary(declare_sums))
        return result

    def write_report(epoch, buffer, sums, *, steps=None):
        totals = dict(zip(SUM_KEYS, sums))
        report = {"epoch": epoch + 1, "completed_buffers": buffer, "rows": int(totals["rows"]),
                  "leaves": int(totals["leaves"]),
                  "train": train_metrics(sums, state.get("epoch_declare_sums"))}
        if steps is not None:
            report["steps"] = steps
        path = out / f"epoch-{epoch + 1}-buffer-{buffer}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(report, allow_nan=False) + "\n")
        os.replace(tmp, path)

    def stopped():
        _status(status, f"STOPPED at epoch {state['epoch'] + 1} buffer {state['buffer']}/{n_buffers} "
                        "(STOP file or --max-seconds); checkpoint saved")
        return 3

    def capacity_sample(epoch, rows, steps, train_start, tensor_bytes, driver_bytes):
        train_seconds = time.monotonic() - train_start
        sample = dict(epoch=epoch + 1, rows=rows, steps=steps, train_seconds=train_seconds,
                      rows_per_second=rows / train_seconds, max_batch_rounds=max_batch_rounds)
        if require_finite_grad:
            sample["grad_checked"] = True
        if declare_data is not None:
            warmup = state.get("declare_warmup_witness")
            sample["declare_gradient_warmup_witness"] = (dict(status="measured", **warmup)
                                                         if warmup is not None
                                                         else {"status": "no_warmup_update"})
            sample["declare_gradient_witness"] = (dict(status="measured", **declare_witness)
                                                   if declare_witness is not None
                                                   else {"status": "no_post_warmup_update"})
        if device.type == "mps":
            sample.update(post_step_max_tensor_bytes=tensor_bytes, post_step_max_driver_bytes=driver_bytes)
        return sample

    def pause(capacity=None):
        if capacity is not None:
            write_report(0, report_buffer, state["epoch_sums"], steps=capacity["steps"])
        elif not capture_capacity or not (out / f"epoch-1-buffer-{report_buffer}.json").is_file():
            write_report(0, report_buffer, state["epoch_sums"])
        if (out / "STOP").exists():
            return stopped()
        if capacity is not None:
            _status(status, f"CAPACITY {json.dumps(capacity, allow_nan=False)}")
        _status(status, f"{LANE} PAUSED at epoch 1 buffer {report_buffer}/{n_buffers} "
                        "(report boundary); checkpoint saved")
        return 7

    if pause_at_report:
        if state["epoch"] or state["buffer"] > report_buffer:
            raise UnifiedReadoutError("resume: the checkpoint is past the requested report boundary")
        if state["buffer"] == report_buffer:
            return pause()

    last_save = time.time()
    while state["epoch"] < args.epochs:
        epoch, t0, sums, cur, steps = state["epoch"], time.time(), np.zeros(len(SUM_KEYS)), state["buffer"], 0
        declare_sums = np.asarray(state.get("epoch_declare_sums", [0.0] * 4))
        if cur:
            if "epoch_sums" in state:
                sums[:] = state["epoch_sums"]
            elif report_buffer is not None:
                raise UnifiedReadoutError("resume: checkpoint lacks the sums for the requested buffer report")
            else:
                state["train_start_buffer"] = cur
                _status(status, f"epoch {epoch + 1} train metrics start at buffer {cur}: checkpoint lacks earlier sums")
        if capture_capacity:
            train_start = time.monotonic()
            declare_witness = None
            trained_rows = tensor_bytes = driver_bytes = max_batch_rounds = 0
        pending_stats = []
        pending_declare = []
        for gi, b in stream.batches(args.seed, epoch, state["buffer"]):
            if gi != cur:
                if pause_at_report and gi > report_buffer:
                    raise UnifiedReadoutError("the stream skipped the requested report boundary")
                if pending_stats:
                    sums += _buffer_totals(pending_stats)
                    pending_stats.clear()
                if pending_declare:
                    declare_sums += _buffer_totals(pending_declare)
                    pending_declare.clear()
                state["buffer"] = cur = gi
                state["epoch_sums"] = sums.tolist()
                if declare_data is not None:
                    state["epoch_declare_sums"] = declare_sums.tolist()
                if gi == report_buffer:
                    if pause_at_report:
                        capacity = (
                            capacity_sample(epoch, trained_rows, steps, train_start, tensor_bytes, driver_bytes)
                            if capture_capacity and steps else None
                        )
                        save()
                        return pause(capacity)
                    write_report(epoch, gi, sums)
                if time.time() - last_save > args.save_every:
                    save()
                    last_save = time.time()
                    _status(status, f"epoch {epoch + 1} buffer {gi}/{n_buffers} {json.dumps({k: round(v, 5) for k, v in train_metrics(sums, declare_sums).items()})}"
                                    f" ({time.time() - t0:.0f}s)")
                if (out / "STOP").exists() or (args.max_seconds and time.time() - started > args.max_seconds):
                    save()
                    return stopped()
            step_on(b, epoch * n_buffers + gi, pending_stats, pending_declare)
            if capture_capacity:
                max_batch_rounds = max(max_batch_rounds, len(b["tok_int"]))
                trained_rows += len(b["rr"])
                if device.type == "mps":
                    tensor_bytes = max(tensor_bytes, torch.mps.current_allocated_memory())
                    driver_bytes = max(driver_bytes, torch.mps.driver_allocated_memory())
            steps += 1
            if args.max_steps and steps >= args.max_steps:
                break
            if window is not None and time.monotonic() - train_start >= window:
                break
        if pending_stats:
            sums += _buffer_totals(pending_stats)
        if pending_declare:
            declare_sums += _buffer_totals(pending_declare)
        if pause_at_report:
            raise UnifiedReadoutError("training ended before the requested report boundary")
        if expected_updates is not None:
            actual = state["epoch_updates"]
            if actual != expected_updates[epoch]:
                raise UnifiedReadoutError(
                    f"epoch {epoch + 1} executed {actual} optimizer updates, expected {expected_updates[epoch]}"
                )
            state["epoch_updates"] = 0
        if capture_capacity:
            capacity = capacity_sample(epoch, trained_rows, steps, train_start, tensor_bytes, driver_bytes)
            _status(status, f"CAPACITY {json.dumps(capacity, allow_nan=False)}")
        cm = evaluate(model, calib, rounds_per_batch=calib_rounds, device=device)
        train = train_metrics(sums, declare_sums)
        state["history"].append({"epoch": epoch + 1, "train": train, "calib": cm, "seconds": time.time() - t0})
        coverage = ""
        if "train_start_buffer" in state:
            start_buffer = state.pop("train_start_buffer")
            state["history"][-1]["train_start_buffer"] = start_buffer
            coverage = f" train_start_buffer={start_buffer}"
        state.pop("epoch_sums", None)
        state.pop("epoch_declare_sums", None)
        _status(status, f"EPOCH {epoch + 1} train {json.dumps({k: round(v, 5) for k, v in train.items()})} "
                        f"calib {json.dumps(cm)} steps={steps} ({time.time() - t0:.0f}s){coverage}")
        state["epoch"] += 1
        state["buffer"] = 0
        score = cm["belief_ll"] + cm["leaf_value_end"]
        if score < state["best"]:
            state["best"] = score
            save_best(epoch + 1, cm)
        save()
        last_save = time.time()
    _status(status, f"{LANE} DONE best={out / 'best.pt'} sha256={us.sha256_file(out / 'best.pt')}")
    return 0


def load_checkpoint(path):
    import torch
    saved = torch.load(path, weights_only=False, map_location="cpu")
    if saved.get("schema") != CKPT_SCHEMA:
        raise UnifiedReadoutError(f"{path}: not a {CKPT_SCHEMA} checkpoint")
    heads = saved["config"].get("heads", {})
    model = build(saved["config"]["trunk"], saved["config"]["readout"],
                  outcome_history_width=heads.get("outcome_history_width"),
                  declare_width=heads.get("declare_width"))
    model.load_state_dict(saved["model"])
    model.eval()
    return model, saved


def export(args) -> int:
    """Write the NumPy package (``ai.unified_readout_numpy``) of a checkpoint; prints its sha256."""
    from ..ai import unified_readout_numpy as rn
    model, saved = load_checkpoint(args.ckpt)
    declare_out = getattr(args, "declare_out", None)
    declare_package = getattr(args, "declare_package_out", None)
    has_declare = hasattr(model, "declare_head")
    if has_declare != bool(declare_out and declare_package) or bool(declare_out) != bool(declare_package):
        raise UnifiedReadoutError("joint readout export requires both --declare-package-out and --declare-out")
    if has_declare:
        from ..ai import unified_numpy as un
        from ..luna.atomic_io import publish_exclusive_bytes
        from .declare_aux import export_lineage, export_payload

        outputs = [Path(output) for output in (args.out, declare_package, declare_out)]
        if len({output.resolve() for output in outputs}) != len(outputs) or any(
                output.exists() or output.is_symlink() for output in outputs):
            raise UnifiedReadoutError("joint readout export requires three fresh, separate outputs")
        lineage = export_lineage(saved["run"]["declare"])
    sd = {k: v.detach().cpu().float().numpy() for k, v in model.state_dict().items()}
    trunk = {k[len("trunk."):]: v for k, v in sd.items() if k.startswith("trunk.")}
    heads = {k: sd[k] for k in sd if k.startswith(("q_head.", "p_head."))}
    readout = {k[len("readout."):]: sd[k] for k in sd if k.startswith("readout.")}
    meta = {"source_checkpoint_sha256": us.sha256_file(args.ckpt), "epoch": saved.get("epoch"), "calib": saved.get("calib"),
            "note": args.note, "temperature": args.temperature}
    config = saved["config"]
    if has_declare:
        config = dict(config, heads={key: value for key, value in config["heads"].items()
                                     if key != "declare_width"})
    sha = rn.save_package(args.out, config, trunk, heads, readout, meta)
    result = {"package": args.out, "sha256": sha}
    if has_declare:
        portable = {key: config[key] for key in ("trunk", "heads")}
        declare_sha = un.save_package(declare_package, portable, trunk, heads,
                                      dict(meta, declare=lineage, readout_package_sha256=sha))
        raw = (json.dumps(export_payload(model.declare_head, declare_sha), allow_nan=False) + "\n").encode()
        publish_exclusive_bytes(Path(declare_out), raw)
        result.update(declare_package=declare_package, declare_package_sha256=declare_sha,
                      declare_head=declare_out, declare_head_sha256=hashlib.sha256(raw).hexdigest())
    print(json.dumps(result))
    return 0


# ------------------------------------------------------------------ head-only polish on a frozen trunk

BODY_PREFIXES = ("stem.", "ln.", "up.", "down.", "out_ln.", "value.", "reply.")


CACHE_DEFAULT_ENCODE_ROUNDS = 32


def cache_arrays(model, part, *, rounds_per_batch: int = CACHE_DEFAULT_ENCODE_ROUNDS,
                 device="cpu") -> dict[str, np.ndarray]:
    """One part's rows as the polish reads them: the frozen per-decision projections (float16) and
    every leaf (row index, planes, scalars, outcome target, reply)."""
    import torch
    n = len(part["X"])
    dp, dc = model.config["readout"]["dp"], model.config["readout"]["dc"]
    out = {"S": np.zeros((n, N_CARDS, dp), np.float16), "c": np.zeros((n, dc), np.float16)}
    leaves = {k: [] for k in ("row", "planes", "scalars", "target", "reply", "reply_hand", "has_reply")}
    leaf_offsets = []
    if "row_w" in part:
        leaves["w"] = []                                 # (L, 2): the value and reply corpus weights
    with torch.no_grad():
        for rids, rows in bs.round_batches(part, rounds_per_batch, None):
            b = make_batch(part, rids, rows)
            tb = us.to_device(b, device)
            _, _, q, g = us.trunk_forward(model.trunk, tb)
            S, c = model.readout.project(q, g)
            out["S"][rows] = S.cpu().numpy().astype(np.float16)
            out["c"][rows] = c.cpu().numpy().astype(np.float16)
            leaves["row"].append(np.asarray(rows, np.int64)[b["leaf_row"]].astype(np.int32))
            leaves["planes"].append(b["leaf_planes"].astype(np.uint8))
            leaves["scalars"].append(b["leaf_scalars"].astype(np.float32))
            leaves["target"].append(b["q_target"][b["leaf_row"]].astype(np.int16))
            leaves["reply"].append(b["leaf_reply"].astype(np.uint8))
            leaves["reply_hand"].append(b["leaf_reply_hand"])
            leaves["has_reply"].append(b["leaf_has_reply"])
            if rounds_per_batch != CACHE_DEFAULT_ENCODE_ROUNDS:
                leaf_offsets.append(b["leaf_k"])
            if "w" in leaves:
                leaves["w"].append(b["row_w"][b["leaf_row"]][:, [CORPUS_HEADS.index("value"), CORPUS_HEADS.index("reply")]]
                                   .astype(np.float32))
    order = None
    if leaf_offsets:
        # Preserve the logical batch's leaf order so encode sizing keeps polish minibatches fixed.
        leaf_rows = np.concatenate(leaves["row"])
        round_ids = part["row_round"]
        logical_batch = np.searchsorted(np.unique(round_ids), round_ids[leaf_rows]) // CACHE_DEFAULT_ENCODE_ROUNDS
        order = np.lexsort((leaf_rows, np.concatenate(leaf_offsets), logical_batch))
    for key, pieces in leaves.items():
        values = np.concatenate(pieces)
        out[f"leaf_{key}"] = values if order is None else values[order]
    return out


CACHE_DEVICE = "cache_device.json"


def _cache_has_output(out: Path) -> bool:
    return any(out.glob("calib-*.npz")) or any(out.glob("train-*.npz")) or any(out.glob("DONE.*"))


MARKER_WAIT_S = 2.0


def _cache_marker(out: Path, name: str, payload: dict) -> dict:
    """Atomically bind a cache producer setting before any worker writes shards."""
    marker = out / name
    if not marker.exists():
        fd, tmp_name = tempfile.mkstemp(dir=out, prefix=f"{name}.", suffix=".tmp")
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w") as stream:
                json.dump(payload, stream)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(tmp, marker)
            except FileExistsError:
                pass
            except OSError as exc:
                if os.name == "nt":
                    try:
                        os.rename(tmp, marker)
                    except FileExistsError:
                        pass
                elif exc.errno in (errno.ENOTSUP, errno.EOPNOTSUPP):
                    import fcntl
                    # The lock serializes the existence check and rename on volumes without hard links.
                    with (out / f"{name}.lock").open("ab") as lock:
                        fcntl.flock(lock, fcntl.LOCK_EX)
                        if not marker.exists():
                            os.replace(tmp, marker)
                else:
                    raise
        finally:
            tmp.unlink(missing_ok=True)
    deadline = time.monotonic() + MARKER_WAIT_S
    while True:
        text = marker.read_text()
        try:
            record = json.loads(text)
            if isinstance(record, dict) and (name != CACHE_DEVICE or isinstance(record.get("device"), str)):
                return record
        except ValueError:
            pass
        if time.monotonic() >= deadline:
            raise UnifiedReadoutError(f"cache {out}: {name} is unreadable ({text[:40]!r})")
        time.sleep(0.05)


def bind_cache_device(out: Path, device: str) -> None:
    """A cache without a device record uses the legacy CPU producer."""
    marker = out / CACHE_DEVICE
    if not marker.exists() and _cache_has_output(out) and not marker.exists() and device != "cpu":
        raise UnifiedReadoutError(f"cache {out}: its shards carry no device and so are CPU output; "
                                  f"--device {device} would mix producers")
    was = _cache_marker(out, CACHE_DEVICE, {"device": device}).get("device")
    if was != device:
        raise UnifiedReadoutError(f"cache {out}: its shards were made with --device {was}, not --device {device}")


CACHE_ENCODE = "cache_encode.json"
CACHE_INTERNAL_STRIDE = 3


def cache_placement(cache: Path, external: Path, volume_uuid: str, *, internal_stride=CACHE_INTERNAL_STRIDE,
                    calibration_only_internal=False) -> dict:
    if type(internal_stride) is not int or internal_stride < 2:
        raise UnifiedReadoutError("cache internal stride must be an integer at least 2")
    if calibration_only_internal and internal_stride != CACHE_INTERNAL_STRIDE:
        raise UnifiedReadoutError("cache internal stride and calibration-only placement are mutually exclusive")
    local, remote = cache.resolve(), external.resolve()
    if (cache.is_symlink() or external.is_symlink()
            or local.is_relative_to(remote) or remote.is_relative_to(local)):
        raise UnifiedReadoutError("striped cache needs two separate, unlinked directories")
    placement = dict(layout="two-of-three-external", local=str(local), external=str(remote),
                     volume_uuid=volume_uuid)
    if calibration_only_internal:
        placement["layout"] = "calibration-only-internal"
    elif internal_stride != CACHE_INTERNAL_STRIDE:
        placement.update(layout="stride-internal", internal_stride=internal_stride)
    return placement


def cache_shard_path(cache: Path, placement, name: str) -> Path:
    if placement and name.startswith("train-"):
        stride = placement.get("internal_stride", CACHE_INTERNAL_STRIDE)
        if placement["layout"] == "calibration-only-internal" or int(name[6:-4]) % stride:
            return Path(placement["external"]) / name
    return cache / name


def cache_train_shards(cache: Path, placement) -> list[Path]:
    shards = list(cache.glob("train-*.npz"))
    if placement:
        external = Path(placement["external"])
        if any(external.glob("calib-*.npz")):
            raise UnifiedReadoutError("striped cache calibration shards must be internal")
        shards.extend(external.glob("train-*.npz"))
        for shard in shards:
            if (not re.fullmatch(r"train-\d{4,}\.npz", shard.name)
                    or shard != cache_shard_path(cache, placement, shard.name)
                    or shard.is_symlink() or not shard.is_file()):
                raise UnifiedReadoutError(f"invalid striped cache shard placement: {shard}")
    return sorted(shards, key=lambda path: path.name)


def cache_encode_settings(rounds, *, sample=None, calibration=None, compress=False, placement=None,
                          outcome_pins=None, joint=None):
    settings = {"rounds_per_batch": rounds}
    if sample is not None:
        settings["sample"] = sample
    if calibration is not None:
        settings["calibration"] = calibration
    if compress:
        settings["compression"] = "deflate"
    if placement:
        settings["placement"] = placement
    if outcome_pins:
        settings["outcome_manifest_pins"] = outcome_pins
    if joint is not None:
        settings["joint_declare"] = joint
    return settings


def _require_separate_cache_device(cache: Path, external: Path) -> None:
    if external.stat().st_dev == cache.stat().st_dev:
        raise UnifiedReadoutError("external cache and internal cache share a device")


def check_cache_placement(cache: Path, placement) -> None:
    marker = cache / CACHE_ENCODE
    if not os.path.lexists(marker) and placement is None:
        return
    if placement and marker.is_symlink():
        raise UnifiedReadoutError(f"cache {cache}: linked placement binding")
    record = json.loads(marker.read_text())
    if not isinstance(record, dict) or record.get("placement") != placement:
        raise UnifiedReadoutError(f"cache {cache}: shard placement differs")
    if placement:
        external = Path(placement["external"]) / CACHE_ENCODE
        if external.is_symlink() or not external.is_file() or json.loads(external.read_text()) != record:
            raise UnifiedReadoutError("external cache lacks the matching placement and producer binding")
        _require_separate_cache_device(cache, external.parent)


def bind_cache_encode_rounds(out: Path, rounds: int, *, sample=None, calibration=None, compress=False,
                             placement=None, outcome_pins=None, joint=None) -> None:
    """Bind the cache encoder, sampled shard layout and explicit calibration inputs."""
    marker = out / CACHE_ENCODE
    if not marker.exists() and _cache_has_output(out) and not marker.exists():
        if joint is not None:
            raise UnifiedReadoutError(f"cache {out}: existing shards lack a joint declaration binding")
        if outcome_pins:
            raise UnifiedReadoutError(f"cache {out}: existing shards lack an outcome manifest binding")
        if placement:
            raise UnifiedReadoutError(f"cache {out}: existing shards lack a placement binding")
        if compress:
            raise UnifiedReadoutError(f"cache {out}: existing shards lack a compression binding")
        if rounds != CACHE_DEFAULT_ENCODE_ROUNDS:
            raise UnifiedReadoutError(f"cache {out}: existing shards have the default encode batch size")
        if sample is not None:
            raise UnifiedReadoutError(f"cache {out}: existing shards have no sampled selection binding")
        if calibration is not None:
            raise UnifiedReadoutError(f"cache {out}: existing shards have no explicit calibration binding")
        for receipt in out.glob("DONE.*"):
            try:
                record = json.loads(receipt.read_text())
            except (OSError, ValueError):
                continue
            if isinstance(record, dict) and "calibration" in record:
                raise UnifiedReadoutError(f"cache {out}: existing shards have lost their calibration binding")
            if isinstance(record, dict) and "sample" in record:
                raise UnifiedReadoutError(f"cache {out}: existing shards come from an unbound sampled cache")
    expected = cache_encode_settings(rounds, sample=sample, calibration=calibration, compress=compress,
                                     placement=placement, outcome_pins=outcome_pins, joint=joint)
    if (placement or outcome_pins or joint is not None) and marker.is_symlink():
        raise UnifiedReadoutError(f"cache {out}: linked placement binding")
    record = _cache_marker(out, CACHE_ENCODE, expected)
    if record.get("placement") != placement:
        raise UnifiedReadoutError(f"cache {out}: shard placement differs")
    if record.get("compression") != expected.get("compression"):
        raise UnifiedReadoutError(f"cache {out}: shard compression differs")
    if record.get("rounds_per_batch") != rounds:
        raise UnifiedReadoutError(f"cache {out}: shards use --encode-rounds-per-batch "
                                  f"{record.get('rounds_per_batch')}, not {rounds}")
    if record.get("outcome_manifest_pins", {}) != (outcome_pins or {}):
        raise UnifiedReadoutError(f"cache {out}: outcome manifest pins differ")
    if record.get("joint_declare") != joint:
        raise UnifiedReadoutError(f"cache {out}: joint declaration checkpoint or inputs differ")
    if record.get("sample") != sample:
        raise UnifiedReadoutError(f"cache {out}: sampled selection or worker layout differs")
    if record.get("calibration") != calibration:
        raise UnifiedReadoutError(f"cache {out}: explicit calibration selection differs")
    if placement:
        external = Path(placement["external"])
        external.mkdir(parents=True, exist_ok=True)
        _require_separate_cache_device(out, external)
        marker = external / CACHE_ENCODE
        if marker.is_symlink() or (not marker.exists() and _cache_has_output(external) and not marker.exists()):
            raise UnifiedReadoutError("external cache has linked or unbound output")
        if _cache_marker(external, CACHE_ENCODE, expected) != record:
            raise UnifiedReadoutError("external cache belongs to a different producer or placement")


def sample_entries(entries, cap, seed):
    """Visit chunks in seeded random order, keep those that fit, and return them in input order."""
    if cap is None or sum(int(e["rows"]) for e in entries) <= cap:
        return entries
    keep, total = np.zeros(len(entries), bool), 0
    for i in np.random.default_rng([int(seed), 0x5A3C]).permutation(len(entries)):
        rows = int(entries[i]["rows"])
        if total + rows <= cap:
            keep[i], total = True, total + rows
    return [entry for entry, kept in zip(entries, keep) if kept]


def _cache_manifests(paths):
    return [
        (path, us.sha256_file(Path(path) / "manifest.json"), us.sha256_file(Path(path) / "hist/manifest.json"))
        for path in paths
    ]


def _cache_sample_binding(args, receipt, entries, *, checkpoint_sha=None):
    selected = hashlib.sha256()
    for entry in entries:
        selected.update(bytes.fromhex(entry["sha256"]))
        selected.update(bytes.fromhex(entry["hist_sha256"]))
    inputs = dict(manifests=_cache_manifests(args.data), selection_sha256=selected.hexdigest(), store_map=args.store_map,
                  calib_rows=args.calib_rows, exclude_seed_windows=args.exclude_seed_window,
                  corpus_weight=args.corpus_weight, checkpoint_sha256=checkpoint_sha or us.sha256_file(args.ckpt))
    inputs_sha256 = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    return dict(receipt=receipt, inputs_sha256=inputs_sha256, workers=args.workers,
                group_chunks=args.group_chunks, max_groups=args.max_groups)


def _cache_train_entries(args):
    return weight_entries(us.entries_for(args.data, "train", exclude_seed_windows=args.exclude_seed_window),
                          parse_corpus_weights(args.corpus_weight))


def cache_input_binding(args, *, checkpoint_sha=None):
    """Return the cache producer's sampled entries, receipt, and input bindings."""
    cap = getattr(args, "sample_train_rows", None)
    if cap is not None and cap <= 0:
        raise UnifiedReadoutError("--sample-train-rows must be positive")

    receipt = binding = entries = None
    if cap is not None:
        available = _cache_train_entries(args)
        entries = sample_entries(available, cap, args.seed)
        if not entries:
            raise UnifiedReadoutError("--sample-train-rows fits no training chunks")
        receipt = dict(cap_rows=cap, seed=args.seed, chunks=len(entries),
                       rows=sum(int(e["rows"]) for e in entries), of_chunks=len(available),
                       of_rows=sum(int(e["rows"]) for e in available))
        binding = _cache_sample_binding(args, receipt, entries, checkpoint_sha=checkpoint_sha)
    calib_data = getattr(args, "calib_data", None)
    calibration = None
    if calib_data:
        inputs = dict(manifests=_cache_manifests(calib_data), seed=args.seed, calib_rows=args.calib_rows,
                      exclude_seed_windows=args.exclude_seed_window, store_map=args.store_map)
        calibration = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    return entries, receipt, binding, calibration


def _joint_cache_exclusion(saved):
    if saved["config"].get("heads", {}).get("declare_width") is None:
        return None
    run = (saved.get("run") or {}).get("declare")
    if not isinstance(run, dict) or run.get("play_holdout_checked") is not True:
        raise UnifiedReadoutError("joint declaration checkpoint lacks a play holdout check")
    return run["excluded_keys"]


def _check_joint_polish_cache(cache_dir, shards, receipts, saved, digest):
    excluded = _joint_cache_exclusion(saved)
    marker = cache_dir / CACHE_ENCODE
    if excluded is not None and marker.is_symlink():
        raise UnifiedReadoutError("joint declaration cache binding must be a regular file")
    record = json.loads(marker.read_text()) if marker.exists() else {}
    joint = record.get("joint_declare")
    if excluded is None and joint is None:
        return
    if (excluded is None or not isinstance(joint, dict) or marker.is_symlink()
            or joint.get("checkpoint_sha256") != digest or joint.get("excluded_keys_sha256") != excluded[1]):
        raise UnifiedReadoutError("polish requires the joint declaration cache for its exact checkpoint and holdout")
    workers = joint["inputs"]["workers"]
    count = joint["groups"]
    if type(workers) is not int or workers < 1 or type(count) is not int or count < 1:
        raise UnifiedReadoutError("invalid joint declaration cache layout")
    expected = [f"DONE.{worker}" for worker in range(workers)]
    if {path.name for path in receipts} != set(expected):
        raise UnifiedReadoutError("joint declaration cache is missing a worker receipt")
    inventory = set()
    for worker, name in enumerate(expected):
        path = cache_dir / name
        if path.is_symlink():
            raise UnifiedReadoutError("invalid joint declaration cache worker receipt")
        receipt = json.loads(path.read_text())
        groups = receipt.get("train_groups")
        if (receipt.get("joint_declare") != joint or receipt.get("groups") != count
                or not isinstance(groups, list) or any(
                    type(group) is not int or group not in range(worker, count, workers) for group in groups)
                or len(groups) != len(set(groups))):
            raise UnifiedReadoutError("invalid joint declaration cache worker receipt")
        inventory.update(f"train-{group:04d}.npz" for group in groups)
    if inventory != {path.name for path in shards}:
        raise UnifiedReadoutError("joint declaration cache shards differ from its worker receipts")


def cache(args, *, placement=None, write_floors=None, calibration_threads=4) -> int:
    """Write the polish cache of a checkpoint: ``OUT/calib-0000.npz`` (the trainer's calibration rows) and
    ``OUT/train-NNNN.npz`` (consecutive groups of ``--group-chunks`` train chunks; ``--worker I --workers N``
    takes every N-th group). Existing shards are reused when the cache producer's device, encode batch
    size, sampled selection, explicit calibration inputs and placement match this run."""
    import torch
    if args.encode_rounds_per_batch <= 0:
        raise UnifiedReadoutError("--encode-rounds-per-batch must be positive")
    torch.set_num_threads(args.threads)
    with Path(args.ckpt).open("rb") as stream:
        model, saved = load_checkpoint(stream)
        exclusion = _joint_cache_exclusion(saved)
        digest = None
        if exclusion is not None:
            stream.seek(0)
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
    del saved
    excluded = ()
    if exclusion is not None:
        from .rt6_declare_labels import read_excluded_keys

        excluded = read_excluded_keys(*exclusion)
    entries, receipt, binding, calibration = cache_input_binding(args, checkpoint_sha=digest)
    if entries is None:
        entries = _cache_train_entries(args)
    groups = [entries[i:i + args.group_chunks] for i in range(0, len(entries), args.group_chunks)]
    if args.max_groups:
        groups = groups[:args.max_groups]
    joint = None
    if exclusion is not None:
        if not groups or not 0 <= args.worker < args.workers:
            raise UnifiedReadoutError("joint declaration cache requires groups and a valid worker index")
        joint = dict(checkpoint_sha256=digest, excluded_keys_sha256=exclusion[1], calibration_seed=args.seed,
                     groups=len(groups),
                     inputs=binding or _cache_sample_binding(args, None, entries, checkpoint_sha=digest))
    index = _outcome_index(args, [entry for group in groups for entry in group], excluded_deal_keys=excluded)
    device = _device(args.device)
    out = Path(args.out)
    if placement and binding is None:
        raise UnifiedReadoutError("striped cache requires a sampled training set")
    out.mkdir(parents=True, exist_ok=True)
    bind_cache_device(out, args.device)
    compress = getattr(args, "compress_cache", False)
    bind_cache_encode_rounds(out, args.encode_rounds_per_batch, sample=binding, calibration=calibration,
                             compress=compress, placement=placement, outcome_pins=index.pinned_manifests, joint=joint)
    if placement:
        cache_train_shards(out, placement)
    if device.type != "cpu":
        model.to(device)
    verified = bs._Verified()

    def write(path, part):
        prefix = "." if placement else ""
        tmp = path.with_name(f"{prefix}{path.stem}.tmp.npz")
        save = np.savez_compressed if compress else np.savez
        arrays = cache_arrays(model, part, rounds_per_batch=args.encode_rounds_per_batch, device=device)
        if placement and path.parent != out:
            _require_separate_cache_device(out, path.parent)
        if placement:
            floor = write_floors[path.parent]
            if shutil.disk_usage(path.parent).free < floor * 2**30:
                raise UnifiedReadoutError(f"{path.parent} has less than the required {floor} GiB free")
        save(tmp, **arrays)
        os.replace(tmp, path)

    calib_path = out / "calib-0000.npz"
    if placement and os.path.lexists(calib_path) and (calib_path.is_symlink() or not calib_path.is_file()):
        raise UnifiedReadoutError("striped cache calibration must be a regular file")
    if args.worker == 0 and not calib_path.exists():
        calib_data = getattr(args, "calib_data", None)
        calib = us.load_calib(calib_data or args.data, verified, index, max_rows=args.calib_rows, seed=args.seed,
                              threads=calibration_threads, exclude_seed_windows=args.exclude_seed_window)
        write(calib_path, calib)
        del calib
    written = []
    for gi in range(args.worker, len(groups), args.workers):
        path = cache_shard_path(out, placement, f"train-{gi:04d}.npz")
        if path.exists():
            written.append(gi)
            continue
        parts = [us.load_unified_part(e, verified, index) for e in groups[gi]]
        parts = [p for p in parts if len(p["X"])]
        if parts:
            group = bs.concat_parts(parts)
            del parts
            write(path, group)
            written.append(gi)
            del group
        print(f"[cache] {path.stem} of {len(groups)}", flush=True)
    done = {"groups": len(groups), "chunks": len(entries)}
    if joint is not None:
        done.update(joint_declare=joint, train_groups=written)
    if calibration is not None:
        done["calibration"] = calibration
    if receipt is not None:
        done["sample"] = receipt
    if args.corpus_weight:
        done["corpus_weight"] = list(args.corpus_weight)
    (out / f"DONE.{args.worker}").write_text(json.dumps(done))
    return 0


def _polish_tensors(z, pick=None, device="cpu"):
    import torch
    row = z["leaf_row"] if pick is None else z["leaf_row"][pick]
    get = lambda k: z[k] if pick is None else z[k][pick]
    t = (torch.from_numpy(z["S"][row].astype(np.float32)), torch.from_numpy(z["c"][row].astype(np.float32)),
         torch.from_numpy(get("leaf_planes").astype(np.float32)), torch.from_numpy(get("leaf_scalars")),
         torch.from_numpy(get("leaf_target").astype(np.int64)), torch.from_numpy(get("leaf_reply").astype(np.float32)),
         torch.from_numpy(get("leaf_reply_hand")), torch.from_numpy(get("leaf_has_reply")))
    return t if torch.device(device).type == "cpu" else tuple(x.to(device) for x in t)


def _polish_terms(readout, t):
    import torch
    S, c, planes, scalars, target, reply, hand, has = t
    v, r = readout.body(S, c, planes, scalars)
    v_ce = torch.nn.functional.cross_entropy(v, target, reduction="none")
    rl = torch.log_softmax(r.masked_fill(~hand, -1e9), -1)
    r_ce = -((reply / reply.sum(-1, keepdim=True).clamp_min(1.0)) * rl).sum(-1) * has
    return v_ce, r_ce, scalars[:, 2] > 0, has, v


def polish_losses(readout, t):
    """Per-leaf outcome CE and reply CE (zero where there is no reply) of cached leaves."""
    return _polish_terms(readout, t)[:4]


def polish_objective(v, r, has, reply_weight, leaf_w=None, *, end=None):
    """Mean outcome CE + reply_weight x reply CE per leaf with a reply; ``leaf_w`` (L, 2) weighs each
    leaf's two losses by its corpus (the counts stay unweighted). With an ``end`` mask, value CE
    averages only completed tricks and is zero for a batch with none."""
    import torch
    if leaf_w is not None:
        lw = torch.from_numpy(np.asarray(leaf_w, np.float32))
        if v.device.type != "cpu":
            lw = lw.to(v.device)
        v, r = v * lw[:, 0], r * lw[:, 1]
    value = v.mean() if end is None else (v * end).sum() / end.sum().clamp_min(1)
    return value + reply_weight * r.sum() / has.float().sum().clamp_min(1.0)


def polish_eval(readout, z, batch: int = 16384, device="cpu") -> dict[str, float]:
    import torch
    sums = np.zeros(6)
    readout.eval()
    with torch.no_grad():
        for i in range(0, len(z["leaf_row"]), batch):
            v, r, end, has = polish_losses(readout, _polish_tensors(z, np.arange(i, min(i + batch, len(z["leaf_row"]))), device))
            sums += [float(v.sum()), len(v), float((v * end).sum()), float(end.sum()), float(r.sum()), float(has.sum())]
    readout.train()
    return {"leaf_value": sums[0] / max(sums[1], 1), "leaf_value_end": sums[2] / max(sums[3], 1), "reply": sums[4] / max(sums[5], 1)}


POLISH_CHECKPOINT = "polish-checkpoint.pt"
#: Throughput options of ``polish``.  Each leaves every loss, gradient, selection and saved byte equal to the
#: plain loop's, so they stay out of the saved settings and the resume identity (as a launcher choice may
#: change across a resume).
POLISH_SPEED_OPTIONS = ("prefetch", "defer_stats", "resident_shard")
_RESIDENT_KEYS = ("S", "c", "leaf_row", "leaf_planes", "leaf_scalars", "leaf_target", "leaf_reply",
                  "leaf_reply_hand", "leaf_has_reply")


def _polish_shard_batches(shards, shard_order, rng, batch, weighted, *, resident, end_value_only=False,
                          load_teacher=None):
    """Yield the ordered training work, keeping data preparation on the CPU.

    Nonresident work yields one CPU tensor minibatch at a time. Resident work
    yields a shard with its ordered picks, weights and optional teacher labels.
    An end marker identifies the STOP check before the next shard.
    """
    import torch
    if load_teacher is not None:
        from .sparse_leaf_teacher import cache_identity

    for si in shard_order:
        path = shards[si]
        stamp = cache_identity(path) if load_teacher is not None else None
        with np.load(path) as archive:
            z = {k: archive[k] for k in archive.files}
        teacher = load_teacher(path, z, stamp) if load_teacher is not None else None
        order = rng.permutation(len(z["leaf_row"]))
        picks = [np.sort(order[i:i + batch]) for i in range(0, len(order), batch)]
        use_teacher = [teacher is not None and bool(np.any(teacher[pick] >= 0)) for pick in picks]
        # A reply-only batch must not advance AdamW state or decay the value head.
        end_rows = z["leaf_scalars"][:, 2] > 0 if end_value_only else None
        skip_value = [end_rows is not None and not end_rows[pick].any() for pick in picks]
        if resident:
            arrays = {k: z[k] for k in _RESIDENT_KEYS}
            if teacher is not None:
                arrays["leaf_teacher"] = teacher
            item = (arrays, z["leaf_w"] if weighted else None, picks, skip_value, use_teacher)
            z = order = picks = end_rows = arrays = teacher = None
            yield "shard", item
            item = None
        else:
            yield "shard", None
            for pick, skip, teach in zip(picks, skip_value, use_teacher):
                target = torch.from_numpy(teacher[pick]) if teach else None
                yield "batch", (_polish_tensors(z, pick), z["leaf_w"][pick] if weighted else None, skip, target)
            z = order = picks = end_rows = teacher = target = None
        yield "end", None


class _Prefetch:
    """Runs a generator on one background thread, at most ``depth`` items ahead, and yields its items in
    order.  The thread takes one of ``depth`` slots before it asks the generator for an item and the
    consumer frees the slot when it takes the item, so at most ``depth + 1`` items exist at once: ``depth``
    built or queued and the one the consumer holds.

    The thread does only NumPy and CPU tensor work; device copies stay on the consuming thread.  An
    exception in the generator is re-raised by the consumer when it reaches it; ``close`` stops the thread
    early."""

    _END = object()

    def __init__(self, items, depth):
        import queue
        import threading
        if depth < 1:
            raise ValueError("prefetch depth must be at least 1")
        self._queue = queue.SimpleQueue()
        self._slots = threading.Semaphore(depth)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(iter(items),), daemon=True)
        self._thread.start()

    def _run(self, items):
        while True:
            while not self._slots.acquire(timeout=0.1):
                if self._stop.is_set():
                    return
            if self._stop.is_set():
                return
            try:
                item = next(items)
            except StopIteration:
                self._queue.put((True, self._END))
                return
            except BaseException as exc:      # surfaced on the consuming thread
                self._queue.put((False, exc))
                return
            self._queue.put((True, item))
            item = None

    def __iter__(self):
        while True:
            ok, item = self._queue.get()
            if not ok:
                self._thread.join()
                raise item
            if item is self._END:
                self._thread.join()
                return
            self._slots.release()
            yield item
            item = None

    def close(self):
        import queue
        self._stop.set()
        while self._thread.is_alive():
            try:
                self._queue.get(timeout=0.1)
            except queue.Empty:
                pass
        self._thread.join()


class _PolishStats:
    """The epoch's training sums.  Each minibatch's sums are read to the host at once, or with ``defer``
    kept on the device and read once per shard; either way they are added to the float64 totals as Python
    floats in minibatch order, so the totals are the same bytes."""

    def __init__(self, defer):
        self.sums = np.zeros(6)
        self.defer = defer
        self._pending = []

    def add(self, v, end, r, has):
        import torch
        if not self.defer:
            self.sums += [float(v.sum().detach()), len(v), float((v * end).sum().detach()), float(end.sum()),
                          float(r.sum().detach()), float(has.sum())]
            return
        with torch.no_grad():
            self._pending.append((torch.stack([v.sum(), (v * end).sum(), r.sum()]),
                                  torch.stack([end.sum(), has.sum()]), len(v)))

    def flush(self):
        import torch
        if not self._pending:
            return
        losses = torch.stack([p[0] for p in self._pending]).cpu().numpy()
        counts = torch.stack([p[1] for p in self._pending]).cpu().numpy()
        for (v, v_end, r), (end, has), n in zip(losses, counts, (p[2] for p in self._pending)):
            self.sums += [float(v), n, float(v_end), float(end), float(r), float(has)]
        self._pending = []


def _resident_tensors(dz, p):
    """Gather one minibatch from tensors already on the training device."""
    row = dz["leaf_row"][p].long()
    t = (dz["S"][row].float(), dz["c"][row].float(), dz["leaf_planes"][p].float(), dz["leaf_scalars"][p],
         dz["leaf_target"][p].long(), dz["leaf_reply"][p].float(), dz["leaf_reply_hand"][p], dz["leaf_has_reply"][p])
    return t


def _polish_step(readout, body, opt, stats, args, batch):
    import torch
    t, lw, skip_value, teacher = batch
    v, r, end, has, logits = _polish_terms(readout, t)
    loss = polish_objective(v, r, has, args.reply_weight, lw,
                            end=end if getattr(args, "end_of_trick_value_only", False) else None)
    if teacher is not None:
        auxiliary = torch.nn.functional.cross_entropy(logits, teacher, reduction="sum", ignore_index=-1)
        loss = loss + args.teacher_weight * auxiliary / (teacher >= 0).sum().clamp_min(1)
    opt.zero_grad()
    loss.backward()
    if skip_value:
        readout.value.zero_grad(set_to_none=True)
    torch.nn.utils.clip_grad_norm_(body, 1.0)
    opt.step()
    stats.add(v, end, r, has)


def _polish_epoch(work, readout, body, opt, stats, args, device, resident, step_i, total, stop_file):
    """One pass of the polish over ``work`` (``_polish_shard_batches``); returns the step cursor and
    whether a STOP file ended it.  The LR, the update and the STOP check after each shard are the plain
    loop's: STOP is honoured at the shard's end boundary, before the next shard (or its error) is taken."""
    for kind, item in work:
        if kind == "end":
            stats.flush()
            if stop_file.exists():
                return step_i, True
        elif kind == "shard":
            for g in opt.param_groups:
                g["lr"] = args.lr * 0.5 * (1 + math.cos(math.pi * step_i / total))
            step_i += 1
            if resident:
                _polish_resident_shard(readout, body, opt, stats, args, device, item)
        else:
            t, lw, skip, teacher = item
            if device.type != "cpu":
                t = tuple(x.to(device) for x in t)
                teacher = teacher.to(device) if teacher is not None else None
            _polish_step(readout, body, opt, stats, args, (t, lw, skip, teacher))
        item = None
    return step_i, False


def _polish_resident_shard(readout, body, opt, stats, args, device, item):
    import torch
    arrays, leaf_w, picks, skip_value, use_teacher = item
    shard = {k: torch.from_numpy(a).to(device) for k, a in arrays.items()}
    for pick, skip, teach in zip(picks, skip_value, use_teacher):
        index = torch.from_numpy(pick).to(device)
        t = _resident_tensors(shard, index)
        teacher = shard["leaf_teacher"][index] if teach else None
        _polish_step(readout, body, opt, stats, args, (t, None if leaf_w is None else leaf_w[pick], skip, teacher))


def _polish_file_stamp(path):
    if path.is_symlink() or not path.is_file():
        raise UnifiedReadoutError(f"polish requires local, unlinked cache files: {path}")
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _polish_cache_identity(shards, calib, done, cache):
    """Bind local, completed cache files without rereading their training payload."""
    meta = [*done, *(cache / name for name in (CACHE_DEVICE, CACHE_ENCODE) if (cache / name).exists())]
    return dict(files={path.name: _polish_file_stamp(path) for path in [*shards, calib, *meta]},
                metadata={path.name: us.sha256_file(path) for path in meta})


def _teacher_sidecars(directory, shards):
    if not directory.is_dir():
        raise UnifiedReadoutError("teacher sidecars require a directory")
    if any(directory.resolve() == shard.parent.resolve() for shard in shards):
        raise UnifiedReadoutError("teacher sidecars must be separate from the training cache")
    expected = {shard.name for shard in shards}
    found = {path.name for path in directory.glob("train-*.npz")}
    if expected != found:
        raise UnifiedReadoutError("teacher sidecars must cover exactly the training cache shards")
    pins = {}
    for name in sorted(expected):
        path = directory / name
        if path.is_symlink() or not path.is_file():
            raise UnifiedReadoutError(f"teacher sidecar must be a local, unlinked file: {path}")
        pins[name] = us.sha256_file(path)
    return pins


def _save_polish_checkpoint(path, payload):
    import torch

    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f"{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as stream:
            torch.save(payload, stream)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _double_readout_width(model):
    """Duplicate the residual stream, preserving its LayerNorm statistics and initial logits."""
    import torch

    config = model.config
    width = config["readout"]["width"]
    wide = build(config["trunk"], dict(config["readout"], width=2 * width),
                 outcome_history_width=config["heads"].get("outcome_history_width"),
                 declare_width=config["heads"].get("declare_width"))
    state, initialized = model.state_dict(), wide.state_dict()
    duplicate = ["stem", "out_ln"]
    split = ["value", "reply"]
    for i in range(config["readout"]["blocks"]):
        duplicate.extend([f"ln.{i}", f"down.{i}"])
        split.append(f"up.{i}")
    for layer in duplicate:
        for param in ("weight", "bias"):
            key = f"readout.{layer}.{param}"
            state[key] = torch.cat((state[key], state[key]), dim=0)
    for layer in split:
        key = f"readout.{layer}.weight"
        weight = state[key]
        # Complementary splits preserve each preactivation while giving the copies different gradients.
        first = weight * 0.5 + initialized[key][:, :width] * 0.125
        state[key] = torch.cat((first, weight - first), dim=1)
    wide.load_state_dict(state)
    return wide


def polish(args, *, placement=None) -> int:
    """Train the readout's per-leaf body on a cache (the trunk, the other heads and the per-decision
    projections stay the checkpoint's); ``OUT/best.pt`` is the checkpoint with the body of the pass that
    scored the lowest calibration trick-end NLL, or the initialization when no pass beats it."""
    import torch
    torch.set_num_threads(args.threads)
    torch.manual_seed(args.seed)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    status = str(out / "status.log")
    checkpoint = out / POLISH_CHECKPOINT
    checkpoint_epochs = getattr(args, "epoch_checkpoint", False)
    end_value_only = getattr(args, "end_of_trick_value_only", False)
    teacher_weight = getattr(args, "teacher_weight", 0.0)
    teacher_dir = getattr(args, "teacher_dir", None)
    if not math.isfinite(teacher_weight) or teacher_weight < 0:
        raise UnifiedReadoutError("--teacher-weight must be finite and nonnegative")
    if teacher_weight > 0 and not teacher_dir:
        raise UnifiedReadoutError("positive --teacher-weight requires --teacher-dir")
    if checkpoint_epochs and (out.is_symlink() or checkpoint.is_symlink() or Path(status).is_symlink()):
        raise UnifiedReadoutError("polish refuses linked output or state")
    if checkpoint_epochs and Path(status).is_file():
        lines = Path(status).read_text().splitlines()
        if lines and " POLISH DONE " in lines[-1]:
            raise UnifiedReadoutError("polish already completed")
        if not checkpoint.is_file():
            raise UnifiedReadoutError("existing polish output has no epoch checkpoint")
    if checkpoint_epochs and os.path.lexists(out / "selected.pt"):
        raise UnifiedReadoutError("polish selection already exists")

    cache_dir = Path(args.cache)
    check_cache_placement(cache_dir, placement)
    shards = cache_train_shards(cache_dir, placement)
    done = sorted(cache_dir.glob("DONE.*"))
    if not shards or not done:
        raise UnifiedReadoutError("the cache is incomplete")
    calib_path = cache_dir / "calib-0000.npz"
    polish_args = {k: v for k, v in vars(args).items()
                   if (k, v) not in (("device", "cpu"), ("end_of_trick_value_only", False))}
    polish_args = {k: v for k, v in polish_args.items() if k not in POLISH_SPEED_OPTIONS}
    teacher_pins = load_teacher = None
    if teacher_weight > 0:
        from .sparse_leaf_teacher import load_targets

        teacher_dir = Path(teacher_dir).resolve()
        polish_args["teacher_dir"] = str(teacher_dir)
        teacher_pins = _teacher_sidecars(teacher_dir, shards)

        def load_teacher(shard, arrays, cache_stamp):
            return load_targets(teacher_dir, shard, arrays, expected_sha256=teacher_pins[shard.name],
                                expected_cache_identity=cache_stamp)
    else:
        polish_args.pop("teacher_weight", None)
        polish_args.pop("teacher_dir", None)
    prefetch = getattr(args, "prefetch", 0)
    defer_stats = getattr(args, "defer_stats", False)
    resident = getattr(args, "resident_shard", False)
    if prefetch < 0:
        raise UnifiedReadoutError("--prefetch takes a queue depth of 0 or more")
    digest = us.sha256_file(args.ckpt)
    identity = progress = None
    if checkpoint_epochs:
        identity = dict(settings=polish_args, checkpoint_sha256=digest,
                        torch=str(torch.__version__), numpy=np.__version__,
                        mps_fallback=os.environ.get("PYTORCH_ENABLE_MPS_FALLBACK"),
                        cache=_polish_cache_identity(shards, calib_path, done, cache_dir))
        if teacher_pins is not None:
            identity["teacher_sidecars"] = teacher_pins
        if checkpoint.is_file():
            progress = torch.load(checkpoint, weights_only=True, map_location="cpu")
            if progress.get("identity") != identity:
                raise UnifiedReadoutError(
                    "polish resume: checkpoint, cache files or settings differ, or teacher sidecars differ"
                )

    device = _device(args.device, status)
    model, saved = load_checkpoint(args.ckpt)
    _check_joint_polish_cache(cache_dir, shards, done, saved, digest)
    state = saved["model"]
    if getattr(args, "double_readout_width", False):
        model = _double_readout_width(model)
        state = {k: v.clone() for k, v in model.state_dict().items()}
    if device.type != "cpu":
        model.to(device)
    readout = model.readout
    body = [p for n, p in readout.named_parameters() if n.startswith(BODY_PREFIXES)]
    frozen = [n for n, p in readout.named_parameters() if not n.startswith(BODY_PREFIXES)]
    if sorted(frozen) != ["card_ln.bias", "card_ln.weight", "card_proj.bias", "card_proj.weight", "ctx.bias", "ctx.weight"]:
        raise UnifiedReadoutError(f"unexpected frozen readout parameters {frozen}")
    weighted = {"leaf_w" in np.load(f).files for f in shards}
    if len(weighted) != 1:
        raise UnifiedReadoutError("the cache mixes shards with and without corpus weights")
    weighted = weighted.pop()
    calib = dict(np.load(calib_path))
    readout.train()
    opt = torch.optim.AdamW(body, lr=args.lr, weight_decay=args.weight_decay)
    total = args.epochs * len(shards)
    rng = np.random.default_rng(args.seed)
    start = 0
    if progress is not None:
        start = progress["epoch"]
        if not 0 <= progress["best"]["epoch"] <= start <= args.epochs:
            raise UnifiedReadoutError("polish resume: invalid epoch cursor")
        model.load_state_dict(progress["model"])
        opt.load_state_dict(progress["optimizer"])
        rng.bit_generator.state = progress["numpy_rng"]
        torch.set_rng_state(progress["torch_rng"])
        if device.type == "mps":
            torch.mps.set_rng_state(progress["mps_rng"])
        best, state = progress["best"], progress["selected"]
        _status(status, f"POLISH RESUME completed_epochs={start}")
    else:
        init = polish_eval(readout, calib, device=device)
        best = {"score": init["leaf_value_end"], "epoch": 0, "calib": init}
        _status(status, f"POLISH START shards={len(shards)} epochs={args.epochs} body_params={sum(p.numel() for p in body)} "
                        f"ckpt={digest} corpus_weighted={weighted} init calib {json.dumps(init)}"
                        + ("" if device.type == "cpu" else f" device={args.device}"))

    def save_progress(epoch):
        selection = dict(best, score=float(best["score"]),
                         calib={key: float(value) for key, value in best["calib"].items()})
        progress = dict(identity=identity, epoch=epoch, model=_on_cpu(model.state_dict()),
                        optimizer=_on_cpu(opt.state_dict()), numpy_rng=rng.bit_generator.state,
                        torch_rng=torch.get_rng_state(), best=selection, selected=_on_cpu(state))
        if device.type == "mps":
            progress["mps_rng"] = torch.mps.get_rng_state()
        _save_polish_checkpoint(checkpoint, progress)

    if checkpoint_epochs and progress is None:
        save_progress(0)
    del progress
    step_i, t0 = start * len(shards), time.time()
    for epoch in range(start, args.epochs):
        if checkpoint_epochs and (out / "STOP").exists():
            _status(status, "STOPPED (STOP file)")
            return 3
        stats = _PolishStats(defer_stats)
        work = _polish_shard_batches(shards, rng.permutation(len(shards)), rng, args.batch, weighted,
                                     resident=resident, end_value_only=end_value_only, load_teacher=load_teacher)
        if prefetch:
            work = _Prefetch(work, prefetch)
        try:
            step_i, stopped = _polish_epoch(work, readout, body, opt, stats, args, device, resident, step_i,
                                            total, out / "STOP")
        finally:
            if prefetch:
                work.close()
        if stopped:
            _status(status, "STOPPED (STOP file)")
            return 3
        sums = stats.sums
        cm = polish_eval(readout, calib, device=device)
        train = {"leaf_value": sums[0] / max(sums[1], 1), "leaf_value_end": sums[2] / max(sums[3], 1), "reply": sums[4] / max(sums[5], 1)}
        if cm["leaf_value_end"] < best["score"]:
            best = {"score": cm["leaf_value_end"], "epoch": epoch + 1, "calib": cm}
            state = {k: v.detach().clone() for k, v in model.state_dict().items()}
        if checkpoint_epochs:
            save_progress(epoch + 1)
        _status(status, f"POLISH EPOCH {epoch + 1} train {json.dumps({k: round(v, 5) for k, v in train.items()})} "
                        f"calib {json.dumps({k: round(v, 5) for k, v in cm.items()})} ({time.time() - t0:.0f}s)")
    if checkpoint_epochs and (out / "STOP").exists():
        _status(status, "STOPPED (STOP file)")
        return 3
    best_calib = {key: float(value) for key, value in best["calib"].items()} if checkpoint_epochs else best["calib"]
    winner = {"schema": CKPT_SCHEMA, "model": state if device.type == "cpu" else _on_cpu(state),
              "config": model.config, "epoch": saved.get("epoch"),
              "calib": dict(saved.get("calib") or {}, polish=best_calib, polish_epoch=best["epoch"]),
              "init_calib": saved.get("init_calib"), "run": dict(saved.get("run") or {}, polish=polish_args)}
    if teacher_pins is not None:
        winner["run"]["polish_teacher_sidecars"] = teacher_pins
    best_path = out / "best.pt"
    if checkpoint_epochs:
        _save_polish_checkpoint(best_path, winner)
    else:
        torch.save(winner, best_path)
    _status(status, f"POLISH DONE best_epoch={best['epoch']} calib {json.dumps(best['calib'])} sha256={us.sha256_file(best_path)}")
    return 0


# ------------------------------------------------------------------ the mixture objective on sampled worlds

def mixture_nll(value_logits, target):
    """Per-decision NLL of the outcome under the MIXTURE of its worlds' distributions: ``value_logits`` is
    ``(n, K, 204)`` (one leaf per sampled world), the result ``-log mean_k softmax(logits_k)[target]``.  The
    mixture's expected level is the mean of the worlds' expected levels, which is what the search averages."""
    import torch
    logp = torch.log_softmax(value_logits, -1)
    pick = logp.gather(-1, target[:, None, None].expand(-1, logp.shape[1], 1)).squeeze(-1)      # n,K
    return -(torch.logsumexp(pick, 1) - math.log(logp.shape[1]))


def mix_forward(readout, z, pick):
    """``(n, K, 204)`` leaf outcome logits of the picked decisions of a sampled-world shard, their true-world
    leaf's ``(n, 204)`` logits, and the targets."""
    import torch
    S = torch.from_numpy(z["S"][pick].astype(np.float32))
    c = torch.from_numpy(z["c"][pick].astype(np.float32))
    planes = torch.from_numpy(z["planes"][pick].astype(np.float32))                # n,K,9,54
    scalars = torch.from_numpy(z["scalars"][pick])
    n, K = planes.shape[:2]
    v, _ = readout.body(S.repeat_interleave(K, 0), c.repeat_interleave(K, 0), planes.flatten(0, 1), scalars.flatten(0, 1))
    tv, _ = readout.body(S, c, torch.from_numpy(z["tplanes"][pick].astype(np.float32)), torch.from_numpy(z["tscalars"][pick]))
    return v.view(n, K, -1), tv, torch.from_numpy(z["target"][pick].astype(np.int64))


def mix_eval(readout, shards, batch: int = 64) -> dict[str, float]:
    """Mean mixture NLL and true-world NLL over every decision of ``shards``."""
    import torch
    sums = np.zeros(3)
    readout.eval()
    with torch.no_grad():
        for path in shards:
            z = np.load(path)
            z = {k: z[k] for k in z.files}
            for i in range(0, len(z["target"]), batch):
                v, tv, t = mix_forward(readout, z, np.arange(i, min(i + batch, len(z["target"]))))
                sums += [float(mixture_nll(v, t).sum()), float(torch.nn.functional.cross_entropy(tv, t, reduction="sum")), len(t)]
    readout.train()
    return {"mixture_nll": sums[0] / max(sums[2], 1), "true_nll": sums[1] / max(sums[2], 1), "decisions": int(sums[2])}


def mixpolish(args) -> int:
    """Train the readout's per-leaf body on the mixture objective: every step takes ``--decisions`` decisions
    of a sampled-world shard (mixture NLL over their K worlds) and ``--batch`` true-world leaves of the polish
    cache (outcome CE x ``--true-weight``, reply CE x ``--reply-weight``).  After every pass the calibration
    shards' mixture NLL is scored; ``OUT/best.pt`` carries the body of the pass with the lowest, or the input
    checkpoint's when no pass beats it."""
    import torch
    torch.set_num_threads(args.threads)
    torch.manual_seed(args.seed)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    status = str(out / "status.log")
    model, saved = load_checkpoint(args.ckpt)
    if _joint_cache_exclusion(saved) is not None:
        raise UnifiedReadoutError("joint declaration checkpoints require holdout-bound polish")
    readout = model.readout
    body = [p for n, p in readout.named_parameters() if n.startswith(BODY_PREFIXES)]
    mix = sorted(Path(args.mix).glob("train-*.npz"))
    calib = sorted(Path(args.mix).glob("calib-*.npz"))
    cache_dir = Path(args.cache)
    check_cache_placement(cache_dir, None)
    cache = sorted(cache_dir.glob("train-*.npz"))
    if not mix or not calib or not cache:
        raise UnifiedReadoutError("mixpolish needs train and calib sampled-world shards and the polish cache")
    readout.train()
    opt = torch.optim.AdamW(body, lr=args.lr, weight_decay=args.weight_decay)
    total = args.epochs * len(mix)
    init = mix_eval(readout, calib)
    best = {"score": init["mixture_nll"], "epoch": 0, "calib": init}
    _status(status, f"MIXPOLISH START mix_shards={len(mix)} calib_shards={len(calib)} cache_shards={len(cache)} epochs={args.epochs} "
                    f"ckpt={us.sha256_file(args.ckpt)} init calib {json.dumps(init)}")
    rng = np.random.default_rng(args.seed)
    step_i, t0 = 0, time.time()
    state = saved["model"]
    for epoch in range(args.epochs):
        sums = np.zeros(6)
        for si in rng.permutation(len(mix)):
            for g in opt.param_groups:
                g["lr"] = args.lr * 0.5 * (1 + math.cos(math.pi * step_i / total))
            step_i += 1
            z = np.load(mix[si])
            z = {k: z[k] for k in z.files}
            cz = np.load(cache[rng.integers(len(cache))])
            cz = {k: cz[k] for k in cz.files}
            order = rng.permutation(len(z["target"]))
            for i in range(0, len(order), args.decisions):
                v, tv, t = mix_forward(readout, z, np.sort(order[i:i + args.decisions]))
                m_nll = mixture_nll(v, t)
                v_ce, r_ce, _, has = polish_losses(readout, _polish_tensors(cz, np.sort(rng.choice(len(cz["leaf_row"]), size=min(args.batch, len(cz["leaf_row"])), replace=False))))
                loss = m_nll.mean() + args.true_weight * v_ce.mean() + args.reply_weight * r_ce.sum() / has.float().sum().clamp_min(1.0)
                opt.zero_grad()
                loss.backward()
                torch.nn.utils.clip_grad_norm_(body, 1.0)
                opt.step()
                sums += [float(m_nll.sum().detach()), len(t), float(v_ce.sum().detach()), len(v_ce), float(r_ce.sum().detach()), float(has.sum())]
            if (out / "STOP").exists():
                _status(status, "STOPPED (STOP file)")
                return 3
        cm = mix_eval(readout, calib)
        train = {"mixture_nll": sums[0] / max(sums[1], 1), "true_leaf_ce": sums[2] / max(sums[3], 1), "reply": sums[4] / max(sums[5], 1)}
        _status(status, f"MIXPOLISH EPOCH {epoch + 1} train {json.dumps({k: round(v, 5) for k, v in train.items()})} "
                        f"calib {json.dumps({k: round(v, 5) for k, v in cm.items()})} ({time.time() - t0:.0f}s)")
        if cm["mixture_nll"] < best["score"]:
            best = {"score": cm["mixture_nll"], "epoch": epoch + 1, "calib": cm}
            state = {k: v.detach().clone() for k, v in model.state_dict().items()}
    torch.save({"schema": CKPT_SCHEMA, "model": state, "config": model.config, "epoch": saved.get("epoch"),
                "calib": dict(saved.get("calib") or {}, mixpolish=best["calib"], mixpolish_epoch=best["epoch"], mixpolish_init=init),
                "init_calib": saved.get("init_calib"), "run": dict(saved.get("run") or {}, mixpolish=vars(args))}, out / "best.pt")
    _status(status, f"MIXPOLISH DONE best_epoch={best['epoch']} init {json.dumps(init)} calib {json.dumps(best['calib'])} "
                    f"sha256={us.sha256_file(out / 'best.pt')}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="unified_readout")
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("train")
    t.add_argument("--data", nargs="+", required=True)
    t.add_argument("--out", required=True)
    t.add_argument("--init", default=None, help="a served-shape belief package whose trunk warms the trunk")
    t.add_argument("--init-readout-ckpt", default=None, help="a unified_readout checkpoint: warms the whole model")
    t.add_argument("--scratch-arch", default=None, help="d=..,heads=..,enc_layers=..,xattn_layers=..,x_hidden=..[,outcome_history_width=..]: random init at that size")
    t.add_argument("--calib-data", nargs="+", default=None, help="the dirs whose calib split is scored (default: --data)")
    t.add_argument("--max-seconds", type=float, default=None, help="save and exit 3 at the next buffer after this long (resume continues)")
    t.add_argument("--init-sha256", default=None)
    us.add_declare_arguments(t)
    t.add_argument("--init-ckpt", default=None, help="a unified_seq checkpoint with the same trunk: warms the Q and policy heads")
    t.add_argument("--store-map", action="append", default=[])
    t.add_argument("--outcome-manifest-pin", action="append", default=[],
                   help="absolute LOCAL_STORE=SHA256 for a sealed outcome manifest; enables sidecar-only reads")
    t.add_argument("--epochs", type=int, default=1)
    t.add_argument("--lr", type=float, default=1.0e-4)
    t.add_argument("--head-lr", type=float, default=3e-4)
    t.add_argument("--readout-lr", type=float, default=1e-3)
    t.add_argument("--expect-init-belief-ll", type=float, default=None)
    t.add_argument("--head-warmup-buffers", type=int, default=4)
    t.add_argument("--weight-decay", type=float, default=0.01)
    t.add_argument("--belief-weight", type=float, default=1.0)
    t.add_argument("--q-weight", type=float, default=1.0)
    t.add_argument("--policy-weight", type=float, default=0.2)
    t.add_argument("--value-weight", type=float, default=1.0)
    t.add_argument("--reply-weight", type=float, default=0.2)
    t.add_argument("--seed", type=int, default=1)
    t.add_argument("--threads", type=int, default=12)
    t.add_argument("--loader-threads", type=int, default=3)
    t.add_argument("--buffer-chunks", type=int, default=24)
    t.add_argument("--suit-aug", action="store_true", help="uniformly relabel suits in each training batch")
    t.add_argument("--microbatch-rounds", type=int, help="maximum rounds per backward pass within a logical batch")
    t.add_argument("--rounds-per-batch", type=int, default=16)
    t.add_argument("--max-train-rows", type=int, default=None)
    t.add_argument("--capacity-window-seconds", type=float, help="measure a fresh training prefix, then calibrate")
    t.add_argument("--capacity-stats", action="store_true",
                   help="report throughput and post-step MPS allocations for each completed training leg")
    t.add_argument("--max-steps", type=int, default=None)
    t.add_argument("--expected-epoch-updates", type=int, nargs="+",
                   help="require these optimizer update counts before selecting or completing each epoch")
    t.add_argument("--preview-epoch-updates", action="store_true",
                   help="print a fresh fit's update schedule from metadata without starting training")
    t.add_argument("--preview-repeat-seed", type=int,
                   help="also require a seed repeat with the same play chunks and update schedule")
    t.add_argument("--calib-rows", type=int, default=180000)
    t.add_argument("--report-buffer", type=int, help="write cumulative epoch losses at this interior buffer boundary")
    t.add_argument("--pause-at-report", action="store_true",
                   help="checkpoint and exit 7 at the first epoch's report boundary; omit to continue")
    t.add_argument("--expect-resume-buffer", type=int,
                   help="require a matching first-epoch checkpoint at this buffer before training")
    t.add_argument("--recover-checkpoint-sha256", help="require these exact checkpoint bytes at an interior first-epoch buffer")
    t.add_argument("--save-every", type=float, default=600.0)
    t.add_argument("--exclude-seed-window", type=bs.seed_window, action="append", default=[])
    t.add_argument("--corpus-weight", action="append", default=[],
                   help="PREFIX=head:w[,head:w...]: loss weights of the rows of data dirs under PREFIX "
                        f"(heads {','.join(CORPUS_HEADS)}; default 1)")
    t.add_argument("--device", choices=("cpu", "mps"), default="cpu", help="where the model runs; batches are built on the CPU")
    t.add_argument("--bf16", action="store_true", help="autocast the training forward; evaluate and reduce losses in float32")
    t.add_argument("--require-finite-grad", action="store_true", help="abort before an optimizer update if the gradient norm is non-finite")
    t.add_argument("--bind-optimizer-mode", action="store_true", help="require the same AdamW mode on resume")
    t.add_argument("--fused-adamw", action="store_true", help="use fused AdamW for MPS train comparisons")
    c = sub.add_parser("cache")
    c.add_argument("--ckpt", required=True)
    c.add_argument("--data", nargs="+", required=True)
    c.add_argument("--calib-data", nargs="+", help="the dirs whose calib split is cached (default: --data)")
    c.add_argument("--out", required=True)
    c.add_argument("--store-map", action="append", default=[])
    c.add_argument("--outcome-manifest-pin", action="append", default=[],
                   help="absolute LOCAL_STORE=SHA256 for a sealed outcome manifest; enables sidecar-only reads")
    c.add_argument("--exclude-seed-window", type=bs.seed_window, action="append", default=[])
    c.add_argument("--calib-rows", type=int, default=180000)
    c.add_argument("--seed", type=int, default=1)
    c.add_argument("--group-chunks", type=int, default=24)
    c.add_argument("--encode-rounds-per-batch", type=int, default=CACHE_DEFAULT_ENCODE_ROUNDS,
                   help="maximum rounds per trunk forward for cache training and calibration shards")
    c.add_argument("--max-groups", type=int, default=None, help="only the first groups (smoke)")
    c.add_argument("--compress-cache", action="store_true", help="losslessly deflate NPZ members on disk")
    c.add_argument("--sample-train-rows", type=int,
                   help="cache a seeded sample of whole train chunks within this manifest row cap")
    c.add_argument("--worker", type=int, default=0)
    c.add_argument("--workers", type=int, default=1)
    c.add_argument("--threads", type=int, default=8)
    c.add_argument("--corpus-weight", action="append", default=[],
                   help="as train's: stores each leaf's value and reply weights in the cache (the polish uses them)")
    c.add_argument("--device", choices=("cpu", "mps"), default="cpu")
    p = sub.add_parser("polish")
    p.add_argument("--double-readout-width", action="store_true", default=argparse.SUPPRESS,
                   help="initialize a double-width readout body from the checkpoint, keeping the cached projections")
    p.add_argument("--ckpt", required=True)
    p.add_argument("--cache", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--epochs", type=int, default=12)
    p.add_argument("--lr", type=float, default=1e-3)
    p.add_argument("--weight-decay", type=float, default=0.01)
    p.add_argument("--reply-weight", type=float, default=0.2)
    p.add_argument("--batch", type=int, default=4096)
    p.add_argument("--threads", type=int, default=16)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--device", choices=("cpu", "mps"), default="cpu")
    p.add_argument("--end-of-trick-value-only", action="store_true", default=argparse.SUPPRESS,
                   help="average value loss over completed tricks only; train replies on all eligible leaves")
    p.add_argument("--teacher-dir", default=argparse.SUPPRESS, help="directory of sparse training-leaf targets")
    p.add_argument("--teacher-weight", type=float, default=argparse.SUPPRESS,
                   help="auxiliary outcome CE weight on labeled training leaves (default: 0)")
    p.add_argument("--epoch-checkpoint", action="store_true", default=argparse.SUPPRESS,
                   help="save completed epochs and resume an interrupted run on the same cache and device")
    p.add_argument("--prefetch", type=int, default=argparse.SUPPRESS, metavar="DEPTH",
                   help="prepare up to DEPTH minibatches (or, with --resident-shard, shards) ahead on one thread")
    p.add_argument("--defer-stats", action="store_true", default=argparse.SUPPRESS,
                   help="read the training sums to the host once per shard instead of every minibatch")
    p.add_argument("--resident-shard", action="store_true", default=argparse.SUPPRESS,
                   help="copy each shard to the device once and gather its minibatches there")
    m = sub.add_parser("mixpolish")
    m.add_argument("--ckpt", required=True)
    m.add_argument("--mix", required=True, help="sampled-world shards: train-*.npz and calib-*.npz")
    m.add_argument("--cache", required=True, help="the polish cache (true-world leaves, replies)")
    m.add_argument("--out", required=True)
    m.add_argument("--epochs", type=int, default=4)
    m.add_argument("--lr", type=float, default=3e-4)
    m.add_argument("--weight-decay", type=float, default=0.01)
    m.add_argument("--true-weight", type=float, default=0.25)
    m.add_argument("--reply-weight", type=float, default=0.2)
    m.add_argument("--decisions", type=int, default=256)
    m.add_argument("--batch", type=int, default=4096)
    m.add_argument("--threads", type=int, default=16)
    m.add_argument("--seed", type=int, default=1)
    e = sub.add_parser("export")
    e.add_argument("--ckpt", required=True)
    e.add_argument("--out", required=True)
    e.add_argument("--temperature", type=float, required=True, help="the belief output's temperature")
    e.add_argument("--note", default="")
    e.add_argument("--declare-package-out", help="portable unified trunk package used by the declare consumer")
    e.add_argument("--declare-out", help="declaration head bound to the portable trunk")
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return {"train": train, "export": export, "cache": cache, "polish": polish, "mixpolish": mixpolish}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
