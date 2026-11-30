"""Trace the served R55 ballot on a fixed mixed-tractor follow."""
import argparse
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import random
from unittest.mock import patch

from shengji import releases
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.cards import TRUMP, make_deck
from shengji.engine.combos import decompose
from shengji.engine.legal import beats, suit_cards
from shengji.engine.round import Round
from shengji.eval.served_config import build_served_bot
from shengji.harvest.legal import iter_follow_actions


def position():
    """A complete two-deck deal with a legal four-card trick before the throw."""
    prior = [
        "DA DA DK DK".split(), "D3 D3 D4 D4".split(),
        "D5 D5 D6 D6".split(), "D7 D7 D8 D8".split(),
    ]
    lead = "SA SA SK SK SQ SQ S9 S9 S8 S8".split()
    ruff = "HA HA C2 C2 S2 S2 H2 H2 LJ LJ".split()
    hands = [
        lead.copy(), "SJ S10 S7".split(), "SJ S10 S7".split(),
        ruff + "C10 C3 C4 C5 C6 C7 C8 C9 CJ CQ CK".split(),
    ]
    remaining = Counter(make_deck())
    for seat, hand in enumerate(hands):
        remaining.subtract(prior[seat] + hand)
    assert min(remaining.values()) >= 0
    pool = sorted(remaining.elements())
    for seat, hand in enumerate(hands):
        needed = 21 - len(hand)
        hand.extend(pool[:needed])
        del pool[:needed]
        hand.extend(prior[seat])
    assert len(pool) == 8
    rnd = Round("2", 0, random.Random(0))
    rnd.deck = [card for row in zip(*hands, strict=True) for card in row] + pool
    rnd.kitty = pool
    while rnd.phase == "deal":
        rnd.deal_next()
    rnd.declare(3, ["H2", "H2"])
    rnd.finalize_declare()
    rnd.bury(0, pool)
    for seat in range(4):
        rnd.play(seat, prior[seat])
    assert rnd.turn == 0 and rnd.last_trick.winner == 0
    rnd.play(0, lead)
    assert rnd.trick.plays[0].cards == lead
    for seat in (1, 2):
        legal = iter_follow_actions(rnd.hands[seat], lead, rnd.ordering)
        rnd.play(seat, list(next(legal)))
    assert rnd.turn == 3 and len(rnd.hands[3]) == 21
    assert decompose(lead, rnd.ordering).shape() == ((3, 2), 0)
    incumbent, suit, top = HeuristicBot()._current_winner(rnd)
    assert incumbent == 0 and suit == "S"
    assert all(rnd.ordering.eff_suit(c) != suit for c in rnd.hands[3])
    assert Counter(c for c in rnd.hands[3] if rnd.ordering.eff_suit(c) == TRUMP) == Counter(ruff)
    assert beats(ruff, lead, suit, top, rnd.ordering)[0]
    after = deepcopy(rnd)
    after.play(3, ruff)
    assert after.last_trick.winner == 3
    return rnd, sorted(ruff)


def ruff_anchor(bot, rnd, seat, baseline):
    """Try an exact shape match when the ordinary anchor loses a void follow."""
    if not rnd.trick.plays:
        return baseline
    ordering = rnd.ordering
    hand = rnd.hands[seat]
    lead = rnd.trick.plays[0].cards
    winner, suit, top = bot._current_winner(rnd)
    if (winner % 2 == seat % 2 or suit == TRUMP or suit_cards(hand, suit, ordering)
            or beats(baseline, lead, suit, top, ordering)[0]):
        return baseline
    shape = decompose(lead, ordering)
    trumps = suit_cards(hand, TRUMP, ordering)
    if len(shape.components) <= 1 or len(trumps) < len(lead):
        return baseline
    return bot._overruff(trumps, shape, -1, ordering) or baseline


def trace(env, rnd, ruff, *, alternate):
    name, bot = build_served_bot(env, seed=165, expected_name=env["SHENGJI_BOT"])
    assert bot.cap == 4000 and bot.candidates == 8 and bot.serving_budget_seconds == 3
    seat = rnd.turn
    heuristic = HeuristicBot.decide_play
    traced = {}
    production_legal = bot._legal
    production_admission = bot._admission

    def anchor(self, round_, actor):
        baseline = heuristic(self, round_, actor)
        if alternate and self is bot and round_ is rnd and actor == seat:
            return ruff_anchor(self, round_, actor, baseline)
        return baseline

    def legal(round_, actor, include):
        rows = production_legal(round_, actor, include)
        traced.update(legal_count=rows.count, legal_complete=rows.complete,
                      enumerated=len(rows.actions), scored_ruff=ruff in rows.actions)
        return rows

    def admission(round_, actor, actions, scores, anchor_index, worlds, check_budget=None):
        selected = production_admission(round_, actor, actions, scores, anchor_index, worlds, check_budget)
        traced.update(anchor=actions[anchor_index], admitted=[actions[i] for i in selected],
                      scored=len(scores), worlds=len(worlds), bot=name)
        return selected

    with patch.object(HeuristicBot, "decide_play", anchor), patch.object(bot, "_legal", legal), \
            patch.object(bot, "_admission", admission):
        choice = bot.decide_play(rnd, seat)
    if traced.get("scored") != traced.get("enumerated") or traced.get("worlds") != 64:
        raise ValueError("R55 did not score the capped legal set and deliver 64 worlds")
    committed = deepcopy(rnd)
    committed.play(seat, choice)
    record = bot.last_decision_record
    traced.update(played=choice, winner=committed.last_trick.winner,
                  work_complete=record.get("work_complete", False), fallback=record.get("fallback"))
    return traced


def investigate(package_dirs):
    manifest = releases.load(55)
    paths = {}
    for directory in package_dirs:
        paths.update(releases.package_paths(manifest, directory))
    if set(paths) != set(manifest["packages"]):
        raise ValueError(f"missing R55 packages: {sorted(set(manifest['packages']) - paths.keys())}")
    env = releases.local_env(manifest, paths)
    rnd, ruff = position()
    served = trace(env, rnd, ruff, alternate=False)
    alternate = trace(env, rnd, ruff, alternate=True)
    return dict(ruff=ruff, served=served, alternate=alternate)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package-dir", type=Path, action="append", required=True)
    print(json.dumps(investigate(parser.parse_args().package_dir), indent=2))
