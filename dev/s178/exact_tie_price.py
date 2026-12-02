"""Price learned finishes on the exact-max ballot of a reproduced R55 root."""

from copy import deepcopy
from math import isfinite
from time import perf_counter

from dev.s178.lead_anchor import _action
from shengji.engine.round import actual_play_after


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
    return _action(actual_play_after(cloned, seat, previous))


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
    incumbent_request = _action(record["played"])
    selected = tied[best]
    request = incumbent_request if selected == incumbent else _action(actions[best])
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
