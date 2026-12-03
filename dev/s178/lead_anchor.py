"""Price the R55 pair-source lead anchor against its policy-ranked alternative.

Both decisions use the R55 package and the existing unbudgeted teacher
override. Two fresh bots draw from the same seed. The probe compares each
draw and the full admission inputs before accepting the decision pair.

Use ``python -m dev.s178.lead_anchor --log ROOM.jsonl --round N --ply P
--inputs PACKAGE_DIR`` with the compiled engine and repeat ``--inputs`` as
needed. Historical replay requires the complete R55 listing, one logged
belief seed, and exact agreement on draws, shortlist and played cards. The
unbudgeted path leaves traced elapsed time outside the serving latency claim.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
from math import isfinite
from pathlib import Path
import random
from time import perf_counter
from unittest.mock import patch

from dev.s171 import census
from dev.s178.reply_inventory import _dd_regret
from shengji import releases
from shengji.ai.heuristic import HeuristicBot
from shengji.ai.refusal import RefusalLedger
from shengji.engine.game import Game
from shengji.engine.round import actual_play_after
from shengji.eval import served_config
from shengji.rl.replay_log import group_rounds, rebuild_round

FIXTURE_SEED = 2
FIXTURE_TRICK = 13
# The historical receipt can originate from another BLAS build.
POLICY_ATOL = 1e-5
VALUE_ATOL = 1e-6
_DRAW_FIELDS = (
    "worlds", "sample_attempts", "belief_seed", "belief_snapshot", "belief_proposed",
    "belief_fallback", "belief_fallback_any", "belief_fallback_by_stage",
    "belief_fallback_all_draws", "world_draws_by_stage", "history_follow_events",
    "history_rejections", "history_fallback_worlds", "history_unchecked_worlds",
    "history_fill_worlds", "history_rejections_by_age", "history_draw_constraints",
    "history_draw_forbidden", "history_throw_events", "history_throw_rejections",
    "history_fill_worlds_by_stage", "history_fill_worlds_all_draws",
    "history_unchecked_worlds_by_stage", "history_unchecked_worlds_all_draws",
    "refusal_observations", "refusal_rejections", "refusal_fallback_worlds",
    "refusal_pinned_codes",
)
_DECISION_FIELDS = (
    "actions", "legal_count", "legal_complete", "lead_anchor_source",
    "lead_anchor_from", "lead_anchor_to", "admitted_indices", "admitted",
    "selected_index", "played", "value_evaluations", "exact_lead_status",
)


def _action(cards):
    return tuple(sorted(cards))


def _world_snapshot(worlds):
    return tuple((tuple(tuple(hand) for hand in hands), tuple(kitty)) for hands, kitty in worlds)


def _decision(side, root, seed, replace_pair, historical=None):
    bot = side.make(seed)
    rnd = deepcopy(root)
    sample = bot._worlds
    choose_anchor = bot._lead_anchor_index
    draws = []
    anchors = []
    used_seed = False

    if historical is not None:
        bot._refusals = deepcopy(historical[1])

    def logged_seed(bits):
        nonlocal used_seed
        if used_seed or bits != 63:
            raise ValueError("only one historical 63-bit belief seed is available")
        used_seed = True
        return historical[0]["belief_seed"]

    def draw(*args, **kwargs):
        if historical is None:
            worlds, attempts = sample(*args, **kwargs)
        else:
            if draws:
                raise ValueError("only one historical world draw is available")
            with patch.object(bot.sampler.rng, "getrandbits", logged_seed):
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
    if historical is not None and (not used_seed or len(draws) != 1):
        raise ValueError("the historical belief seed must be consumed exactly once")
    seat, previous = rnd.turn, rnd.last_trick
    rnd.play(seat, list(played))
    committed = _action(actual_play_after(rnd, seat, previous))
    return played, committed, record, draws, anchors[0]


def measure_root(side, root, seed, *, historical=None):
    """Compare both choices through R55 admission, scoring and legal play."""
    if root.phase != "play" or root.trick is None or root.trick.plays:
        raise ValueError("lead-anchor comparison requires an open lead")
    if side.env.get("SHENGJI_PV_SERVING_BUDGET_SECONDS"):
        raise ValueError("lead-anchor comparison requires unbudgeted play")
    served, served_committed, control, draws, admission = _decision(
        side, root, seed, replace_pair=False, historical=historical)
    historical_replay = None
    if historical is not None:
        recorded, _ledger, logged_commit = historical
        historical_replay = _validate_replay(recorded, control, logged_commit, served_committed)
    played, committed, candidate, other_draws, other_admission = _decision(
        side, root, seed, replace_pair=True, historical=historical)
    if historical is not None:
        _match_draw(recorded, candidate)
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
        **({"historical_replay": historical_replay} if historical_replay is not None else {}),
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


def _require_match(recorded, actual, fields):
    for field in fields:
        if field not in recorded or field not in actual or recorded[field] != actual[field]:
            raise ValueError(f"historical control mismatch for {field}")


def _match_draw(recorded, actual):
    # Round-trip replay through JSON normalizes integer age-bucket keys.
    counters = {key: actual[key] for key in (*_DRAW_FIELDS, "belief_refusals") if key in actual}
    normalized = json.loads(json.dumps(counters, allow_nan=False))
    _require_match(recorded, normalized, _DRAW_FIELDS)
    if recorded.get("belief_refusals", []) != normalized.get("belief_refusals", []):
        raise ValueError("historical refusal history mismatch")


def _score_gap(recorded, actual, field, atol):
    left, right = recorded[field], actual[field]
    if len(left) != len(right) or not left:
        raise ValueError(f"historical control shape mismatch for {field}")
    gaps = [abs(a - b) for a, b in zip(left, right, strict=True)
            if type(a) in (float, int) and type(b) in (float, int)]
    if len(gaps) != len(left) or not all(isfinite(g) and g <= atol for g in gaps):
        raise ValueError(f"historical control score mismatch for {field}")
    return max(gaps)


def _validate_replay(recorded, actual, recorded_commit, committed):
    _match_draw(recorded, actual)
    _require_match(recorded, actual, _DECISION_FIELDS)
    if recorded_commit != committed:
        raise ValueError("historical committed move mismatch")
    return {
        "draw_counters_match": True,
        "ordered_ballot_matches": True,
        "logged_refusals": len(recorded.get("belief_refusals", [])),
        "listing_policy_max_abs_delta": _score_gap(recorded, actual, "policy_log_odds_listing", POLICY_ATOL),
        "admitted_policy_max_abs_delta": _score_gap(recorded, actual, "policy_log_odds_admitted", POLICY_ATOL),
        "values_max_abs_delta": _score_gap(recorded, actual, "value_means", VALUE_ATOL),
    }


def _prefix_attempt(plays, index, stop):
    event = plays[index]
    if event.get("attempted_cards") or index % 4 or event.get("bot") is not False:
        return event.get("attempted_cards") or event["cards"]
    # Older human play events kept only the forced cards. A bot following that
    # same trick can independently witness the original public throw.
    attempts = set()
    for reply in plays[index + 1:min(index + 4, stop)]:
        if reply.get("bot") is not True:
            continue
        for seat, attempted, forced, trick in (reply.get("decision") or {}).get("belief_refusals", []):
            if trick == index // 4:
                if seat != event["seat"] or _action(forced) != _action(event["cards"]):
                    raise ValueError("same-trick refusal disagrees with the committed lead")
                attempts.add(tuple(attempted))
    if len(attempts) > 1:
        raise ValueError("same-trick refusal witnesses disagree")
    return next(iter(attempts), event["cards"])


def _logged_root(log, round_no, ply, *, singleton=False):
    root, historical = _logged_control(log, round_no, ply)
    record = historical[0]
    if singleton:
        if record.get("singleton_challenger_applied") is not True:
            raise ValueError("expected a logged singleton replacement")
    elif record.get("lead_anchor_source") != "pair":
        raise ValueError("expected a completed logged R55 pair-source decision")
    return root, historical


def _logged_control(log, round_no, ply):
    return _logged_control_events(group_rounds(log).get(round_no, []), ply)


def _logged_control_events(events, ply):
    if any(sum(e["e"] == kind for e in events) != 1 for kind in ("round_start", "trump", "bury")):
        raise ValueError("expected an unambiguous logged round and setup")
    root = rebuild_round(events)
    ledger = RefusalLedger()
    plays = [event for event in events if event["e"] == "play"]
    if not 0 <= ply < len(plays):
        raise ValueError("no such logged play")
    for index, event in enumerate(plays[:ply]):
        seat, previous = event["seat"], root.last_trick
        root.play(seat, list(_prefix_attempt(plays, index, ply)))
        if _action(actual_play_after(root, seat, previous)) != _action(event["cards"]):
            raise ValueError("logged prefix does not reproduce committed cards")
        ledger.observe(root)
    event = plays[ply]
    record = event.get("decision") or {}
    if (event.get("bot") is not True or event["seat"] != root.turn
            or record.get("policy") != releases.load(census.RELEASE)["bot_name"]
            or record.get("work_complete") is not True):
        raise ValueError("expected a completed logged R55 decision")
    if (record.get("legal_complete") is not True
            or record.get("actions") != len(record.get("policy_log_odds_listing") or ())):
        raise ValueError("expected a complete logged legal action inventory and policy scores")
    refused = [[r.seat, list(r.attempted), list(r.forced), r.trick_index]
               for r in ledger.observe(root)]
    if refused != record.get("belief_refusals", []):
        raise ValueError("logged refusal history does not match the committed prefix")
    seed = record.get("belief_seed")
    by_stage = record.get("world_draws_by_stage")
    if (type(seed) is not int or not 0 <= seed < 2 ** 63
            or not isinstance(by_stage, dict) or by_stage.get("base") != 1
            or any(type(n) is not int or n != (stage == "base") for stage, n in by_stage.items())
            or record.get("history_fill_worlds_all_draws") != 0
            or record.get("belief_fallback_any") != 0
            or not record.get("belief_snapshot")):
        raise ValueError("expected one seeded R55 draw with no fill or fallback")
    return root, (record, ledger, _action(event["cards"]))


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



def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", required=True, type=Path)
    parser.add_argument("--round", required=True, type=int, dest="round_no")
    parser.add_argument("--ply", required=True, type=int)
    parser.add_argument("--inputs", required=True, action="append", type=Path)
    args = parser.parse_args(argv)
    root, historical = _logged_root(str(args.log), args.round_no, args.ply)
    side = census.Side(census.served_env(args.inputs, overrides=("teacher-unbudgeted",)))
    result = measure_root(side, root, seed=0, historical=historical)
    print(json.dumps({"round": args.round_no, "ply": args.ply, "seat": root.turn, **result},
                     allow_nan=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
