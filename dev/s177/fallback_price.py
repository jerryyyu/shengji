"""Price a verified fallback pair through R55's RT4 own-trick value path.

Supply a JSON array of [hands, kitty] worlds to the CLI. Every world prices
both submitted moves in expected signed levels for the acting team. A
positive difference favors the policy move. The caller owns draw provenance
and the analysis protocol. The RT4 pass finishes the current trick with the
greedy reply rule, outside serving deadlines and exact reranking. It refuses
leaves outside RT4 coverage, including round-terminal leaves.
"""

from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import json
from math import isfinite
from pathlib import Path

from dev.s171 import census
from dev.s177.fallback_replay import CARD_CODES, replay_fallback
from shengji import releases
from shengji.ai.history_legality import first_throw_violation, first_violation, follow_events, throw_events
from shengji.ai.mcbot import DeterminizationContractError
from shengji.ai.memory import Memory, iter_known
from shengji.ai.refusal import refusal_consistent
from shengji.eval.served_config import process_env
from shengji.harvest.legal import is_legal
from shengji.train.unified_slots import LeafFrame


def _card_list(cards):
    return isinstance(cards, (tuple, list)) and all(
        isinstance(card, str) and card in CARD_CODES for card in cards)


def _checked_worlds(sampler, rnd, worlds, refusals):
    if not isinstance(worlds, (tuple, list)) or not worlds:
        raise ValueError("supply a nonempty common world draw")
    seat = rnd.turn
    own = Counter(rnd.hands[seat])
    known_kitty = Counter(rnd.buried) if rnd.banker == seat else None
    follows, throws = follow_events(rnd, seat), throw_events(rnd)
    declared = tuple(iter_known(Memory(rnd, seat)))
    accepted = []
    for index, world in enumerate(worlds):
        if not isinstance(world, (tuple, list)) or len(world) != 2:
            raise ValueError(f"world {index} must be a pair of four hands and a kitty")
        hands, buried = world
        if (not isinstance(hands, (tuple, list)) or len(hands) != 4
                or not all(_card_list(hand) for hand in hands) or not _card_list(buried)
                or len(buried) != len(rnd.buried)):
            raise ValueError(f"world {index} has an invalid hand or kitty")
        if Counter(hands[seat]) != own:
            raise ValueError(f"world {index} changes the actor hand")
        kitty = Counter(buried)
        if known_kitty is not None and kitty != known_kitty:
            raise ValueError(f"world {index} changes the known kitty")
        try:
            complete = sampler._complete_determinized_hands(
                rnd, seat, {s: hands[s] for s in range(4) if s != seat}, buried=buried)
        except DeterminizationContractError as exc:
            raise ValueError(f"world {index} violates the determinization contract") from exc
        for card, (holder, count) in declared:
            available = complete[holder].count(card)
            # Only the banker could move a publicly shown copy into the kitty.
            if holder == rnd.banker:
                available += kitty[card]
            if available < count:
                raise ValueError(f"world {index} violates the public declaration")
        if (first_violation(follows, complete, rnd.ordering) is not None
                or first_throw_violation(throws, complete, rnd.ordering) is not None
                or any(not refusal_consistent(rnd, complete, refusal) for refusal in refusals)):
            raise ValueError(f"world {index} violates the committed play history")
        accepted.append((complete, sorted(buried)))
    return accepted


def price_pair(side, position, worlds):
    """Return actor-team value means on one supplied draw for a checked fallback."""
    if position.policy_top is None:
        raise ValueError("the fallback has no completed policy move to price")
    rnd = deepcopy(position.round)
    if rnd.phase != "play" or rnd.trick is None:
        raise ValueError("pricing requires a pre-play position")
    seat = rnd.turn
    pair = (position.heuristic_anchor, position.policy_top)
    if any(not _card_list(action) or not action or not is_legal(rnd, seat, action) for action in pair):
        raise ValueError("pricing requires legal fallback actions")
    pair = tuple(tuple(sorted(action)) for action in pair)
    actions = list(dict.fromkeys(pair))
    bot = side.make(0)
    manifest = releases.load(census.RELEASE)
    stage = "follow" if rnd.trick.plays else "lead"
    sha = manifest["packages"][manifest["stages"][stage]["value"]]["sha256"]
    if (bot.unified_sha256 != sha or not bot.leaf_greedy_finish or bot.config.tree is not None
            or bot.serving_budget_seconds is not None or bot.leaf_greedy_deadline_ms
            or bot.two_trick_lead or bot.value_prune_lead or bot.leaf_greedy_top):
        raise ValueError("expected the unbudgeted R55 RT4 current-trick value path")

    bot._refusals = deepcopy(position.refusals)
    draw = _checked_worlds(bot.sampler, rnd, worlds, bot._refusals.observe(rnd))
    frame = LeafFrame(bot, rnd, seat)
    bot.unified_frame = frame
    try:
        with process_env(side.env):
            means, batches = bot._value_means(rnd, seat, [list(a) for a in actions], draw)
    finally:
        bot.unified_frame = None

    cache = bot._leaf_greedy["cache"]
    stats = bot._leaf_greedy_record()
    root_rows = len(draw) * len(actions)
    reply_rows = stats["leaf_greedy_reply_evaluations"]
    reply_plays = stats["leaf_greedy_reply_plays"]
    if (set(cache) != {(action, w) for action in actions for w in range(len(draw))}
            or any(leaf.phase != "play" or len(leaf.history) != frame.tricks + 1
                   or leaf.trick is None or leaf.trick.plays for leaf in cache.values())
            or bot._leaf_greedy["deadline_cut"] or bot._leaf_greedy["uncached"]
            or reply_plays != root_rows * (3 - frame.pos)
            or len(means) != len(actions) or not all(isfinite(v) for v in means) or not batches
            or bot.unified_value_served or bot.unified_reply_served
            or bot.unified_value_rows != root_rows + reply_rows
            or bot.unified_reply_rows != stats["leaf_greedy_policy_rows"]
            or bot.unified_trunk_forwards != 1):
        raise ValueError("the pair did not complete a fully covered RT4 value pass")
    prices = dict(zip(actions, map(float, means), strict=True))
    heuristic, policy = (prices[action] for action in pair)
    return {
        "release": census.RELEASE,
        "value_package": sha[:8],
        "worlds": len(draw),
        "distinct_actions": len(actions),
        "heuristic_anchor": pair[0],
        "policy_top": pair[1],
        "heuristic_value": heuristic,
        "policy_value": policy,
        "policy_minus_heuristic": policy - heuristic,
        "root_value_rows": root_rows,
        "reply_value_rows": reply_rows,
        "reply_policy_rows": bot.unified_reply_rows,
        "reply_plays": reply_plays,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--round", type=int, required=True, dest="round_no")
    parser.add_argument("--ply", type=int, required=True)
    parser.add_argument("--policy", required=True, help="exact opt-in policy name in the logged fallback")
    parser.add_argument("--worlds", type=Path, required=True, help="JSON array of explicitly supplied worlds")
    parser.add_argument("--inputs", type=Path, required=True, action="append",
                        help="local directory holding R55 model packages, repeatable")
    args = parser.parse_args(argv)
    position = replay_fallback(args.log, args.round_no, args.ply, expected_policy=args.policy)
    worlds = json.loads(args.worlds.read_text())
    side = census.Side(census.served_env(args.inputs, overrides=("teacher-unbudgeted",)))
    report = price_pair(side, position, worlds)
    print(json.dumps({"round": args.round_no, "ply": args.ply, "seat": position.round.turn,
                      **report}, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
