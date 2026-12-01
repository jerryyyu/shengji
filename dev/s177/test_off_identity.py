import copy
import io
import json

import pytest

from dev.s177 import off_identity

CONTROL_HEAD, OFF_HEAD = "a" * 40, "b" * 40


def _tape(seed):
    declares = [["declare", index % 4, index >= 100, None] for index in range(104)]
    plays = [dict(seat=seat, played="AS", fallback=False, forced=False, worlds=64, legal=2)
             for _ in range(25) for seat in range(4)]
    moves = declares + [["bury", 0, "3C 4C 5C 6C 7C 8C 9C TC"]]
    moves.extend(["play", row["seat"], row["played"]] for row in plays)
    return dict(schema="s171-census-deal-v1", winner_team=1, level_change=0,
                seed=seed, deal_key=f"deck:{seed:064x}", moves=moves, declares=[],
                bury={"seat": 0, "fallback_reason": None}, plays=plays,
                committed=[[row["seat"], row["played"]] for row in plays])


def _stream(head, arm, rows, *, seed=8, count=1):
    header = dict(schema=off_identity.SCHEMA, seed0=seed, deals=count, release=55, policy="R55",
                  head=head, arm=arm)
    return io.StringIO("\n".join(map(json.dumps, [header, *rows])) + "\n")


def _compare(control, off, *, count=1):
    return off_identity.compare(
        _stream(CONTROL_HEAD, "control", control, count=count),
        _stream(OFF_HEAD, "off", off, count=count),
        CONTROL_HEAD, OFF_HEAD, minimum=count,
    )


def test_identical_complete_tapes_with_one_matched_budget_fallback():
    row = _tape(8)
    row["plays"][0].update(fallback=True, reason="budget")
    assert _compare([row], [copy.deepcopy(row)]) == {
        "verdict": "IDENTICAL", "deals": 1, "searched_plays": 99, "play_budget_fallbacks_per_arm": 1,
    }


def test_refused_throw_uses_committed_cards_to_check_completeness():
    row = _tape(8)
    row["plays"][0]["played"] = "AS KS"
    row["moves"][105][2] = "AS KS"
    assert _compare([row], [row])["deals"] == 1


def test_incomplete_size_and_cohort_refuse():
    row = _tape(8)
    with pytest.raises(ValueError, match="at least 150"):
        off_identity.compare(_stream(CONTROL_HEAD, "control", [row]),
                             _stream(OFF_HEAD, "off", [row]), CONTROL_HEAD, OFF_HEAD)
    with pytest.raises(ValueError, match="missing capture row"):
        _compare([row], [])
    with pytest.raises(ValueError, match="outside the declared cohort"):
        _compare([row, row], [row])


def test_truncated_round_and_all_forced_round_refuse():
    row = _tape(8)
    row["moves"].pop()
    row["plays"].pop()
    row["committed"].pop()
    with pytest.raises(ValueError, match="incomplete play tape"):
        _compare([row], [row])
    row = _tape(8)
    for play in row["plays"]:
        play.update(forced=True)
    with pytest.raises(ValueError, match="no completed competitive"):
        _compare([row], [row])


def test_matching_actions_and_outcomes_do_not_hide_receipt_drift():
    row = _tape(8)
    off = copy.deepcopy(row)
    off["plays"][0]["worlds"] = 63
    with pytest.raises(ValueError, match="identity failed in plays"):
        _compare([row], [off])


def test_same_deck_twice_cannot_count_toward_identity():
    rows = [_tape(8), _tape(9)]
    rows[1]["deal_key"] = rows[0]["deal_key"]
    with pytest.raises(ValueError, match="duplicate deal key"):
        _compare(rows, rows, count=2)


def test_relabelled_pre_change_tape_refuses():
    row = _tape(8)
    with pytest.raises(ValueError, match="pre-change and post-change heads"):
        off_identity.compare(_stream(CONTROL_HEAD, "control", [row]),
                             _stream(CONTROL_HEAD, "off", [row]),
                             CONTROL_HEAD, CONTROL_HEAD, minimum=1)

@pytest.mark.parametrize("field", ["level_change", "winner_team", "deal_key"])
def test_matching_incomplete_results_refuse(field):
    row = _tape(8)
    del row[field]
    with pytest.raises(ValueError, match="round outcome"):
        _compare([row], [row])


def test_committed_card_must_come_from_the_requested_play():
    row = _tape(8)
    row["committed"][0][1] = "KS"
    with pytest.raises(ValueError, match="absent from requested"):
        _compare([row], [row])
