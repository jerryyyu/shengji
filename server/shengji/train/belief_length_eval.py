"""Paired, empirical void coverage for the plain and joint-length proposals."""
import argparse
import hashlib
import json
from collections import defaultdict
from math import isfinite
from pathlib import Path
import re
from time import perf_counter

import numpy as np

from ..ai.belief_numpy import load_belief_numpy
from . import belief_seq as bs
from .belief_eval import known_counts
from .belief_labels import stored_deal_id
from .belief_length_loss import MarginalLoss
from .belief_lengths import load_length_checkpoint


# First-hit timing depends on the hidden labels. Its reserved deck cannot supply research evidence.
TIMING_DEAL_ID = int(stored_deal_id(
    "deck:fcc4c96f6c3e128a1624601d68bb3279060ba31f59727caab7fb9bc69b0ee5a0"))

OFFLINE_WORLDS = 64
OFFLINE_LL_REPLICATES = 8
OFFLINE_LL_MAX_DRAWS = 128
# Two-sided 95% Student-t critical value for eight independent replicates.
_T95_DF7 = 2.364624251592785


class VoidCounts:
    def __init__(self):
        self.bins = np.zeros((10, 3), dtype=np.float64)
        self.missed = 0

    def add(self, probability, truth):
        index = min(int(probability * 10), 9)
        self.bins[index] += [1, probability, truth]
        self.missed += int(truth and probability == 0)

    def report(self):
        pairs, _, voids = self.bins.sum(0)
        return {"candidate_pairs": int(pairs), "true_voids": int(voids),
                "missed_voids": self.missed,
                "miss_rate": self.missed / voids if voids else None,
                "sampled_void_ece": abs(self.bins[:, 1] - self.bins[:, 2]).sum() / pairs
                if pairs else None}


def decision(part, row):
    """Rebuild actor-visible inference inputs from a residualized extract row."""
    hist = part["_rounds"]
    r, ply = part["row_round"][row], part["row_ply"][row]
    raw = part["X"][row:row + 1].astype(np.float32)
    planes = bs.row_card_planes(raw)[0]
    pins = known_counts(raw)[0]
    # The base unseen plane counts half copies and includes the actor's own kitty.
    copies = 2 * planes[:, 8] - planes[:, 9] - pins.sum(1)
    if (copies < 0).any() or not np.array_equal(copies, copies.astype(int)):
        raise ValueError("invalid public residual counts")
    sizes = part["sizes"][row]
    if copies.sum() != sizes.sum():
        raise ValueError("public residual counts disagree with hand sizes")
    inp = {k: hist[k][r, :ply] for k in ("tok_int", "tok_f", "tok_cards", "tok_att")}
    inp.update(X=np.r_[raw[0], sizes.astype(np.float32) / 25], row_card=planes,
               M=part["M"][row], n_c=copies.astype(int), sizes=sizes, K=pins,
               banker=int(hist["banker"][r]), seat=int(part["row_seat"][row]),
               card_feat=hist["card_feat"][r])
    return inp


def _cohort_spec(path, belief_sha256, expected_sha256=None):
    raw = Path(path).read_bytes()
    if expected_sha256 is not None and hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("wrong evaluation cohort sha256")
    cohort = json.loads(raw)
    if cohort.get("belief_sha256", belief_sha256) != belief_sha256:
        raise ValueError("cohort belongs to a different belief package")
    source = cohort.get("source", {})
    pins = source.get("extract_manifest_sha256"), source.get("history_manifest_sha256")
    return cohort, pins


def _cohort_members(cohort):
    items = cohort["deals"]
    if not isinstance(items, list) or not items:
        raise ValueError("empty or malformed evaluation cohort")
    expected, seeds, ids = {}, set(), set()
    for item in items:
        seed, deck, rows = item["seed"], item["deal_key"], item["rows"]
        if (type(seed) is not int or seed < 0 or type(rows) is not int or rows < 1
                or not isinstance(deck, str) or not re.fullmatch(r"deck:[0-9a-f]{64}", deck)):
            raise ValueError("invalid evaluation cohort member")
        deal = int(stored_deal_id(deck))
        if seed in seeds or deal in ids:
            raise ValueError("duplicate seed or deal in evaluation cohort")
        expected[seed, deal] = rows
        seeds.add(seed)
        ids.add(deal)
    return expected, seeds, ids


def cohort_selection(path, extract, belief_sha256):
    """Expected test rows keyed by both recorded round seed and dealt deck."""
    cohort, pins = _cohort_spec(path, belief_sha256)
    root = Path(extract)
    manifests = (root / "manifest.json", root / "hist" / "manifest.json")
    for name, file, pin in zip(("extract", "history"), manifests, pins):
        if pin is not None and pin != hashlib.sha256(file.read_bytes()).hexdigest():
            raise ValueError(f"cohort belongs to a different {name} manifest")
    return _cohort_members(cohort)


def _upper_bar(value, limit):
    verdict = "INCONCLUSIVE"
    if value is not None and isfinite(value):
        verdict = "PASS" if value <= limit else "FAIL"
    return {"value": value, "limit": limit, "verdict": verdict}


def _offline_board_readout(report):
    """Judge proposal metrics and Monte Carlo precision on the selected held-out rows."""
    banker = report["arms"]["joint"]["banker"]
    ece = banker["sampled_void_ece"] if banker["candidate_pairs"] > 0 else None
    miss = banker["miss_rate"] if banker["true_voids"] > 0 else None
    loss = report["nonbanker_marginal_log_loss"]
    delta, interval, verdict = None, None, "INCONCLUSIVE"
    if (loss is not None and loss["scored_decisions"] > 0 and loss["hidden_copies"] > 0
            and loss["unresolved_copy_observations"] == 0 and loss["skipped_after_censor"] == 0):
        delta = loss["joint_minus_baseline_nats_per_copy"]
        se = loss["monte_carlo_standard_error"]
        if delta is not None and isfinite(delta) and se is not None and isfinite(se) and se >= 0:
            half_width = _T95_DF7 * se
            interval = [delta - half_width, delta + half_width]
            if interval[1] <= 0.002:
                verdict = "PASS"
            elif interval[0] > 0.002:
                verdict = "FAIL"

    metrics = {"banker_side_suit_void_ece": _upper_bar(ece, 0.02),
               "banker_side_suit_void_miss_rate": _upper_bar(miss, 0.03),
               "nonbanker_log_loss_delta_nats_per_copy": {
                   "value": delta, "limit": 0.002, "verdict": verdict,
                   "approx_mc95_on_fixed_rows": interval,
               }}
    verdicts = {metric["verdict"] for metric in metrics.values()}
    overall = "INCONCLUSIVE"
    if "FAIL" in verdicts:
        overall = "FAIL"
    elif verdicts == {"PASS"}:
        overall = "PASS"
    return {"scope": "offline_proposal", "verdict": overall, "metrics": metrics}


def evaluate(extract, head, training, belief, seed, worlds=OFFLINE_WORLDS, *, ll_max_draws=None,
             ll_replicates=4, cohort=None, timing_only=False, ll_stop_on_censor=False,
             manifest_sha256=None, cohort_sha256=None, offline_board_readout=False):
    if offline_board_readout:
        if (timing_only or worlds != OFFLINE_WORLDS or ll_replicates != OFFLINE_LL_REPLICATES
                or ll_max_draws != OFFLINE_LL_MAX_DRAWS or not ll_stop_on_censor):
            raise ValueError("offline board readout requires 64 worlds, eight 128-draw replicates, stopping on censor")
        if (cohort is None or manifest_sha256 is None or len(manifest_sha256) != 2
                or any(not isinstance(pin, str) or not re.fullmatch(r"[0-9a-f]{64}", pin)
                       for pin in (*manifest_sha256, cohort_sha256))):
            raise ValueError("offline board readout requires a pinned cohort and both manifest pins")
    if cohort_sha256 is not None and cohort is None:
        raise ValueError("a cohort digest requires a cohort")
    if ll_stop_on_censor and (timing_only or ll_max_draws is None):
        raise ValueError("stop on censor requires bounded research scoring")
    if timing_only and (cohort is None or ll_max_draws is None):
        raise ValueError("timing requires a bounded cohort and a log-loss draw limit")
    started = perf_counter() if timing_only else None
    loss_seconds = 0.
    selected = None
    if cohort is not None:
        spec, cohort_pins = _cohort_spec(cohort, belief.package_sha256, cohort_sha256)
        supplied = (None, None) if manifest_sha256 is None else manifest_sha256
        pins = []
        for name, pin, bound in zip(("extract", "history"), supplied, cohort_pins, strict=True):
            if bound is not None and pin is not None and pin != bound:
                raise ValueError(f"cohort belongs to a different {name} manifest")
            pins.append(pin if pin is not None else bound)
        manifest_sha256 = tuple(pins)
        selected = _cohort_members(spec)
    entries = bs.extract_entries([extract], "test", exclude_seed_windows=training["exclude_seed_window"],
                                 manifest_sha256=manifest_sha256)
    if timing_only and cohort_sha256 is not None:
        source = spec.get("source", {})
        filename = source.get("test_file")
        if (not isinstance(filename, str) or Path(filename).name != filename
                or selected[2] != {TIMING_DEAL_ID}):
            raise ValueError("pinned timing requires the reserved deal and its named singleton chunk")
        entries = [entry for entry in entries if Path(entry["path"]) == Path(extract) / filename
                   and entry["sha256"] == source.get("test_file_sha256")]
        if len(entries) != 1 or entries[0]["rows"] != next(iter(selected[0].values())):
            raise ValueError("timing chunk does not match its reserved file, digest and row count")
    exposed = set(training["deals"])
    seen = set()
    stats = {arm: {role: VoidCounts() for role in ("banker", "other_seats", "kitty")}
             for arm in ("plain", "joint")}
    loss = MarginalLoss(ll_replicates, ll_max_draws, stop_on_censor=ll_stop_on_censor) if ll_max_draws is not None else None
    verified = bs._Verified()
    if not timing_only and selected is not None and TIMING_DEAL_ID in selected[2]:
        raise ValueError("research cohort contains the reserved timing deal")
    excluded_timing_rows = 0
    observed = defaultdict(set)
    decisions = 0
    for entry in entries:
        part = bs.load_part(entry, bs.ROW_KEYS + ("decision", "seed"), verified)
        deals = set(map(int, part["deal"]))
        if exposed & deals:
            raise ValueError("test deal in length-head training exposure")
        for row, truth in enumerate(part["Y"]):
            deal = int(part["deal"][row])
            pair = (int(part["seed"][row]), deal)
            if selected is not None:
                expected, seeds, ids = selected
                if pair not in expected:
                    if pair[0] in seeds or deal in ids:
                        raise ValueError("cohort seed and extracted deal disagree")
                    continue
            elif deal == TIMING_DEAL_ID:
                excluded_timing_rows += 1
                continue
            decision_id = int(part["decision"][row])
            decisions_for_deal = observed[pair]
            if decision_id in decisions_for_deal:
                raise ValueError("duplicate held-out decision in evaluation input")
            decisions_for_deal.add(decision_id)
            if selected is not None and len(decisions_for_deal) > expected[pair]:
                raise ValueError("extra rows for evaluation cohort")
            seen.add(deal)
            inp = decision(part, row)
            copies, mask, sizes = inp["n_c"], inp["M"], inp["sizes"]
            if not np.array_equal(truth.sum(1), copies) or not np.array_equal(truth.sum(0), sizes):
                raise ValueError("test labels disagree with public counts")
            decisions += 1
            suit = inp["card_feat"][:, 1:6].argmax(1)
            side = (suit[:, None] == np.arange(4)).astype(np.int64)
            possible = side.T @ mask > 0
            candidates = possible & (side.T @ inp["K"] == 0)
            score_loss = loss is not None and inp["seat"] != inp["banker"] and copies.any()
            if not candidates.any() and not score_loss:
                continue
            streams = np.random.SeedSequence([seed, int(part["deal"][row]), int(part["seed"][row]),
                                              int(part["decision"][row])]).spawn(3)
            q = bs.project_sizes(belief.marginals(inp), copies, sizes, mask)
            if score_loss:
                if timing_only:
                    loss_started = perf_counter()
                loss.add(inp, q, truth, head, streams[2])
                if timing_only:
                    loss_seconds += perf_counter() - loss_started
            if not candidates.any():
                continue
            baseline = bs.sample_worlds(q, copies, mask, sizes, worlds, np.random.default_rng(streams[0]))
            plain = np.einsum("cs,wcr->wsr", side, baseline)
            joint = head.draw_lengths(inp, mask, worlds, np.random.default_rng(streams[1]))
            actual = side.T @ truth
            banker_receiver = (inp["banker"] - inp["seat"]) % 4 - 1
            for s, r in zip(*np.nonzero(candidates)):
                role = "kitty" if r == 3 else "banker" if r == banker_receiver else "other_seats"
                for arm, table in (("plain", plain), ("joint", joint)):
                    stats[arm][role].add(np.mean(table[:, s, r] == 0), actual[s, r] == 0)
    if selected is not None and {pair: len(ids) for pair, ids in observed.items()} != selected[0]:
        raise ValueError("missing rows for evaluation cohort")
    if not decisions:
        raise ValueError("no held-out decisions")
    if timing_only:
        return {"decisions": decisions, "deals": len(seen), "worlds_per_void_arm": worlds,
                "evaluation_seconds": perf_counter() - started, "log_loss_seconds": loss_seconds,
                "scored_decisions": loss.decisions, "worlds_drawn": loss.draws,
                "maximum_worlds": loss.decisions * ll_replicates * ll_max_draws,
                "draw_limit_per_row_per_replicate": ll_max_draws, "replicates": ll_replicates,
                "unresolved_copy_observations": int(loss.unseen.sum())}
    report = {"decisions": decisions, "deals": len(seen), "worlds": worlds, "seed": seed,
              "excluded_timing_rows": excluded_timing_rows, "belief_sha256": belief.package_sha256,
              "nonbanker_marginal_log_loss": loss.report() if loss is not None else None,
              "arms": {arm: {role: count.report() for role, count in roles.items()}
                       for arm, roles in stats.items()}}
    if offline_board_readout:
        report["offline_board_readout"] = _offline_board_readout(report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extract", required=True)
    parser.add_argument("--manifest-sha256", nargs=2, metavar=("EXTRACT", "HISTORY"),
                        help="require these digests for the test manifest.json and hist/manifest.json")
    parser.add_argument("--length-checkpoint", required=True)
    parser.add_argument("--belief-package", required=True)
    parser.add_argument("--belief-sha256", required=True)
    parser.add_argument("--cohort", help="JSON file listing test deals by seed, deal_key and expected rows")
    parser.add_argument("--cohort-sha256", help="require this digest for the evaluation cohort JSON")
    parser.add_argument("--offline-board-readout", action="store_true",
                        help="judge the offline proposal bars on a pinned cohort with the fixed draw budget")
    parser.add_argument("--seed", required=True, type=int)
    parser.add_argument("--ll-max-draws", type=int, help="enable per-copy log-loss scoring with this trial limit")
    parser.add_argument("--ll-replicates", type=int, default=4)
    parser.add_argument("--ll-stop-on-censor", action="store_true",
                        help="skip further log-loss draws after an unresolved copy; finish baseline and void scoring")
    parser.add_argument("--timing-only", action="store_true",
                        help="measure bounded cohort evaluation and emit only timing and work counts")
    args = parser.parse_args(argv)
    if args.timing_only and (not args.cohort or args.ll_max_draws is None):
        parser.error("--timing-only requires --cohort and --ll-max-draws")
    head, training = load_length_checkpoint(args.length_checkpoint)
    belief = load_belief_numpy(args.belief_package, args.belief_sha256)
    pins = tuple(args.manifest_sha256) if args.manifest_sha256 else None
    print(json.dumps(evaluate(args.extract, head, training, belief, args.seed,
                              ll_max_draws=args.ll_max_draws, ll_replicates=args.ll_replicates, cohort=args.cohort,
                              timing_only=args.timing_only, ll_stop_on_censor=args.ll_stop_on_censor,
                              manifest_sha256=pins, cohort_sha256=args.cohort_sha256,
                              offline_board_readout=args.offline_board_readout), allow_nan=False))


if __name__ == "__main__":
    main()
