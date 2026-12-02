"""Validate and summarize S178 whole-deal reply comparisons in seed order."""
from __future__ import annotations

import argparse
import json
import math
import random
import re
from collections import Counter
from pathlib import Path

from dev.s171 import census
from dev.s178.reply_inventory import DEAL_SCHEMA, DD_LEGAL_INCOMPLETE, DD_OUT_OF_SCOPE


INVENTORY_DEALS = 200
LEGACY_DEAL_SCHEMA = "s178-reply-inventory-deal-v2"
_ROOT_STATUSES = {"measured", "skipped_exact", "skipped_single_candidate", "invalid"}
_REPLY_COUNTS = (
    "total", "nonforced", "rank_five_available", "unique_heuristic_additions",
    "distinct_replacements", "heuristic_additions_chosen", "replies_changed", "evaluated_per_arm",
)


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _cards(value):
    _require(isinstance(value, list) and value
             and all(isinstance(card, str) and card for card in value), "invalid card action")
    return tuple(sorted(value))


def _replay(deal, seed, seed0):
    from shengji.engine.game import Game
    from shengji.train.leaf_screen import _game_factory_for

    kind, rank, fixed = census.round_plan(seed - seed0)
    _require((deal["round_kind"], deal["trump_rank"]) == (kind, rank), "round plan differs")
    game = Game(random.Random(seed)) if fixed is None else _game_factory_for(rank, fixed)(random.Random(seed))
    rnd = game.start_round()
    moves = iter(deal["moves"])
    end = object()

    def move(prefix):
        row = next(moves, end)
        _require(isinstance(row, list) and row[:-1] == prefix
                 and all(type(got) is type(want) for got, want in zip(row, prefix)),
                 f"move order differs at {prefix}")
        cards = row[-1]
        if cards is None and prefix[0] == "declare":
            return []
        _require(isinstance(cards, str) and cards.split() and cards == " ".join(sorted(cards.split())),
                 f"invalid card action at {prefix}")
        return cards.split()

    def declare(seat, final):
        cards = move(["declare", seat, final])
        if cards:
            rnd.declare(seat, cards)

    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        declare(seat, False)
    for seat in range(4):
        declare(seat, True)
    rnd.finalize_declare()
    _require(deal["banker"] == rnd.banker, "banker differs")
    rnd.bury(rnd.banker, move(["bury", rnd.banker]))
    while rnd.phase == "play":
        seat = rnd.turn
        cards = move(["play", seat])
        yield (len(rnd.history) + 1, seat, len(rnd.trick.plays), tuple(cards),
               [len(hand) for hand in rnd.hands])
        rnd.play(seat, cards)
    outcome = game.finish_round()
    _require(next(moves, end) is end and deal["winner_team"] == outcome.winner_team
             and deal["level_change"] == outcome.level_change, "terminal outcome or move count differs")


def _reply_counts(comparison, admitted):
    replies = comparison["replies"]
    counts = {key: replies[key] for key in _REPLY_COUNTS}
    _require(all(type(n) is int and n >= 0 for n in counts.values()), "invalid reply count")
    total, nonforced, rank_five, additions, swaps, chosen, changed, evaluated = counts.values()
    _require(total == 64 * len(admitted) and additions <= rank_five <= nonforced <= total
             and chosen <= additions and changed <= swaps <= additions
             and 2 * nonforced + 3 * additions <= evaluated <= 4 * nonforced + additions,
             "inconsistent paired reply counts")
    delta = replies["mean_rt4_level_delta_on_additions"]
    _require(_finite(delta) if additions else delta is None, "invalid RT4 reply delta")
    return counts


def _paired_root(comparison, seat, cards, hand_sizes, package, admitted_count):
    root = comparison["root"]
    served, swap = _cards(root["served"]), _cards(root["swap"])
    admitted = [_cards(action) for action in comparison["admitted"]]
    _require(comparison["release"] == census.RELEASE and comparison["unified_package"] == package
             and comparison["seat"] == seat
             and comparison["hand_sizes"] == hand_sizes and comparison["worlds"] == 64
             and type(comparison["root_legal"]) is int and comparison["root_legal"] >= len(admitted)
             and (admitted_count is None or admitted_count == len(admitted))
             and len(set(admitted)) == len(admitted) and served == cards and served in admitted and swap in admitted
             and type(root["changed"]) is bool and root["changed"] == (served != swap),
             "root comparison differs from the served decision")
    for key in ("served_rt4_means", "swap_rt4_means"):
        _require(isinstance(root[key], list) and len(root[key]) == len(admitted)
                 and all(_finite(value) for value in root[key]), "invalid paired root values")
    counts = _reply_counts(comparison, admitted)
    dd = root["dd"]
    in_dd_scope = max(hand_sizes) <= census.DD_MAX_CARDS
    if "unavailable" in dd:
        reason = dd["unavailable"]
        _require(isinstance(reason, str) and reason, "invalid double-dummy availability")
        if admitted_count is None:
            _require(set(dd) == {"unavailable"}, "invalid double-dummy availability")
        else:
            kind = dd.get("unavailable_kind")
            _require(set(dd) == {"unavailable", "unavailable_kind"}
                     and (kind == "hand_size") == (reason == DD_OUT_OF_SCOPE)
                     and (kind == "legal_listing") == (reason == DD_LEGAL_INCOMPLETE)
                     and kind in ("hand_size", "legal_listing", "solver"),
                     "invalid double-dummy availability")
            if kind == "solver":
                name, separator, _ = reason.partition(": ")
                _require(name.isidentifier() and separator, "invalid double-dummy solver error")
        _require((reason != DD_OUT_OF_SCOPE) == in_dd_scope,
                 "double-dummy hand scope differs from the replay")
        dd_delta = None
    else:
        old, new = dd["served_regret"], dd["swap_regret"]
        _require(in_dd_scope and _finite(dd["best"])
                 and _finite(old) and _finite(new) and min(old, new) >= 0
                 and (root["changed"] or old == new), "invalid paired double-dummy regret")
        dd_delta = new - old
    seconds = comparison["seconds"]
    old, new, delta, ranking = (seconds[key] for key in (
        "served_traced", "swap_traced", "extra_traced", "rank_five_inside_swap",
    ))
    _require(all(_finite(value) for value in (old, new, delta, ranking))
             and old >= 0 and 0 <= ranking <= new and math.isclose(delta, new - old, abs_tol=1e-12),
             "invalid paired trace timing")
    return counts, root["changed"], dd_delta, delta


def _selection_count(row, hand_sizes, exact_max_cards):
    selection = row.get("selection")
    _require(isinstance(selection, dict), "missing selection witness")
    exact, single, admitted = (selection.get(k) for k in ("exact_skipped", "single_candidate_fast", "admitted"))
    _require(type(exact) is bool and type(single) is bool and type(admitted) is int and admitted > 0,
             "invalid selection witness")
    _require(not exact or (admitted > 1 and max(hand_sizes) <= exact_max_cards),
             "exact skip disagrees with the replayed hand bound or admitted count")
    _require(not single or admitted == 1, "single-candidate skip requires one admitted action")
    observed = "skipped_exact" if exact else "skipped_single_candidate" if single else "measured"
    _require(row["status"] == observed, "root status disagrees with the selection witness")
    return admitted


def _validate_deal(deal, seed, seed0, exact_max_cards, legacy):
    _require(type(deal["seed"]) is int and deal["seed"] == seed, "unexpected deal schema or seed")
    coverage = Counter()
    measured, invalid = [], []
    for ply, (play, row) in enumerate(zip(_replay(deal, seed, seed0), deal["roots"], strict=True)):
        trick, seat, prior, cards, hand_sizes = play
        status = row["status"]
        _require((row["ply"], row["trick"], row["seat"], row["prior_plays"]) == (ply, trick, seat, prior)
                 and (status in _ROOT_STATUSES if prior == 2 else status == "outside_scope"),
                 f"root coverage differs at ply {ply}")
        _require(("comparison" in row) == (status == "measured"), f"unexpected comparison at ply {ply}")
        coverage[status] += 1
        admitted = None
        if not legacy and prior == 2 and status != "invalid":
            admitted = _selection_count(row, hand_sizes, exact_max_cards)
        if status == "measured":
            measured.append((row["comparison"], seat, cards, hand_sizes, admitted))
        elif status == "invalid":
            _require(isinstance(row["reason"], str) and row["reason"], f"missing invalid reason at ply {ply}")
            invalid.append(dict(ply=ply, reason=row["reason"]))
    _require(deal["coverage"] == coverage, "declared coverage differs from the complete replay")
    return dict(seed=seed, coverage=coverage, invalid=invalid), measured


def _price_deal(deal, measured, package):
    reply_counts = Counter()
    dd_deltas, trace_deltas = [], []
    root_changes = zero_addition_roots = 0
    try:
        for comparison, seat, cards, hand_sizes, admitted in measured:
            counts, changed, dd_delta, seconds = _paired_root(comparison, seat, cards, hand_sizes, package, admitted)
            reply_counts.update(counts)
            root_changes += changed
            zero_addition_roots += counts["unique_heuristic_additions"] == 0
            trace_deltas.append(seconds)
            if dd_delta is not None:
                dd_deltas.append(dd_delta)
    except (KeyError, OverflowError, TypeError, ValueError) as exc:
        raise ValueError(f"seed {deal['seed']}: {exc}") from exc
    return dict(**deal, replies={key: reply_counts[key] for key in _REPLY_COUNTS},
                root_changes=root_changes, zero_addition_roots=zero_addition_roots,
                double_dummy=dict(available=len(dd_deltas), unavailable=len(measured) - len(dd_deltas),
                                  regret_delta_sum=math.fsum(dd_deltas)),
                trace_extra_seconds_diagnostic=math.fsum(trace_deltas))


def summarize(deals, seed0, expected_deals, *, source_head=None):
    from shengji import releases
    from shengji.engine.legal import IllegalPlay

    _require(type(seed0) is int and seed0 >= 0 and type(expected_deals) is int and expected_deals > 0,
             "expected a nonnegative first seed and positive deal count")
    env = releases.load(census.RELEASE)["env"]
    full_package = env["SHENGJI_PV_UNIFIED_SHA256"]
    exact_max_cards = int(env["SHENGJI_PV_EXACT_FOLLOW_MAX_CARDS"])
    source = None
    deal_schema = None
    validated = []
    coverage = Counter()
    for seed, deal in zip(range(seed0, seed0 + expected_deals), deals, strict=True):
        try:
            schema = deal["schema"]
            _require(schema in (DEAL_SCHEMA, LEGACY_DEAL_SCHEMA), "unexpected deal schema or seed")
            _require(deal_schema is None or schema == deal_schema, "mixed capture schemas")
            deal_schema = schema
            legacy = schema == LEGACY_DEAL_SCHEMA
            _require(not legacy or expected_deals < INVENTORY_DEALS, "population read requires selection witnesses")
            stamp = deal["source"]
            _require(isinstance(stamp, dict) and stamp.get("clean") is True
                     and re.fullmatch("[a-f0-9]{40}", stamp.get("git_head", ""))
                     and stamp.get("unified_sha256") == full_package, "unverified deal source or package")
            _require(source_head is None or stamp["git_head"] == source_head, "unexpected capture source")
            _require(source is None or stamp == source, "mixed capture sources")
            source = stamp
            seconds = deal["capture_seconds"]
            _require(_finite(seconds) and seconds > 0, "invalid deal capture time")
            metadata, measured = _validate_deal(deal, seed, seed0, exact_max_cards, legacy)
            metadata["capture_seconds"] = seconds
        except (AssertionError, IllegalPlay, KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"seed {seed}: {exc}") from exc
        coverage.update(metadata["coverage"])
        validated.append((metadata, measured))
    base = dict(schema="s178-reply-inventory-summary-v1", seed0=seed0, deals=expected_deals, coverage=coverage, source=source)
    if coverage["invalid"]:
        return dict(**base, status="INVALID", per_deal=[metadata for metadata, _ in validated])

    package = full_package[:8]
    per_deal = [_price_deal(metadata, measured, package) for metadata, measured in validated]
    replies = Counter()
    for deal in per_deal:
        replies.update(deal["replies"])
    dd = [deal["double_dummy"] for deal in per_deal]
    dd_available = sum(row["available"] for row in dd)
    regret_delta = math.fsum(row["regret_delta_sum"] for row in dd)
    return dict(
        **base, status="FIXTURE" if expected_deals < INVENTORY_DEALS else "COMPLETE", replies=replies,
        root_changes=sum(row["root_changes"] for row in per_deal),
        zero_addition_roots=sum(row["zero_addition_roots"] for row in per_deal),
        double_dummy=dict(available=dd_available, unavailable=sum(row["unavailable"] for row in dd),
                          mean_regret_delta=regret_delta / dd_available if dd_available else None),
        trace_extra_seconds_diagnostic=math.fsum(row["trace_extra_seconds_diagnostic"] for row in per_deal),
        per_deal=per_deal,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed0", type=int, required=True)
    parser.add_argument("--deals", type=int, required=True)
    parser.add_argument("--source-head", help="expected full capture checkout revision")
    parser.add_argument("tapes", type=Path, nargs="+", help="one JSON file per deal in ascending seed order")
    args = parser.parse_args()
    if len(args.tapes) != args.deals:
        parser.error("expected one JSON file per deal")
    try:
        result = summarize((json.loads(path.read_text()) for path in args.tapes), args.seed0, args.deals,
                           source_head=args.source_head)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"REFUSED: {exc}\n")
    print(json.dumps(result, allow_nan=False, indent=2))
    return int(result["status"] == "INVALID")


if __name__ == "__main__":
    raise SystemExit(main())
