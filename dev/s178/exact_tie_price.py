"""Price learned finishes on the exact-max ballot of a reproduced R55 root."""

import argparse
from copy import deepcopy
import json
from math import isfinite
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from dev.s171 import census
from dev.s178 import lead_anchor as replay
from shengji import releases
from shengji.engine.round import actual_play_after
from shengji.eval import served_config
from shengji.train.unified_slots import LeafFrame

_CONTROL_FIELDS = (
    "work_complete", "worlds", "actions", "admitted", "admitted_indices", "selected_index",
    "played", "legal_count", "legal_complete", "leaf_greedy_finish_exact_skipped",
    "leaf_greedy_finish_applied", "model_ids",
)
_LEAD_FIELDS = ("exact_lead_status", "exact_lead_tie_baseline_kept",
                "exact_lead_first_trick", "exact_lead_worlds_completed")
_FOLLOW_FIELDS = ("exact_follow_attempted", "exact_follow_abandoned", "exact_follow_worlds")


def exact_tie_ballot(record, position):
    """Identify positions in the frozen admission order, using exact levels."""
    actions = record["admitted"]
    indices = record["admitted_indices"]
    scores = record["value_means" if position == 0 else "exact_follow_scores"]
    if (len(actions) != len(indices) or len(set(indices)) != len(indices)
            or not actions or len(scores) != len(actions)
            or not all(isfinite(score) for score in scores)):
        raise ValueError("invalid exact ballot")
    incumbent = indices.index(record["selected_index"])
    maximum = max(scores)
    return tuple(i for i, score in enumerate(scores) if score == maximum), incumbent


def _committed(root, action):
    cloned = deepcopy(root)
    previous = cloned.last_trick
    seat = cloned.turn
    cloned.play(seat, list(action))
    return replay._action(actual_play_after(cloned, seat, previous))


def price_reproduced_tie(bot, root, record, worlds, check_budget=None):
    """Score only tied exact-max actions on the reproduced decision's worlds.

    The caller supplies a fresh unbudgeted R55 bot with its unified leaf frame
    active, the historical control record already reproduced and the captured
    draw. This probe commits both requests to cloned rounds. The reported time
    is for the incremental value pass.
    """
    if root.phase != "play" or root.trick is None:
        raise ValueError("expected a live play root")
    position = len(root.trick.plays)
    if position == 0:
        complete = (record.get("exact_lead_status") == "complete"
                    and record.get("exact_lead_tie_baseline_kept") is True
                    and record.get("exact_lead_first_trick") == "minimax"
                    and record.get("exact_lead_worlds_completed") == len(worlds))
    else:
        complete = (record.get("exact_follow_attempted") is True
                    and "exact_follow_abandoned" in record
                    and record["exact_follow_abandoned"] is None
                    and record.get("exact_follow_worlds") == len(worlds))
    if (position >= 3 or not complete or not worlds or record.get("worlds") != len(worlds)
            or record.get("work_complete") is not True
            or record.get("leaf_greedy_finish_exact_skipped") is not True):
        raise ValueError("expected a completed exact-skip root with a reply remaining")
    tied, incumbent = exact_tie_ballot(record, position)
    if len(tied) < 2 or incumbent not in tied:
        raise ValueError("expected the incumbent in a multiple-action exact maximum")
    incumbent_request = replay._action(record["played"])
    if incumbent_request != replay._action(record["admitted"][incumbent]):
        raise ValueError("the served request overrides the incumbent ballot action")
    actions = [record["admitted"][index] for index in tied]
    if (not bot.leaf_greedy_finish or bot._leaf_greedy_exact_skipped
            or bot._leaf_greedy_top_applies(actions) or bot.leaf_greedy_deadline_ms
            or bot.serving_budget_seconds is not None or bot.unified_frame is None):
        raise ValueError("expected a fresh unbudgeted greedy-leaf pricing bot")
    t0 = perf_counter()
    values, batches = bot._value_means(root, root.turn, actions, worlds, check_budget)
    seconds = perf_counter() - t0
    stats = bot._leaf_greedy_record()
    if (not batches or values.shape != (len(tied),) or not all(map(isfinite, values))
            or bot._leaf_greedy["deadline_cut"] or bot._leaf_greedy["uncached"]
            or set(bot._leaf_greedy["cache"]) != {
                (tuple(action), index) for action in actions for index in range(len(worlds))
            }):
        raise ValueError("learned finishes did not cover the frozen ballot")
    # Preserve the incumbent when the learned prices tie.
    best = min(range(len(tied)), key=lambda i: (-values[i], tied[i] != incumbent, i))
    selected = tied[best]
    request = replay._action(actions[best])
    return {
        "exact_tied_slots": tied,
        "selected_slot": selected,
        "values": values.tolist(),
        "seconds": seconds,
        "batches": batches,
        "root_value_rows": len(actions) * len(worlds),
        "reply_plays": stats["leaf_greedy_reply_plays"],
        "control_requested": incumbent_request,
        "control_committed": _committed(root, incumbent_request),
        "alternative_requested": request,
        "alternative_committed": _committed(root, request),
    }


def _capture_control(bot, root, historical):
    """Replay the recorded proposal seed while retaining only the one world draw."""
    record, ledger, committed = historical
    bot._refusals = deepcopy(ledger)
    draw = bot._worlds
    worlds = None
    requests = 0

    def logged_seed(bits):
        nonlocal requests
        requests += 1
        if bits != 63 or requests != 1:
            raise ValueError("expected one historical 63-bit proposal seed request")
        return record["belief_seed"]

    def capture(*args, **kwargs):
        nonlocal worlds
        if worlds is not None:
            raise ValueError("expected one historical world draw")
        with patch.object(bot.sampler.rng, "getrandbits", logged_seed):
            draws, attempts = draw(*args, **kwargs)
        worlds = deepcopy(draws)
        return draws, attempts

    with patch.object(bot, "_worlds", capture):
        played = bot.decide_play(root, root.turn)
    if worlds is None or requests != 1 or len(worlds) != record["worlds"]:
        raise ValueError("historical replay did not reproduce the world count and seed use")
    actual = bot.last_decision_record
    if replay._action(played) != replay._action(record["played"]) or _committed(root, played) != committed:
        raise ValueError("historical replay did not reproduce the request and committed cards")
    replay._match_draw(record, actual)
    position = len(root.trick.plays)
    replay._require_match(record, actual, _CONTROL_FIELDS + (_FOLLOW_FIELDS if position else _LEAD_FIELDS))
    replay._score_gap(record, actual, "policy_log_odds_admitted", replay.POLICY_ATOL)
    replay._score_gap(record, actual, "policy_log_odds_listing", replay.POLICY_ATOL)
    # Exact levels use integer increments over the frozen world count.
    replay._require_match(record, actual, ("exact_follow_scores" if position else "value_means",))
    if position:
        replay._score_gap(record, actual, "value_means", replay.VALUE_ATOL)
    return worlds


def measure_logged_tie(side, root, historical):
    """Capture the real control once and feed its worlds to a separate RT4 consumer."""
    control, price = side.make(0), side.make(0)
    recorded, ledger, committed = historical
    manifest = releases.load(census.RELEASE)
    phase = "follow" if root.trick.plays else "lead"
    sha = manifest["packages"][manifest["stages"][phase]["value"]]["sha256"]
    if (control.unified_sha256 != sha or price.unified_sha256 != sha
            or recorded["unified"]["package"] != sha[:8]):
        raise ValueError("expected the recorded R55 unified value package")
    with served_config.process_env(side.env):
        worlds = _capture_control(control, root, historical)
        price._refusals = deepcopy(ledger)
        price.unified_frame = LeafFrame(price, root, root.turn)
        try:
            result = price_reproduced_tie(price, root, recorded, worlds)
        finally:
            price.unified_frame = None
    if result["control_committed"] != committed:
        raise ValueError("pricing did not preserve the committed control")
    # The served evaluator provides exact terminal values without a model forward.
    if price.unified_value_other or price.unified_reply_served:
        raise ValueError("pricing used an uncovered nonterminal value or reply")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", required=True, type=Path)
    parser.add_argument("--round", required=True, type=int, dest="round_no")
    parser.add_argument("--ply", required=True, type=int)
    parser.add_argument("--inputs", required=True, action="append", type=Path)
    args = parser.parse_args(argv)
    root, historical = replay._logged_control(str(args.log), args.round_no, args.ply)
    side = census.Side(census.served_env(args.inputs, overrides=("teacher-unbudgeted",)))
    report = measure_logged_tie(side, root, historical)
    print(json.dumps(report, allow_nan=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
