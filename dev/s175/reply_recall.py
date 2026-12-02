"""Compare top-four legal reply recall on a supplied held-out extract cohort.

Each same-trick reply leaf is one observation. Reconstruct the full-information
follow from the label and history extracts, rank the served policy's capped
legal list, and test whether the accepted continuation appears in the first
four. The metric includes singleton lists and counts replies omitted by the
cap as misses. It evaluates the learned shortlist before the search adds its
heuristic candidate or scores children. Reply-only scoring does not need round outcomes. Supplying outcome store pins also
measures end-of-trick value NLL in the same forward pass. Its one-sided 80%
lower bound is on absolute NLL improvement; the relative point gain is a fraction.
Reserve the held-out cohort externally and verify deal exposure through every
checkpoint's full lineage, including the polish cache, before scoring. This
diagnostic checks the recorded fit and calibration paths for overlap.
"""
import argparse
import hashlib
import io
import json
from collections import defaultdict
from pathlib import Path
from statistics import NormalDist
from types import SimpleNamespace

import numpy as np
import torch

from shengji.engine.cards import Ordering, card_rank, card_suit
from shengji.engine.legal import validate_follow
from shengji.engine.round import Trick, TrickPlay
from shengji.rl.encode import CARD_INDEX
from shengji.train import belief_history as bh
from shengji.train import belief_seq as bs
from shengji.train import pv_tree_search as pv
from shengji.train import unified_readout as ur
from shengji.train import unified_seq as us

if __package__:
    from . import heldout_loss as held
else:
    import heldout_loss as held


TOP_K = 4
CARD_CODES = np.asarray(sorted(CARD_INDEX, key=CARD_INDEX.get))
RANK_COL = bh.CARD_FEATURES.index("is_rank_card")
SUIT_RANK_COL = bh.CARD_FEATURES.index("is_trump_suit_rank")
SEAT_COL = bh.TOKEN_INT.index("seat")
POS_COL = bh.TOKEN_INT.index("pos")
TRICK_COL = bh.TOKEN_INT.index("trick")


def _ordering(features):
    ranks = {card_rank(code) for code in CARD_CODES[features[:, RANK_COL] == 1]}
    suited = CARD_CODES[features[:, SUIT_RANK_COL] == 1]
    if len(ranks) != 1 or None in ranks or len(suited) > 1:
        raise ValueError("history has ambiguous trump ordering")
    ordering = Ordering(card_suit(suited[0]) if len(suited) else None, ranks.pop())
    if not np.array_equal(bh.card_features(ordering), features):
        raise ValueError("reconstructed trump ordering differs from history")
    return ordering


def _cards(counts):
    """Expand multiplicities in the follow enumerator's lexicographic card order."""
    return sorted(np.repeat(CARD_CODES, counts.astype(np.int64)).tolist())


def _legal_reply(hand, lead, observed, ordering, policy):
    validate_follow(observed, hand, lead, ordering)
    # The serving follow list depends only on this hand, lead and trump ordering.
    state = SimpleNamespace(hands=[hand], trick=Trick(leader=1, plays=[TrickPlay(1, lead)]), ordering=ordering)
    actions, scores = pv.legal_replies(policy, state, 0, None)
    try:
        target = actions.index(observed)
    except ValueError:
        if len(actions) < policy.cap:
            raise ValueError("complete legal reply list omitted the observed follow") from None
        target = None
    return actions, scores, target


def _reply_groups(batch, leaves, deals, policy):
    groups = defaultdict(list)
    for i in np.flatnonzero(leaves["has_reply"]):
        row = leaves["row"][i]
        groups[int(batch["rr"][row]), int(batch["ply"][row] + leaves["k"][i] + 1)].append(i)
    tokens = batch["tok_int"]
    orderings = {}
    for (rr, ply), ids in groups.items():
        rows = leaves["row"][ids]
        seat, pos, trick = tokens[rr, ply, [SEAT_COL, POS_COL, TRICK_COL]]
        lead_ply = ply - pos
        if (pos not in (1, 2, 3) or lead_ply < 0
                or tuple(tokens[rr, lead_ply, [POS_COL, TRICK_COL]]) != (0, trick)):
            raise ValueError("reply leaf has no same-trick lead in history")
        next_seat = (seat - batch["seat"][rows]) % 4
        hands = leaves["planes"][ids, next_seat]
        deal = deals[rows[0]]
        if (not np.all(hands == hands[0]) or not np.all(deals[rows] == deal)
                or not np.all(leaves["reply"][ids] == batch["tok_cards"][rr, ply])):
            raise ValueError("reply leaves disagree on the hand, label or deal for one continuation")
        if rr not in orderings:
            orderings[rr] = _ordering(batch["card_feat"][rr])
        actions, scores, target = _legal_reply(_cards(hands[0]), _cards(batch["tok_cards"][rr, lead_ply]),
                                               _cards(leaves["reply"][ids[0]]), orderings[rr], policy)
        yield int(deal), ids, actions, scores, target


def _hits(rows, actions, scores, target):
    if target is None:
        return 0
    if len(actions) <= TOP_K:
        return len(rows)
    return sum(target in pv._top_replies(scores, row, TOP_K) for row in rows)


def _end_nll(value_logits, leaves, row_deals, targets, totals):
    end = leaves["scalars"][:, 2] == 1
    rows = leaves["row"][end]
    if not np.array_equal(np.sort(rows), np.arange(len(row_deals))):
        raise ValueError("expected exactly one trick-end leaf per decision")
    labels = torch.from_numpy(targets[rows].astype(np.int64))
    losses = torch.stack([
        torch.nn.functional.cross_entropy(logits[end], labels, reduction="none")
        for logits in value_logits
    ]).double().numpy()
    if not np.isfinite(losses).all():
        raise ValueError("nonfinite trick-end value loss")
    deals = row_deals[rows]
    for deal in np.unique(deals):
        mask = deals == deal
        totals[int(deal)] += np.r_[mask.sum(), losses[:, mask].sum(axis=1)]


def _end_comparison(totals, arm):
    counts, baseline, candidate = totals[:, 0], totals[:, 1], totals[:, 2 + arm]
    stats = held._head_result(baseline, candidate, counts, "trick-end value")
    if stats["baseline_loss"] <= 0:
        raise ValueError("relative NLL improvement needs a positive baseline")
    gain = -stats["delta"]
    return dict(leaves=stats["count"], deals=stats["deals"], baseline_nll=stats["baseline_loss"],
                candidate_nll=stats["candidate_loss"], absolute_improvement=gain,
                relative_improvement=gain / stats["baseline_loss"],
                absolute_improvement_lower80=gain - NormalDist().inv_cdf(.80) * stats["delta_se"])


def compare(baseline, candidates, parts, *, reply_cap, rounds_per_batch=16, score_end_value=False):
    """Return paired recall and legal listing coverage over distinct deals."""
    if reply_cap < TOP_K or rounds_per_batch < 1 or not candidates:
        raise ValueError("expected a reply cap of at least four, a positive batch size, and a candidate")
    models = [baseline, *candidates.values()]
    for model in models:
        model.eval()
    policy = SimpleNamespace(cap=reply_cap)
    counts_by_deal = defaultdict(int)
    hits_by_deal = defaultdict(lambda: np.zeros(len(models), dtype=np.int64))
    end_by_deal = defaultdict(lambda: np.zeros(1 + len(models), dtype=np.float64))
    listed = singletons = 0
    with torch.inference_mode():
        for part in parts:
            for rounds, rows in bs.round_batches(part, rounds_per_batch, None):
                batch = bs.make_batch(part, rounds, rows)
                leaves = ur.leaf_batch(batch)
                tb = us.to_device({**batch, **{f"leaf_{key}": value for key, value in leaves.items()}}, "cpu")
                logits, value_logits = [], []
                for model in models:
                    out = model(tb)
                    logits.append(out["leaf_reply"].numpy().astype(np.float64))
                    if score_end_value:
                        value_logits.append(out["leaf_value"])
                if score_end_value:
                    _end_nll(value_logits, leaves, part["deal"][rows], part["q_target"][rows], end_by_deal)
                for scores in logits:
                    if scores.shape != leaves["reply"].shape or not np.isfinite(scores[leaves["has_reply"]]).all():
                        raise ValueError("expected finite card logits on each reply leaf")
                for deal, ids, actions, scores, target in _reply_groups(batch, leaves, part["deal"][rows], policy):
                    counts_by_deal[deal] += len(ids)
                    listed += len(ids) * (target is not None)
                    singletons += len(ids) * (len(actions) == 1)
                    hits_by_deal[deal] += [_hits(arm[ids], actions, scores, target) for arm in logits]

    counts = np.asarray(list(counts_by_deal.values()), dtype=np.int64)
    if not len(counts):
        raise ValueError("reply recall: no scored targets")
    hits = np.stack([hits_by_deal[deal] for deal in counts_by_deal])
    end_totals = np.stack(list(end_by_deal.values())) if score_end_value else None
    comparisons = {}
    for i, name in enumerate(candidates, start=1):
        result = held._head_result(hits[:, 0], hits[:, i], counts, "reply recall")
        result["baseline_recall_at_4"] = result.pop("baseline_loss")
        result["candidate_recall_at_4"] = result.pop("candidate_loss")
        if end_totals is not None:
            result["trick_end_value"] = _end_comparison(end_totals, i - 1)
        comparisons[name] = result
    return dict(reply_leaves=int(counts.sum()), listed_reply_leaves=listed,
                singleton_reply_leaves=singletons, candidates=comparisons)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--candidate", required=True, action="append")
    parser.add_argument("--data", nargs="+", required=True, help="extract roots whose splits form the held-out cohort")
    parser.add_argument("--max-rows", required=True, type=int)
    parser.add_argument("--reply-cap", required=True, type=int, help="follow enumeration cap of the policy under study")
    parser.add_argument("--rounds-per-batch", default=16, type=int)
    parser.add_argument("--end-value-store", nargs=2, action="append", metavar=("STORE", "MANIFEST_SHA256"),
                        help="also score trick-end value NLL using these reserved, pinned outcome sidecars")
    parser.add_argument("--threads", default=1, type=int)
    args = parser.parse_args(argv)
    if min(args.max_rows, args.rounds_per_batch, args.threads) < 1 or args.reply_cap < TOP_K:
        parser.error("row cap, batch size and threads must be positive and reply cap must be at least four")
    baseline_path = Path(args.baseline).resolve(strict=True)
    candidate_paths = [Path(path).resolve(strict=True) for path in args.candidate]
    if len(set(candidate_paths)) != len(candidate_paths) or baseline_path in candidate_paths:
        parser.error("checkpoint paths must be distinct")
    roots = [Path(path).resolve(strict=True) for path in args.data]

    torch.set_num_threads(args.threads)
    models, digests = {}, {}
    for path in [baseline_path, *candidate_paths]:
        raw = path.read_bytes()
        models[str(path)], saved = ur.load_checkpoint(io.BytesIO(raw))
        held._check_exposure(path, saved, roots, baseline=path == baseline_path)
        digests[str(path)] = hashlib.sha256(raw).hexdigest()

    entries, coverage = held._entries([str(root) for root in roots])
    rows = sum(entry["rows"] for entry in entries)
    if rows > args.max_rows:
        raise ValueError(f"held-out extracts have {rows} rows, above the declared cap {args.max_rows}")
    inventory = [(entry["rows"], entry["sha256"], entry["hist_sha256"]) for entry in entries]
    inventory_sha256 = hashlib.sha256(json.dumps(inventory, separators=(",", ":")).encode()).hexdigest()
    verified = bs._Verified()
    pins = {}
    for path, digest in args.end_value_store or ():
        local = str(Path(path).resolve(strict=True))
        if local in pins or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            parser.error("expected a unique store with a lowercase SHA-256 manifest pin")
        pins[local] = digest
    if pins:
        if {store for entry in entries for store in entry["stores"]} != set(pins):
            raise ValueError("outcome stores differ from the explicit reservation")
        index = held._SealedOutcomeIndex([], pins)
        parts = (us.load_unified_part(entry, verified, index) for entry in entries)
    else:
        parts = (bs.load_part(entry, bs.ROW_KEYS, verified) for entry in entries)
    comparison = compare(models.pop(str(baseline_path)), models, parts,
                         reply_cap=args.reply_cap, rounds_per_batch=args.rounds_per_batch, score_end_value=bool(pins))
    result = dict(schema="shengji-heldout-legal-reply-recall-v1", status="DIAGNOSTIC", cluster_unit="deal",
                  baseline=str(baseline_path), checkpoint_sha256=digests, rows_by_extract=coverage,
                  extract_shard_inventory_sha256=inventory_sha256,
                  exposure_check="recorded_fit_path_overlap", external_exposure_clearance_required=True,
                  reply_cap=args.reply_cap, max_rows=args.max_rows, **comparison)
    if pins:
        result.update(schema="shengji-heldout-reply-and-trick-end-value-v1", outcome_manifest_sha256=pins)
    print(json.dumps(result, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
