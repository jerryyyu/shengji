"""Price the fixed UFMR follow ballots through the R55 play consumer."""
from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import random
from unittest.mock import patch

from shengji import releases
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.combos import decompose
from shengji.engine.fast import HAVE_FAST
from shengji.engine.legal import beats, validate_follow
from shengji.engine.round import actual_play_after
from shengji.eval.served_config import build_served_bot
from shengji.rl.replay_log import rebuild_round
from shengji.train.pv_search_policy import RECORD_SCHEMA


ROOM, ROUND, ROUND_START, TRICK, SEAT = "UFMR", 16, 1795850437.691, 2, 2
WORLDS, WIDTH = 64, 8
PLAYED = ("C7", "S4", "S7")
LEAD = ("D3", "D3", "DA")
OMITTED = {"ruff": ("H3", "H9", "H9"), "rank_ruff": ("H8", "H9", "H9")}
FRESH_PROPOSAL_SEED = random.Random("UFMR R16/T2 fixed follow reference").getrandbits(63)
PRICE_TOLERANCE = 1e-6
DRAW_COUNTS = (
    "sample_attempts", "belief_proposed", "history_rejections", "refusal_rejections",
    "history_follow_events", "history_throw_events", "history_throw_rejections",
    "history_draw_constraints", "history_draw_forbidden",
)
NO_FALLBACK = (
    "belief_fallback", "refusal_fallback_worlds", "history_fallback_worlds",
    "history_unchecked_worlds", "history_fill_worlds", "belief_fallback_all_draws",
    "history_fill_worlds_all_draws", "history_unchecked_worlds_all_draws",
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def card_key(cards):
    return tuple(sorted(cards))


def read_root(path):
    """Replay the logged prefix including failed throws and verify committed cards."""
    events = []
    selected = False
    with path.open() as stream:
        for line in stream:
            event = json.loads(line)
            if event["e"] == "round_start":
                if selected:
                    break
                selected = (event.get("room"), event.get("round"), event.get("t")) == (
                    ROOM, ROUND, ROUND_START)
            if selected and event.get("round") == ROUND:
                events.append(event)
    require(bool(events), "missing the pinned UFMR round start")
    rnd = rebuild_round(events)
    require(rnd is not None and rnd.banker == 1 and (rnd.trump_suit, rnd.trump_rank) == ("H", "8"),
            "unexpected UFMR banker or trump")
    for event in events:
        if event["e"] != "play":
            continue
        seat = event["seat"]
        require(seat == rnd.turn, "logged play is out of turn")
        if len(rnd.history) + 1 == TRICK and len(rnd.trick.plays) == 1:
            require(seat == SEAT and event.get("bot") is True and card_key(event["cards"]) == PLAYED
                    and card_key(rnd.trick.plays[0].cards) == LEAD,
                    "logged UFMR root cards, lead or actor differ")
            return rnd, event["decision"]
        previous = rnd.last_trick
        rnd.play(seat, event.get("attempted_cards") or event["cards"])
        require(card_key(actual_play_after(rnd, seat, previous)) == card_key(event["cards"]),
                "engine replay differs from the committed play")
    raise ValueError("missing the pinned UFMR decision")


@dataclass(frozen=True)
class Ballot:
    indices: tuple
    cards: tuple


def _prices(record):
    values = record["value_means"]
    require(len(values) == WIDTH and all(type(v) in (float, int) and math.isfinite(v) for v in values),
            "expected a finite price for every ballot slot")
    return values


def _check_record(record, expected_name, model_ids):
    require(isinstance(record, dict) and record.get("schema") == RECORD_SCHEMA
            and record.get("policy") == expected_name and record.get("model_ids") == model_ids,
            "wrong pricing policy, model identity or record schema")
    require(record.get("work_complete") is True and record.get("worlds") == WORLDS
            and record.get("value_evaluations") == WORLDS * WIDTH
            and record.get("world_draws_by_stage") == {"base": 1, "lead_confirm": 0, "adaptive_worlds": 0}
            and all(record.get(key) == 0 for key in NO_FALLBACK),
            "expected one complete 64-world pricing pass with no draw fallbacks")
    require(record.get("leaf_greedy_finish_applied") is True
            and record.get("leaf_greedy_deadline_fired") is False
            and record.get("leaf_greedy_uncached_leaves") == 0
            and record.get("exact_lead_status") == "ineligible"
            and not record.get("exact_follow_attempted"),
            "expected a complete R55 greedy continuation without an exact override")
    return _prices(record)


def prepare(rnd, logged, bot, expected_name):
    require(bot.policy_name == expected_name and bot.worlds == WORLDS and bot.candidates == WIDTH,
            "expected the R55 registry bot at k=8 and W=64")
    _check_record(logged, expected_name, bot.model_ids("play"))
    anchor = HeuristicBot.decide_play(bot, rnd, SEAT)
    legal = bot._legal(rnd, SEAT, [anchor])
    require(legal.complete and logged.get("legal_complete") is True
            and legal.count == logged.get("actions") == logged.get("legal_count") == len(legal.actions),
            "legal enumeration differs from the logged UFMR root")
    actions = [card_key(action) for action in legal.actions]
    require(len(set(actions)) == len(actions), "legal enumeration repeated an action")
    original = tuple(logged["admitted_indices"])
    require(len(original) == WIDTH and len(set(original)) == WIDTH
            and all(type(i) is int and 0 <= i < len(actions) for i in original),
            "logged ballot contains duplicate or invalid legal indices")
    cards = tuple(card_key(action) for action in logged["admitted"])
    require(tuple(actions[i] for i in original) == cards and cards[0] == card_key(anchor)
            and PLAYED in cards[:-1] and logged["selected_index"] == original[cards.index(PLAYED)]
            and card_key(logged["played"]) == PLAYED,
            "logged admission, anchor or served play no longer matches")
    lead = list(LEAD)
    lead_suit = rnd.ordering.eff_suit(lead[0])
    top = decompose(lead, rnd.ordering).top_level()
    ballots = {"served": Ballot(original, cards)}
    for label, play in OMITTED.items():
        validate_follow(list(play), rnd.hands[SEAT], lead, rnd.ordering)
        require(play not in cards and beats(list(play), lead, lead_suit, top, rnd.ordering)[0],
                f"{label} is not an omitted legal winning ruff")
        index = actions.index(play)
        if label == "ruff":
            skips = logged["diversity_skipped"]
            winning_skip = next((i for i in skips if beats(list(actions[i]), lead,
                                                           lead_suit, top, rnd.ordering)[0]), None)
            require(index == winning_skip, "ruff is not the first recorded winning diversity skip")
        ballots[label] = Ballot(original[:-1] + (index,), cards[:-1] + (play,))
    return ballots


def _price_seed(rnd, bot, expected_name, model_ids, ballots, proposal_seed, logged=None):
    """Sample once through R55 and deliver the same ordered worlds to every ballot."""
    base_draw = bot._worlds
    base_admit = bot._admission
    base_values = bot._value_means
    draw = None
    prices = {}
    for label, ballot in ballots.items():
        draws = admissions = evaluations = seed_requests = 0

        def pin_seed(bits):
            nonlocal seed_requests
            require(bits == 63 and seed_requests == 0, "unexpected R55 sampler seed request")
            seed_requests += 1
            return proposal_seed

        def paired_worlds(root, seat, check_budget=None):
            nonlocal draw, draws
            require(draws == 0 and seat == SEAT, "unexpected secondary world draw")
            draws += 1
            if draw is None:
                rng = random.Random(proposal_seed)
                with patch.object(rng, "getrandbits", pin_seed), patch.object(bot.sampler, "rng", rng):
                    worlds, attempts = base_draw(root, seat, check_budget)
                require(seed_requests == 1 and len(worlds) == WORLDS,
                        "served sampler did not deliver the pinned 64 worlds")
                draw = deepcopy(worlds), attempts, deepcopy(bot._last_sampling)
            worlds, attempts, stats = draw
            bot._last_sampling = deepcopy(stats)
            return deepcopy(worlds), attempts

        def fixed_admission(root, seat, actions, preferences, anchor, worlds, check_budget=None):
            nonlocal admissions
            require(admissions == 0 and seat == SEAT and draw is not None and worlds == draw[0],
                    "admission did not receive the single shared world batch")
            admissions += 1
            natural = base_admit(root, seat, actions, preferences, anchor, worlds, check_budget)
            if logged is not None and label == "served":
                require(tuple(natural) == ballot.indices, "logged admission no longer reproduces at the original seed")
            require(ballot.indices[0] == anchor
                    and tuple(card_key(actions[i]) for i in ballot.indices) == ballot.cards,
                    "real scorer no longer sees the pinned ballot against its legal producer")
            return list(ballot.indices)

        def paired_values(root, seat, actions, worlds, check_budget=None):
            nonlocal evaluations
            require(evaluations == 0 and seat == SEAT and draw is not None and worlds == draw[0]
                    and tuple(card_key(cards) for cards in actions) == ballot.cards,
                    "scorer did not receive the fixed ballot and shared worlds")
            evaluations += 1
            return base_values(root, seat, actions, worlds, check_budget)

        with (patch.object(bot, "_worlds", paired_worlds),
              patch.object(bot, "_admission", fixed_admission),
              patch.object(bot, "_value_means", paired_values)):
            played = bot.decide_play(deepcopy(rnd), SEAT)
        require(draws == admissions == evaluations == 1, "pricing skipped the fixed ballot")
        record = bot.last_decision_record
        values = _check_record(record, expected_name, model_ids)
        require(tuple(record["admitted_indices"]) == ballot.indices
                and tuple(card_key(cards) for cards in record["admitted"]) == ballot.cards
                and record.get("belief_seed") == proposal_seed
                and record["selected_index"] in ballot.indices
                and card_key(played) == ballot.cards[ballot.indices.index(record["selected_index"])],
                "published pricing row differs from its world seed, ballot or selected play")
        if label == "served":
            if logged is not None:
                require(record.get("belief_snapshot") == logged["belief_snapshot"]
                        and all(key in record and record[key] == logged[key] for key in DRAW_COUNTS)
                        and card_key(played) == PLAYED
                        and all(abs(a - b) <= PRICE_TOLERANCE
                                for a, b in zip(values, logged["value_means"], strict=True)),
                        "the logged-seed control does not reproduce the original draw and prices")
        else:
            control = prices["served"]["values"]
            require(all(abs(a - b) <= PRICE_TOLERANCE
                        for a, b in zip(values[:-1], control[:-1], strict=True)),
                    "shared actions have different prices on the two fixed ballots")
        prices[label] = {"values": values, "selected": card_key(played)}

    served_slot = ballots["served"].cards.index(PLAYED)
    for label in OMITTED.keys() & prices.keys():
        values = prices[label]["values"]
        prices[label]["delta_vs_played"] = values[-1] - values[served_slot]
    return {"proposal_seed": proposal_seed, "worlds": WORLDS, "ballots": prices}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", required=True, type=Path)
    parser.add_argument("--package-dir", required=True, type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--prepare-only", action="store_true")
    action.add_argument("--verify-control", action="store_true", help="replay only the recorded decision at its original seed")
    action.add_argument("--price", action="store_true")
    args = parser.parse_args(argv)

    rnd, logged = read_root(args.log)
    manifest = releases.load(55)
    env = releases.local_env(manifest, releases.package_paths(manifest, args.package_dir))
    name, bot = build_served_bot(env, expected_name=manifest["bot_name"])
    require(bot.belief_log, "R55 pricing needs belief seed and snapshot logging")
    ballots = prepare(rnd, logged, bot, name)
    logged_seed = logged["belief_seed"]
    require(type(logged_seed) is int and 0 <= logged_seed < 2 ** 63
            and logged_seed != FRESH_PROPOSAL_SEED and bool(logged["belief_snapshot"]),
            "expected distinct proposal seeds and a logged belief snapshot")
    report = {"room": ROOM, "round": ROUND, "round_start": ROUND_START, "trick": TRICK, "seat": SEAT,
                   "policy": name, "ballots": {label: ballot.cards for label, ballot in ballots.items()},
                   "proposal_seeds": [logged_seed, FRESH_PROPOSAL_SEED]}
    if args.price or args.verify_control:
        require(os.environ.get("SHENGJI_FAST") == "1" and HAVE_FAST,
                "R55 pricing requires SHENGJI_FAST=1 and the compiled engine")
        model_ids = logged["model_ids"]
    if args.verify_control:
        _price_seed(rnd, bot, name, model_ids, {"served": ballots["served"]}, logged_seed, logged=logged)
        report["logged_control_reproduced"] = True
    if args.price:
        report["paired_prices"] = [
            _price_seed(rnd, bot, name, model_ids, ballots, logged_seed, logged=logged),
            _price_seed(rnd, bot, name, model_ids, ballots, FRESH_PROPOSAL_SEED),
        ]
    print(json.dumps(report, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
