"""S171 census kit: the summary arithmetic, the read-only row builders, and behaviour preservation.

Run from server/ with PYTHONPATH=.:../dev/s171.  The real-package identity test needs the release 55
packages: S171_PACKAGE_DIRS (os.pathsep-separated directories holding them by basename); without it
it skips, and under SHENGJI_REQUIRE_PV_PACKAGE=1 it fails instead.
"""
import copy
import json
import os
import random
from pathlib import Path

import pytest

import census

REPO = Path(__file__).resolve().parents[2]
DIRS = [d for d in os.environ.get("S171_PACKAGE_DIRS", "").split(os.pathsep) if d]


def _round_at(cards_left, seed=5):
    """A real round played by the heuristic until every hand holds ``cards_left`` cards or fewer."""
    from shengji.ai.heuristic import HeuristicBot
    from shengji.engine.game import Game
    game = Game(random.Random(seed))
    rnd = game.start_round()
    bot = HeuristicBot()
    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        cards = bot.decide_declare(rnd, seat)
        if cards:
            rnd.declare(seat, cards)
    for seat in range(4):
        cards = bot.decide_declare(rnd, seat, final=True)
        if cards:
            rnd.declare(seat, cards)
    rnd.finalize_declare()
    rnd.bury(rnd.banker, bot.decide_bury(rnd, rnd.banker))
    while max(len(h) for h in rnd.hands) > cards_left or (rnd.trick is not None and rnd.trick.plays):
        rnd.play(rnd.turn, bot.decide_play(rnd, rnd.turn))
    return rnd, bot


def _state(rnd):
    return json.dumps(dict(hands=rnd.hands, buried=rnd.buried, history=repr(rnd.history),
                           trick=repr(rnd.trick), points=rnd.attacker_points, turn=rnd.turn,
                           phase=rnd.phase), default=str)


def test_window_is_registered_and_matches_the_block():
    window = json.loads((REPO / "server/runs/seed_windows.d/s171-census-2723000000.json").read_text())
    assert window["seed0"] == census.SEED0 and window["span"] == [census.SEED0, census.SEED0 + window["clusters"]]
    assert window["clusters"] >= census.PILOT_DEALS


def test_cluster_ci_is_a_ratio_of_sums_with_a_bracketing_interval():
    point, lo, hi = census.cluster_ci([(1, 2), (0, 2), (2, 4), (3, 4)])
    assert point == pytest.approx(6 / 12)
    assert lo <= point <= hi
    assert census.cluster_ci([]) == (None, None, None)
    assert census.cluster_ci([(0, 0)]) == (None, None, None)


def test_dd_scores_leave_the_true_round_untouched_and_solve_exactly():
    rnd, bot = _round_at(4)
    before = _state(rnd)
    seat = rnd.turn
    from shengji.harvest.legal import enumerate_legal
    legal = list(enumerate_legal(rnd, seat, cap=64).actions)
    moves = {f"m{i}": list(a) for i, a in enumerate(legal[:3])}
    scores = census.dd_scores(rnd, seat, moves)
    assert "error" not in scores, scores
    assert set(scores) == set(moves) | {"nodes"}
    assert all(isinstance(scores[k], float) for k in moves)
    assert _state(rnd) == before


def _record(**kw):
    rec = {"schema": "pv-search-decision-v1", "work_complete": True, "legal_count": 12, "actions": 12,
           "admitted": [["3S"], ["AS"], ["KS"]], "admitted_indices": [5, 0, 1],
           "policy_log_odds_admitted": [-3.0, 1.0, 0.5],
           "policy_log_odds_listing": [1.0, 0.5, 0.2, 0.1, 0.0, -3.0, -4.0, -5.0, -6.0, -7.0, -8.0, -9.0],
           "selected_index": 5, "value_means": [0.4, 0.1, 0.2], "k_used": 3,
           "unified": {"reply_rows": 7, "reply_left": 2}, "lead_anchor_source": "heuristic"}
    rec.update(kw)
    return rec


def test_play_row_marks_a_decisive_anchor_and_its_search_gain():
    rnd, _ = _round_at(10)
    row = census.play_row(rnd, rnd.turn, _record(), ["3S"], dd=False)
    assert row["picked"] and row["slot0_rank"] == 6 and row["decisive"]
    assert not row["slot0_is_policy_top1"] and not row["played_is_policy_top1"]
    assert row["v_slot0"] - row["v_alt"] == pytest.approx(0.2)
    assert row["v_top1"] == pytest.approx(0.1)
    assert row["reply_left"] == 2 and row["reply_rows"] == 7


def test_play_row_anchor_inside_top_k_is_not_decisive():
    rnd, _ = _round_at(10)
    listing = [1.0, 0.5, 0.2, 0.1, 0.0, 0.9, -0.1, -0.2, -0.3, -0.4, -0.5, -0.6]
    row = census.play_row(rnd, rnd.turn, _record(policy_log_odds_listing=listing,
                                                 policy_log_odds_admitted=[0.9, 1.0, 0.5]), ["3S"], dd=False)
    assert row["picked"] and row["slot0_rank"] == 2 and not row["decisive"]


def test_play_row_fallback_and_forced():
    rnd, _ = _round_at(10)
    fb = census.play_row(rnd, rnd.turn, {"schema": "pv-search-fallback-v1", "reason": "budget",
                                         "work_complete": False}, ["3S"])
    assert fb["fallback"] and fb["reason"] == "budget"
    forced = census.play_row(rnd, rnd.turn, _record(legal_count=1), ["3S"])
    assert forced["forced"] and not forced["fallback"]


def test_declare_row_sites():
    rnd, _ = _round_at(10)
    assert census.declare_row(rnd, 0, False, [["2S"]], None, None)["site"] == "unexamined"
    kept = census.declare_row(rnd, 0, True, [["2S"]], ["2S"],
                              {"changed": False, "heuristic": "2S", "value_choice": "PASS",
                               "heuristic_mean": 0.1, "best_mean": 0.1, "gate": "final"})
    assert kept["site"] == "kept" and kept["search_gap"] == 0.0
    over = census.declare_row(rnd, 0, False, [["2S"]], None, {"changed": True, "heuristic": "2S"})
    assert over["site"] == "overridden"


def test_summary_counts_sites_per_deal():
    rnd, _ = _round_at(10)
    plays = [census.play_row(rnd, rnd.turn, _record(), ["3S"], dd=False),
             census.play_row(rnd, rnd.turn, {"schema": "pv-search-fallback-v1", "work_complete": False}, ["3S"])]
    deal = dict(round_kind="first", declares=[census.declare_row(rnd, 0, False, [["2S"]], None, None)], plays=plays,
                bury={"fallback_reason": None, "replies_left": 0})
    out = census.summarize([deal, copy.deepcopy(deal)])
    s = out["sites"]
    assert s["anchor"]["decisive"]["point"] == 1.0 and s["anchor"]["decisive"]["n"] == 2
    assert s["fallback"]["play"]["point"] == 0.5 and s["fallback"]["play"]["n"] == 4
    assert s["declare"]["unexamined"]["point"] == 1.0
    assert s["declare"]["unexamined_fixed_banker"]["n"] == 0
    assert s["rules_applied"] == {}
    assert s["replies"]["play_reply_clones_ft1"] == 4


@pytest.fixture
def package_dirs():
    if not DIRS:
        if os.environ.get("SHENGJI_REQUIRE_PV_PACKAGE") == "1":
            pytest.fail("SHENGJI_REQUIRE_PV_PACKAGE=1 but S171_PACKAGE_DIRS is unset")
        pytest.skip("set S171_PACKAGE_DIRS to the release 55 package directories")
    return DIRS


@pytest.mark.parametrize("index", [0, 1])
def test_instrumentation_preserves_every_move(package_dirs, index):
    """Release 55 as served, unbudgeted (the served search to completion, so no wall clock enters a
    decision): the same seeds give the same declarations, bury and plays with the census reads and
    the exact probe on as with no reads at all.  Index 0 is a first round, index 1 a fixed banker.
    Release 55 is served on the compiled engine (fly.toml SHENGJI_FAST=1), so the pure run skips."""
    from shengji.engine import fast
    if not fast.is_active():
        pytest.skip("release 55 is served on the compiled engine; run with --engine compiled")
    side = census.Side(census.served_env(package_dirs, overrides=("teacher-unbudgeted",)))
    seed = census.SEED0 + 990 + index
    plain = census.play_deal(seed, census.SEED0 + 990, side, instrument=False)
    seen = census.play_deal(seed, census.SEED0 + 990, side, instrument=True, dd=True)
    assert seen["moves"] == plain["moves"]
    assert any("dd" in r for r in seen["plays"]), "the exact probe never ran"
    assert seen["round_kind"] == ("first" if index == 0 else "fixed_banker")
