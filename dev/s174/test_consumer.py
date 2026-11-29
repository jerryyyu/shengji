import time

import numpy as np
import pytest

from dev.s174 import ballot
from shengji import releases
from shengji.ai.endgame import exhaustive_legal_actions
from shengji.eval.served_config import registry_name
from shengji.train import pv_search_policy as pv
from shengji.train.search_screen import exact_follow_summary, trace_fields
from test_endgame_compact import _play_round
from test_pv_admission_rules import predict, ZeroEvaluator


def fourth_seat():
    run = ["8", "8", "9", "9", "10", "10"]
    opening = [[suit + rank for rank in run] for suit in "CDS"]
    hands = [opening[0] + ["H3", "H6", "H8"], opening[1] + ["H9", "D6", "S9"],
             opening[2] + ["DJ", "S8", "D8"], "D10 DK H10 HJ DA HA SQ DQ HK".split()]
    rnd = _play_round("H", "A", 0, hands, "D9 H2 D6 H7 SK SK H2 D9".split(),
                      leader=0, attacker_points=35)
    for seat, play in enumerate(opening):
        rnd.play(seat, play)
    return rnd


def test_served_stack_commits_the_dev_pick_and_emits_duel_trace():
    rnd = fourth_seat()
    worlds = [(rnd.hands, rnd.buried)] * 64
    cfg = pv.PVSearchConfig(checkpoint_sha256="f" * 64, worlds=64, candidates=8, cap=4000,
                            exact_follow=True, exact_follow_max_cards=7, exact_follow_solver="compact-level",
                            exact_follow_anytime_eight=True, exact_follow_fourth_nine=True)
    bot = pv.PVSearchBot(predict, evaluator=ZeroEvaluator(), version=2, config=cfg, checkpoint="/dev/null", seed=7)
    bot._worlds = lambda *args: (worlds, 64)
    bot.scores = lambda r, s, actions, w: np.zeros((len(w), len(actions)))
    bot._value_means = lambda r, s, actions, w, check: (np.arange(len(actions)), 1)
    seat = rnd.turn
    anchor = exhaustive_legal_actions(rnd, seat, max_hand_cards=9)[0]
    played = bot._search(rnd, seat, anchor, time.perf_counter())
    rec = bot.last_decision_record
    assert rec["exact_follow_fourth_nine"] and rec["exact_follow_abandoned"] is None
    assert rec["exact_follow_completed_count"] == 64
    dev = ballot.evaluate(rnd, seat, rec["admitted"], worlds,
                          baseline_index=rec["exact_follow_baseline_index"],
                          value_means=rec["value_means"], max_nodes=bot.exact_follow_max_nodes)
    assert rec["exact_follow_baseline_index"] != dev["arm"]
    assert played == rec["admitted"][dev["arm"]]
    trace = trace_fields(rec)
    assert trace["exact_follow_fourth_nine"] is True
    summary = exact_follow_summary([{"decision_traces": [{"side": "arm", "decisions": [trace]}]}])
    assert summary["valid"] and summary["sides"]["arm"]["complete"] == 1
    rnd.play(seat, played)
    assert len(rnd.hands[seat]) == 3


def test_nine_requires_the_eight_card_stack():
    env = dict(releases.load(55)["env"], SHENGJI_PV_EXACT_FOLLOW_FOURTH_NINE="1")
    with pytest.raises(pv.PVSearchPolicyError, match="requires anytime eight"):
        registry_name(env)
