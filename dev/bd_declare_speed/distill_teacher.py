"""Record actor-visible W64 declaration examples on a fixed deal trajectory."""
from __future__ import annotations

import math

from dev.s170 import site_evidence
from shengji.train.value_declare import PASS, candidate_outcomes


def _show(declaration):
    return dict(seat=declaration["seat"], cards=tuple(sorted(declaration["cards"])),
                strength=declaration["strength"])


def actor_view(rnd, seat, final):
    """Pre-decision inputs. The deck, kitty, and other hands' cards are private."""
    if rnd.phase not in ("deal", "declare") or (final and rnd.phase != "declare"):
        raise ValueError("the snapshot is not at the requested declaration phase")
    return dict(
        seat=seat, final=final, trump_rank=rnd.trump_rank, banker=rnd.banker,
        hand=tuple(sorted(rnd.hands[seat])), hand_sizes=tuple(map(len, rnd.hands)),
        declaration=_show(rnd.declaration) if rnd.declaration else None,
        declarations=tuple(_show(show) for show in rnd.declarations),
        passed=tuple(sorted(rnd.passed)),
    )


def _cards(option):
    return PASS if option is None else " ".join(option)


def _candidates(outcomes):
    return [dict(banker=banker, trump=trump, cards=_cards(cards))
            for (banker, trump), cards in outcomes]


def teacher_row(bot, rnd, seat, final, *, model_sha, worlds=64, adaptive=False):
    """Score one admitted state and bind the record to the ordered engine ballot.

    The caller owns the deal trajectory and decides which policy commits a move.
    A teacher fault propagates to the producer instead of silently dropping a row.
    """
    heuristic, admitted = bot.declare_gate(rnd, seat, final)
    if not admitted:
        return None
    view = actor_view(rnd, seat, final)
    if len(model_sha) != 64 or bot.unified_value_model.package_sha256 != model_sha:
        raise ValueError("declaration teacher does not match the pinned model")
    outcomes = candidate_outcomes(rnd, seat, rnd.declare_options(seat), heuristic)
    labels = " | ".join(f"{banker}:{trump}={_cards(cards)}"
                        for (banker, trump), cards in outcomes)
    choice = bot.decide_declare(rnd, seat, final)
    record = bot.last_declare_record
    if not isinstance(record, dict):
        raise ValueError("missing declaration teacher record")
    means = record.get("outcome_means")
    completed = record.get("worlds_completed")
    allowed = (16, 64) if adaptive and len(outcomes) > 1 else (worlds,)
    if (record.get("worlds") != worlds or type(completed) is not int or completed not in allowed
            or record.get("leaf_first_trick_fallbacks") != 0
            or (record.get("pass_worlds") or {}).get("fallbacks", 0) != 0
            or not isinstance(means, list) or len(means) != len(outcomes)
            or not all(math.isfinite(value) for value in means)):
        raise ValueError("incomplete W64 declaration labels")
    if adaptive:
        pruned = record.get("fast_declare_pruned", [])
        if (not isinstance(pruned, list) or any(type(index) is not int or not 0 < index < len(outcomes) for index in pruned)
                or len(set(pruned)) != len(pruned) or (completed == 16 and pruned)
                or "served_bury" in record or record.get("evaluated") is not True):
            raise ValueError("invalid two-stage declaration completion")
        expected = completed * len(outcomes) - (completed - 16) * len(pruned)
        projected = dict(stage="declare", model=record["model_ids"]["value"],
                         fallback=record["fallback_reason"], expected_rows=expected,
                         value=record.get("unified_value"))
    else:
        projected = site_evidence.project("declare", record)
    site_evidence.validate(projected, "declare", True, unified_model=model_sha[:8])
    if (record.get("seat") != seat or record.get("final") != final
            or record.get("cards_dealt") != sum(view["hand_sizes"])
            or record.get("heuristic") != _cards(heuristic) or record.get("outcomes") != labels
            or record.get("played") != _cards(choice)):
        raise ValueError("teacher record does not match the snapshot and ballot")
    candidates = _candidates(outcomes)
    played = _cards(choice)
    if played not in {candidate["cards"] for candidate in candidates}:
        raise ValueError("teacher choice is outside the scored ballot")
    row = dict(actor=view, candidates=candidates, choice=played, values=means)
    if adaptive:
        row.update(completed=completed, scored_positions=expected)
    return row


def deal_rows(rnd, incumbent_bots, teacher_bots, *, model_sha, score=None, observe_incumbent=None):
    """Return complete labels from one incumbent-driven deal, with no partial output."""
    if rnd.phase != "deal" or any(rnd.hands):
        raise ValueError("teacher deal must start before the first draw")
    rows = []
    score = teacher_row if score is None else score

    def record(seat, final):
        teacher = teacher_bots[seat]
        row = score(teacher, rnd, seat, final, model_sha=model_sha)
        if row is not None:
            rows.append(row)
        incumbent = incumbent_bots[seat]
        observing = row is not None and observe_incumbent is not None
        admitted = incumbent.declare_gate(rnd, seat, final)[1] if observing else False
        choice = incumbent.decide_declare(rnd, seat, final)
        if observing:
            observe_incumbent(row, incumbent, rnd, seat, choice, admitted)
        if choice:
            rnd.declare(seat, choice)

    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        record(seat, False)
    for seat in range(4):
        record(seat, True)
    return rows
