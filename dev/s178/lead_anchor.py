"""Price the R55 pair-source lead anchor against its policy-ranked alternative.

Both decisions use the R55 package and the existing unbudgeted teacher
override. Two fresh bots draw from the same seed. The probe compares each
draw and the full admission inputs before accepting the decision pair.
"""
from __future__ import annotations

from copy import deepcopy
from math import isfinite
import random
from time import perf_counter
from unittest.mock import patch

from dev.s171 import census
from dev.s178.reply_inventory import _dd_regret
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.game import Game
from shengji.eval import served_config

FIXTURE_SEED = 2
FIXTURE_TRICK = 13


def _action(cards):
    return tuple(sorted(cards))


def _world_snapshot(worlds):
    return tuple((tuple(tuple(hand) for hand in hands), tuple(kitty)) for hands, kitty in worlds)


def _decision(side, root, seed, replace_pair):
    bot = side.make(seed)
    rnd = deepcopy(root)
    sample = bot._worlds
    choose_anchor = bot._lead_anchor_index
    draws = []
    anchors = []

    def draw(*args, **kwargs):
        worlds, attempts = sample(*args, **kwargs)
        draws.append((_world_snapshot(worlds), attempts))
        return worlds, attempts

    def anchor(state, seat, actions, preferences, heuristic, ranked):
        if state is not rnd or seat != rnd.turn or anchors:
            raise ValueError("expected one root lead anchor")
        selected = choose_anchor(state, seat, actions, preferences, heuristic, ranked)
        source = bot._lead_anchor["lead_anchor_source"]
        seen = tuple(_action(a) for a in actions)
        scores = tuple(float(p) for p in preferences)
        if len(scores) != len(seen) or not all(isfinite(p) for p in scores):
            raise ValueError("lead-anchor probe requires finite policy scores for every listed action")
        if not ranked or len(set(ranked)) != len(ranked):
            raise ValueError("lead-anchor probe requires a distinct policy ranking")
        top = ranked[0]
        anchors.append((seen, scores, tuple(ranked), heuristic, selected, source))
        if replace_pair and source == "pair":
            bot._lead_anchor.update(
                lead_anchor_applied=top != heuristic,
                lead_anchor_to=" ".join(seen[top]),
                lead_anchor_source="policy" if top != heuristic else "heuristic",
            )
            return top
        return selected

    with (served_config.process_env(side.env),
          patch.object(bot, "_worlds", draw),
          patch.object(bot, "_lead_anchor_index", anchor)):
        start = perf_counter()
        played = _action(bot.decide_play(rnd, rnd.turn))
        elapsed = perf_counter() - start
    record = bot.last_decision_record or {}
    unified = record.get("unified", {})
    if (record.get("work_complete") is not True or record.get("worlds") != 64
            or record.get("belief_fallback_any") != 0
            or unified.get("value_left") != 0 or unified.get("reply_left") != 0
            or len(anchors) != 1 or not draws or len(draws[0][0]) != 64
            or _action(record["played"]) != played):
        raise ValueError("R55 lead-anchor decision did not complete on the unified consumer")
    record = {**record, "k_used": bot._adaptive["k_used"], "traced_seconds": elapsed}
    seat = rnd.turn
    prior_history = len(rnd.history)
    rnd.play(seat, list(played))
    trick = rnd.trick if len(rnd.history) == prior_history else rnd.last_trick
    committed = _action(trick.plays[-1].cards)
    return played, committed, record, draws, anchors[0]


def measure_root(side, root, seed):
    """Compare both choices through R55 admission, scoring and legal play."""
    if root.phase != "play" or root.trick is None or root.trick.plays:
        raise ValueError("lead-anchor comparison requires an open lead")
    if side.env.get("SHENGJI_PV_SERVING_BUDGET_SECONDS"):
        raise ValueError("lead-anchor comparison requires unbudgeted play")
    served, served_committed, control, draws, admission = _decision(
        side, root, seed, replace_pair=False)
    played, committed, candidate, other_draws, other_admission = _decision(
        side, root, seed, replace_pair=True)
    if draws != other_draws or admission != other_admission:
        raise ValueError("paired worlds or admission inputs differ")
    actions, _scores, ranked, _heuristic, pair, source = admission
    top = ranked[0]
    replaced = source == "pair" and pair != top
    common = ("k_used", "worlds", "legal_count", "legal_complete", "value_evaluations")
    if any(control[key] != candidate[key] for key in common):
        raise ValueError("the two lead anchors did not preserve the root candidate budget")
    old = tuple(_action(a) for a in control["admitted"])
    new = tuple(_action(a) for a in candidate["admitted"])
    if (len(old) != len(new) or old[0] != actions[pair]
            or new[0] != actions[top if replaced else pair]):
        raise ValueError("the admitted leads do not match the anchor comparison")
    old_means, new_means = control["value_means"], candidate["value_means"]
    if not replaced and (old, old_means, served, served_committed) != (
            new, new_means, played, committed):
        raise ValueError("an unaffected lead changed")
    chosen_old = old[control["admitted_indices"].index(control["selected_index"])]
    chosen_new = new[candidate["admitted_indices"].index(candidate["selected_index"])]
    return {
        "release": census.RELEASE,
        "unified_package": control["unified"]["package"],
        "source": source,
        "pair_replaced": replaced,
        "policy_top": actions[top],
        "worlds": control["worlds"],
        "k_used": control["k_used"],
        "value_evaluations_per_arm": control["value_evaluations"],
        "traced_seconds": {"served": control["traced_seconds"],
                           "policy": candidate["traced_seconds"]},
        "shortlist": {
            "served": old, "policy": new, "order_changed": old != new,
            "removed": sorted(set(old) - set(new)), "added": sorted(set(new) - set(old)),
            "served_value_means": old_means, "policy_value_means": new_means,
        },
        "decision": {
            "served_selected": chosen_old, "policy_selected": chosen_new,
            "served": served, "policy": played, "requested_changed": served != played,
            "served_committed": served_committed, "policy_committed": committed,
            "committed_changed": served_committed != committed,
            "dd": _dd_regret(root, served, played),
        },
    }


def fixture():
    """Return the open lead after 13 legal tricks on a fixed synthetic deal."""
    rnd = Game(random.Random(FIXTURE_SEED)).start_round()
    bot = HeuristicBot()
    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        if cards := bot.decide_declare(rnd, seat):
            rnd.declare(seat, cards)
    for seat in range(4):
        if cards := bot.decide_declare(rnd, seat, final=True):
            rnd.declare(seat, cards)
    rnd.finalize_declare()
    rnd.bury(rnd.banker, bot.decide_bury(rnd, rnd.banker))
    while len(rnd.history) < FIXTURE_TRICK:
        rnd.play(rnd.turn, bot.decide_play(rnd, rnd.turn))
    return rnd
