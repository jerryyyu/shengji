"""DEV: linear concept probes on the frozen leaf value net, and how much of its trick-end error each concept explains.

Run as ``python -m dev.s210.concept_probe`` from the checkout root.  The report is a diagnostic
(``status: DIAGNOSTIC``); it authorizes no feature arm by itself.

Rows.  Every trick-end leaf (``leaf_scalars[:, 2] == 1``, ``server/shengji/train/unified_readout.py:94``)
of every decision row of the two pinned held-out extracts, built by ``ur.leaf_batch``
(``unified_readout.py:115``) exactly as ``dev/s175/reply_recall.py:117`` scores trick-end NLL.  Per leaf:

* ``h``: the output of ``readout.out_ln`` (``unified_readout.py:206``, applied at ``:222``), captured by a
  forward hook; the run refuses a batch where ``readout.value(h)`` differs from the model's ``leaf_value``;
* the value logits (``leaf_value``; 204 outcome classes, ``unified_readout.py:207``);
* ``nll``: cross-entropy of those logits against ``q_target[leaf_row]`` (the row's outcome class).

The forward runs in fp32 under ``torch.no_grad`` with one CPU thread.

Concepts, at the leaf's state, actor's frame.  ``planes[:, 0:4]`` (``unified_readout.py:169``) are the TRUE
card counts of the actor and the seats one, two and three places after it, after every play of the trick
(``:153`` subtracts each play from its seat); ``card_feat`` (``server/shengji/train/belief_history.py:66``)
is the round's per-card role: column ``is_trump`` (``:78``) and the one-hot effective suits ``eff_S``,
``eff_H``, ``eff_D``, ``eff_C`` (``:79``).  An effective side suit is one of those four columns holding
at least one card: three side suits under a suit trump (its own column is empty), four in no-trump.

(a) ``trump_count``: copies in the actor's hand whose ``is_trump`` is 1.
(b) ``voids``: (seat, effective side suit) pairs over the four seats where the seat's hand holds no card of
    that suit.  The kitty is not a seat.  At the last trick every hand is empty, so every pair is void.
(c) ``pair_count``: card indices of which the actor holds both copies.
(d) ``points_to_threshold``: ``40 - (attacker_points mod 40)``.  ``attacker_points`` is the decision row's
    ``min(rnd.attacker_points, 200) / 200`` input (``server/shengji/rl/encode.py:131``, column 508 of
    ``X``: 9 card planes, 5 trump-suit, 13 trump-rank and 4 banker columns before it), which counts the
    completed tricks only (``server/shengji/engine/round.py:300``), plus the finished trick's points
    (``leaf_scalars[:, 3] * 50``, ``unified_readout.py:95``) when its winner (``leaf_scalars[:, 4:8]``,
    ``:96``) is on the attacking side.  The actor's side is the ``is_attacker`` input (``encode.py:133``,
    column 510), cross-checked against the round's banker.  The 200 cap never binds before the round ends,
    and the kitty bonus, added only after the last trick (``round.py:313``), is not counted.
(e) ``lead_control``: 1 when the seat to lead next (``leaf_scalars[:, 8:12]``, ``unified_readout.py:97``,
    the trick's winner) is the actor or its partner (relative seat 0 or 2), else 0.
(f) ``longest_side_suit``: the actor's most cards in one effective side suit.

Split.  Probes and residual maps are fit on the first ``--holdout`` leg and scored on the second.  A deal
in both legs refuses.

Probe.  Ridge regression from ``h`` standardized with the fit leg's mean and standard deviation (a constant
column is left centred), closed form with ``lambda = 1e-3 * mean(diag(Z'Z))``; ``R^2 = 1 - SSE / SST`` on the
evaluation leg (``SST`` about the evaluation mean; a concept constant there reports ``r2: null``).

Residual share.  Each concept value is clipped to ``0..15`` (16 bins); a bin maps to the fit leg's mean NLL
in that bin (a bin empty on the fit leg maps to the fit leg's mean NLL).  On the evaluation leg
``E = 1 - SSE(nll - map(c)) / SSE(nll - mean_fit_nll)``.  ``LB80`` is the 20th percentile of ``E`` over 4096
deal-cluster bootstrap draws of the evaluation leg's deals (seed 210, the same draws for every concept).

Verdict.  A concept clears when ``R^2 < 0.5`` and ``E >= 0.05`` and ``LB80 > 0``; ``pass_bar_met`` is two
or more clearing concepts.  Exposure of the legs through the checkpoint's lineage is cleared outside this
reader.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from collections.abc import Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import torch

from dev.s175 import heldout_loss as held
from shengji.rl.encode import N_CARDS
from shengji.train import belief_seq as bs
from shengji.train import unified_readout as ur
from shengji.train import unified_seq as us
from shengji.train.belief_history import CARD_FEATURES

SCHEMA = "shengji-s210-concept-probe-v1"
CONCEPTS = ("trump_count", "voids", "pair_count", "points_to_threshold", "lead_control", "longest_side_suit")
HIDDEN_LAYER = "out_ln"
R2_BAR = 0.5
SHARE_BAR = 0.05
MIN_CLEARING = 2
BINS = 16
DRAWS = 4096
DRAW_CHUNK = 64
SEED = 210
LB_PERCENTILE = 20
RIDGE_SCALE = 1e-3
THRESHOLD = 40
ATTACKER_POINTS_COL = 9 * N_CARDS + 5 + 13 + 4
IS_ATTACKER_COL = ATTACKER_POINTS_COL + 2
_TRUMP = CARD_FEATURES.index("is_trump")
_SIDE = [CARD_FEATURES.index(f"eff_{suit}") for suit in "SHDC"]


# ------------------------------------------------------------------ concepts

def _whole(values: np.ndarray, scale: float, what: str) -> np.ndarray:
    scaled = np.asarray(values, np.float64) * scale
    out = np.round(scaled)
    if np.any(np.abs(scaled - out) > 0.25):
        raise ValueError(f"{what} is not a whole number")
    return out.astype(np.int64)


def attacker_points(x: np.ndarray, scalars: np.ndarray, actor_attacks: np.ndarray) -> np.ndarray:
    """Attacker points after the finished trick: completed tricks at the decision plus this trick when an
    attacker won it."""
    before = _whole(x[:, ATTACKER_POINTS_COL], 200.0, "attacker points")
    trick = _whole(scalars[:, 3], 50.0, "trick points")
    if np.any(before % 5) or np.any(trick % 5):
        raise ValueError("points are not multiples of five")
    winner = scalars[:, 4:8].argmax(1)
    won = (winner % 2 == 0) == actor_attacks
    return before + np.where(won, trick, 0)


def card_concepts(planes: np.ndarray, card_feat: np.ndarray) -> dict[str, np.ndarray]:
    """``trump_count``, ``voids``, ``pair_count`` and ``longest_side_suit`` of ``(L, >=4, 54)`` leaf planes
    under ``(L, 54, F)`` card features."""
    hands = _whole(planes[:, :4], 1.0, "a hand count")
    if np.any(hands < 0) or np.any(hands > 2):
        raise ValueError("a hand count is outside 0..2")
    side = card_feat[:, :, _SIDE] > 0.5
    lengths = np.einsum("lsc,lck->lsk", hands, side.astype(np.int64))
    present = side.any(1)
    trump = card_feat[:, :, _TRUMP] > 0.5
    return {
        "trump_count": (hands[:, 0] * trump).sum(1),
        "voids": ((lengths == 0) & present[:, None, :]).sum((1, 2)),
        "pair_count": (hands[:, 0] == 2).sum(1),
        "longest_side_suit": lengths[:, 0].max(1),
    }


def leaf_concepts(batch: Mapping[str, np.ndarray], leaves: Mapping[str, np.ndarray]) -> dict[str, np.ndarray]:
    """Every concept of every leaf in ``leaves`` (all trick-end leaves of ``batch``)."""
    scalars = leaves["scalars"]
    if np.any(scalars[:, 2] != 1):
        raise ValueError("concepts are defined at trick-end leaves only")
    row = leaves["row"]
    x = batch["X"][row]
    flag = x[:, IS_ATTACKER_COL]
    if np.any((flag != 0) & (flag != 1)):
        raise ValueError("the attacker flag is not 0 or 1")
    actor_attacks = flag == 1
    if np.any(actor_attacks != ((batch["seat"] - batch["banker"][batch["rr"]]) % 2 == 1)[row]):
        raise ValueError("the attacker flag disagrees with the round's banker")
    out = card_concepts(leaves["planes"], batch["card_feat"][batch["rr"][row]])
    out["points_to_threshold"] = THRESHOLD - attacker_points(x, scalars, actor_attacks) % THRESHOLD
    out["lead_control"] = (scalars[:, 8:12].argmax(1) % 2 == 0).astype(np.int64)
    return {name: out[name] for name in CONCEPTS}


# ------------------------------------------------------------------ forward

def hidden_and_logits(model: torch.nn.Module, tb: Mapping[str, torch.Tensor]) -> tuple[torch.Tensor, torch.Tensor]:
    """The hidden layer's output on every leaf and the model's leaf value logits, from one forward."""
    seen: list[torch.Tensor] = []
    layer = getattr(model.readout, HIDDEN_LAYER)
    handle = layer.register_forward_hook(lambda _module, _inputs, output: seen.append(output))
    try:
        logits = model(tb)["leaf_value"]
    finally:
        handle.remove()
    if len(seen) != 1:
        raise ValueError("the hidden layer did not run exactly once")
    if not torch.allclose(model.readout.value(seen[0]), logits, rtol=1e-5, atol=1e-5):
        raise ValueError("the value head does not read the captured hidden layer")
    return seen[0], logits


def _batch_rows(model: torch.nn.Module, part: Mapping[str, Any], batch_ids: tuple[np.ndarray, np.ndarray], *,
                device: str) -> dict[str, np.ndarray]:
    rounds, rows = batch_ids
    batch = bs.make_batch(part, rounds, rows)
    leaves = ur.leaf_batch(batch)
    tb = us.to_device({**batch, **{f"leaf_{key}": value for key, value in leaves.items()}}, device)
    h, logits = hidden_and_logits(model, tb)
    end = leaves["scalars"][:, 2] == 1
    mask = torch.from_numpy(end).to(device)
    target = torch.from_numpy(part["q_target"][rows][leaves["row"][end]].astype(np.int64)).to(device)
    nll = torch.nn.functional.cross_entropy(logits[mask].float(), target, reduction="none")
    out = leaf_concepts(batch, {key: value[end] for key, value in leaves.items()})
    out.update(h=h[mask].float().cpu().numpy(), nll=nll.double().cpu().numpy(),
               deal=part["deal"][rows][leaves["row"][end]].astype(np.uint64))
    if not np.isfinite(out["nll"]).all() or not np.isfinite(out["h"]).all():
        raise ValueError("nonfinite hidden state or trick-end loss")
    return out


def collect_leg(model: torch.nn.Module, parts: Iterable[Mapping[str, Any]], *, device: str,
                rounds_per_batch: int) -> dict[str, np.ndarray]:
    """``h``, ``nll``, ``deal`` and every concept of every trick-end leaf of one leg, plus its row count."""
    chunks: dict[str, list[np.ndarray]] = {}
    rows = 0
    with torch.no_grad():
        for part in parts:
            rows += len(part["X"])
            batches = (_batch_rows(model, part, ids, device=device)
                       for ids in bs.round_batches(part, rounds_per_batch, None))
            for key, value in ((k, v) for out in batches for k, v in out.items()):
                chunks.setdefault(key, []).append(value)
    if not chunks:
        raise ValueError("a leg has no trick-end leaves")
    out = {key: np.concatenate(values) for key, values in chunks.items()}
    out["rows"] = np.asarray(rows)
    return out


# ------------------------------------------------------------------ statistics

def ridge_r2(h_fit: np.ndarray, y_fit: np.ndarray, *, h_eval: np.ndarray, y_eval: np.ndarray) -> float | None:
    """Evaluation-leg ``R^2`` of a ridge probe fit on the fit leg (``None`` when ``y_eval`` is constant)."""
    mean, sd = h_fit.mean(0), h_fit.std(0)
    sd = np.where(sd > 0, sd, 1.0)
    z_fit, z_eval = (h_fit - mean) / sd, (h_eval - mean) / sd
    gram = z_fit.T @ z_fit
    lam = RIDGE_SCALE * float(np.mean(np.diag(gram)))
    y_mean = float(y_fit.mean())
    weights = np.linalg.solve(gram + lam * np.eye(len(gram)), z_fit.T @ (y_fit - y_mean))
    sst = float(((y_eval - y_eval.mean()) ** 2).sum())
    if sst == 0:
        return None
    sse = float(((y_eval - (z_eval @ weights + y_mean)) ** 2).sum())
    return 1.0 - sse / sst


def bin_map(c_fit: np.ndarray, nll_fit: np.ndarray) -> np.ndarray:
    """``(16,)`` the fit leg's mean NLL in each clipped concept bin (its overall mean where a bin is empty)."""
    bins = np.clip(c_fit, 0, BINS - 1)
    counts = np.bincount(bins, minlength=BINS)
    sums = np.bincount(bins, weights=nll_fit, minlength=BINS)
    return np.where(counts > 0, sums / np.maximum(counts, 1), float(nll_fit.mean()))


def deal_sse(*, c_eval: np.ndarray, nll_eval: np.ndarray, deal_index: np.ndarray, mapping: np.ndarray,
             base: float) -> np.ndarray:
    """``(2, D)`` per-deal SSE of the evaluation NLL about the concept map and about the fit leg's mean."""
    pred = mapping[np.clip(c_eval, 0, BINS - 1)]
    deals = int(deal_index.max()) + 1
    return np.stack([np.bincount(deal_index, weights=(nll_eval - pred) ** 2, minlength=deals),
                     np.bincount(deal_index, weights=(nll_eval - base) ** 2, minlength=deals)])


def bootstrap_lb80(sse: np.ndarray) -> float:
    """The 20th percentile of ``1 - SSE_map / SSE_base`` over deal-cluster bootstrap draws."""
    rng = np.random.default_rng(SEED)
    deals = sse.shape[1]
    shares = []
    for start in range(0, DRAWS, DRAW_CHUNK):
        idx = rng.integers(0, deals, size=(min(DRAW_CHUNK, DRAWS - start), deals))
        shares.append(1.0 - sse[0][idx].sum(1) / sse[1][idx].sum(1))
    return float(np.percentile(np.concatenate(shares), LB_PERCENTILE))


def clears(r2: float | None, share: float, lb80: float) -> bool:
    return r2 is not None and r2 < R2_BAR and share >= SHARE_BAR and lb80 > 0


def verdict(results: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    clearing = [name for name, result in results.items() if clears(result["r2"], result["share"], result["lb80"])]
    return {"clearing_concepts": clearing, "pass_bar_met": len(clearing) >= MIN_CLEARING}


def _moments(values: np.ndarray) -> dict[str, float]:
    return {"mean": float(values.mean()), "std": float(values.std())}


def concept_result(name: str, fit: Mapping[str, np.ndarray], held_out: Mapping[str, np.ndarray]) -> dict[str, Any]:
    c_fit, c_eval = fit[name], held_out[name]
    if np.any(c_fit < 0) or np.any(c_eval < 0):
        raise ValueError(f"{name}: a negative concept value")
    _, deal_index = np.unique(held_out["deal"], return_inverse=True)
    base = float(fit["nll"].mean())
    sse = deal_sse(c_eval=c_eval, nll_eval=held_out["nll"], deal_index=deal_index,
                   mapping=bin_map(c_fit, fit["nll"]), base=base)
    share = 1.0 - float(sse[0].sum() / sse[1].sum())
    r2 = ridge_r2(fit["h"].astype(np.float64), c_fit.astype(np.float64),
                  h_eval=held_out["h"].astype(np.float64), y_eval=c_eval.astype(np.float64))
    lb80 = bootstrap_lb80(sse)
    return {"r2": r2, "share": share, "lb80": lb80, "clears": clears(r2, share, lb80),
            "fit": _moments(c_fit), "eval": _moments(c_eval)}


def analyse(fit: Mapping[str, np.ndarray], held_out: Mapping[str, np.ndarray]) -> dict[str, Any]:
    if np.intersect1d(fit["deal"], held_out["deal"]).size:
        raise ValueError("a deal appears in both legs")
    results = {name: concept_result(name, fit, held_out) for name in CONCEPTS}
    legs = {role: {"rows": int(leg["rows"]), "trick_end_leaves": len(leg["nll"]),
                   "deals": len(np.unique(leg["deal"])), "mean_nll": float(leg["nll"].mean())}
            for role, leg in (("fit", fit), ("eval", held_out))}
    return {"concepts": results, "legs": legs, **verdict(results)}


# ------------------------------------------------------------------ CLI

def _checkpoint(path: Path, expected: str) -> torch.nn.Module:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"{path}: expected a local checkpoint file")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f"{path}: checkpoint differs from its pinned sha256")
    model, _ = ur.load_checkpoint(io.BytesIO(raw))
    return model.float().eval()


def _legs(holdouts: Sequence[Sequence[str]]) -> tuple[list[Path], dict[str, dict[str, str]], dict[str, str]]:
    if len(holdouts) != 2:
        raise ValueError("expected exactly two --holdout legs (fit, then evaluation)")
    roots = [Path(item[0]).resolve(strict=True) for item in holdouts]
    if roots[0] == roots[1] or roots[0].is_relative_to(roots[1]) or roots[1].is_relative_to(roots[0]):
        raise ValueError("the two held-out legs must be distinct, non-nested roots")
    sealed = {str(root / "rt4-extract"): {"rt4-extract/manifest.json": labels,
                                          "rt4-extract/hist/manifest.json": history}
              for root, (_, labels, history, _) in zip(roots, holdouts, strict=True)}
    pins = {str(root / "store"): item[3] for root, item in zip(roots, holdouts, strict=True)}
    return roots, sealed, pins


def _leg_parts(entries: Sequence[Mapping[str, Any]], index: held._SealedOutcomeIndex) -> Iterator[dict]:
    verified = bs._Verified()
    return (us.load_unified_part(entry, verified, index) for entry in entries)


def _write_once(path: Path, report: Mapping[str, Any]) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "w") as stream:
        stream.write(json.dumps(report, allow_nan=False, indent=2) + "\n")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--checkpoint-sha256", required=True)
    parser.add_argument("--holdout", action="append", nargs=4, required=True,
                        metavar=("LEG_ROOT", "EXTRACT_SHA256", "HISTORY_SHA256", "STORE_SHA256"))
    parser.add_argument("--max-rows", type=int, required=True)
    parser.add_argument("--device", choices=("cpu", "mps"), default="cpu")
    parser.add_argument("--rounds-per-batch", type=int, default=16)
    parser.add_argument("--out", type=Path, required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.max_rows < 1 or args.rounds_per_batch < 1:
        raise ValueError("expected positive row and batch limits")
    if args.out.exists() or args.out.is_symlink():
        raise FileExistsError(f"{args.out}: the report is written once")
    roots, sealed, pins = _legs(args.holdout)
    torch.set_num_threads(1)
    model = _checkpoint(args.checkpoint, args.checkpoint_sha256).to(args.device)
    index = held._SealedOutcomeIndex([], pins)
    entries, coverage = held._entries(list(sealed), sealed=sealed, index=index)
    if sum(entry["rows"] for entry in entries) > args.max_rows:
        raise ValueError("the held-out legs exceed the row cap")
    fit, held_out = (
        collect_leg(model, _leg_parts([e for e in entries if e["dir"] == extract], index),
                    device=args.device, rounds_per_batch=args.rounds_per_batch)
        for extract in sealed)
    report = {"schema": SCHEMA, "status": "DIAGNOSTIC", "cluster_unit": "deal",
              "checkpoint_sha256": args.checkpoint_sha256, "fit_leg": str(roots[0]), "eval_leg": str(roots[1]),
              "holdout_manifests": sealed, "outcome_manifest_sha256": pins, "rows_by_extract": coverage,
              "bars": {"r2_below": R2_BAR, "share_at_least": SHARE_BAR, "lb80_above": 0.0,
                       "clearing_concepts_at_least": MIN_CLEARING, "draws": DRAWS, "seed": SEED, "bins": BINS},
              "external_exposure_clearance_required": True, **analyse(fit, held_out)}
    _write_once(args.out, report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
