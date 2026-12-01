from collections import Counter
from pathlib import Path
import random
import sys
from unittest.mock import patch

import numpy as np
import pytest

from shengji import releases
from shengji.ai.belief_numpy import BeliefProposal
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.cards import card_rank
from shengji.engine.game import Game
from shengji.eval.served_config import process_env
from shengji.rl.encode import CARD_INDEX
from shengji.train.belief_labels import belief_labels
from shengji.train import pv_search_policy as pv

sys.path.insert(0, str(Path(__file__).resolve().parent))
from targeted_oracle import ARMS, OracleProbeError, SelectiveProposal, oracle_play


class FlatBelief:
    def marginals(self, inputs):
        self.visible = {k: v.copy() if isinstance(v, np.ndarray) else v for k, v in inputs.items()}
        return np.ones_like(inputs["M"], dtype=np.float64)


def fixture(seed=625091990):
    rnd = Game(random.Random(seed)).start_round()
    baseline = HeuristicBot()
    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        cards = baseline.decide_declare(rnd, seat)
        if cards:
            rnd.declare(seat, cards)
    rnd.finalize_declare()
    rnd.bury(rnd.banker, baseline.decide_bury(rnd, rnd.banker))
    return rnd


@pytest.mark.parametrize("arm", ARMS)
def test_each_class_pins_exact_true_copies_to_world_proposal(arm):
    rnd = fixture()
    seat = (rnd.banker + 1) % 4
    model = FlatBelief()
    proposal = SelectiveProposal(model, rnd, seat, arm=arm, seed=173, batch=12)
    truth = belief_labels(rnd, seat).astype(np.int64)
    visible = model.visible
    free = truth - visible["K"]
    expected = np.zeros_like(free)
    for code, row in CARD_INDEX.items():
        for receiver in range(4):
            selected = {
                "partner": receiver == 1,
                "opponents": receiver in (0, 2),
                "kitty": receiver == 3,
                "trumps": rnd.ordering.eff_suit(code) == "T",
                "aces-kings-pairs": card_rank(code) in ("A", "K") or truth[row, receiver] == 2,
            }
            expected[row, receiver] = free[row, receiver] if selected[arm] else 0
    assert expected.sum() > 0
    np.testing.assert_array_equal(proposal.oracle_pins, expected)
    ordinary_model = FlatBelief()
    ordinary = BeliefProposal(ordinary_model, rnd, seat, seed=173, batch=12)
    for k in model.visible:
        np.testing.assert_array_equal(model.visible[k], ordinary_model.visible[k])
    for _ in range(12):
        hands, kitty = proposal(rnd, seat, None)
        plain_hands, plain_kitty = ordinary(rnd, seat, None)
        for recv, data in enumerate([hands[(seat + n) % 4] for n in (1, 2, 3)] + [kitty]):
            actual = Counter(data)
            assert len(data) == truth[:, recv].sum()
            assert all(actual[code] >= proposal.inp["K"][row, recv] for code, row in CARD_INDEX.items())
        assert Counter(kitty) + sum((Counter(h) for h in hands.values()), Counter()) == Counter(
            rnd.buried) + sum((Counter(rnd.hands[s]) for s in hands), Counter())
        assert Counter(plain_kitty) + sum((Counter(h) for h in plain_hands.values()), Counter()) == Counter(
            kitty) + sum((Counter(h) for h in hands.values()), Counter())


def test_known_banker_kitty_preserves_the_same_worlds():
    rnd = fixture()
    baseline = BeliefProposal(FlatBelief(), rnd, rnd.banker, seed=6, batch=4)
    oracle = SelectiveProposal(FlatBelief(), rnd, rnd.banker, seed=6, batch=4, arm="kitty")
    assert oracle.oracle_pins.sum() == 0
    assert [baseline(rnd, rnd.banker, None) for _ in range(4)] == [
        oracle(rnd, rnd.banker, None) for _ in range(4)]


@pytest.fixture
def r55_env():
    manifest = releases.load(55)
    packages = {}
    for d in ("prod-r52", "rt4-r55", "unified-winner"):
        packages.update(releases.package_paths(manifest, Path.home() / "model-vault" / d))
    if set(packages) != set(manifest["packages"]):
        pytest.skip("release 55 packages are required for the consumer check")
    return releases.local_env(manifest, packages)


@pytest.mark.parametrize("mode", ["conditioned", "one-fill", "misordered-fill"])
def test_real_r55_decision_consumes_selected_worlds_and_commits(r55_env, monkeypatch, mode):
    rnd = fixture()
    rnd.play(rnd.turn, [rnd.hands[rnd.turn][0]])
    seat = rnd.turn
    receipts = []
    with process_env(r55_env):
        _, bot = releases._build(r55_env, False, 7)
        native = bot._value_means
        consumed = []
        if mode != "conditioned":
            draw_history = pv.sample_worlds_history_legal
            monkeypatch.setattr(bot.sampler, "SAMPLE_ATTEMPT_FACTOR", 1)

            def draw_with_one_short(sampler, root, acting, count, *args, **kwargs):
                source = kwargs["propose"]

                def partial_source(rnd, s, mem):
                    if source.drawn == count - 1:
                        return None
                    return source(rnd, s, mem)

                worlds, attempts, stats = draw_history(
                    sampler, root, acting, count, *args, **{**kwargs, "propose": partial_source})
                assert stats["history_fill_worlds"] == 1
                if mode == "misordered-fill":
                    worlds = worlds[-1:] + worlds[:-1]
                return worlds, attempts, stats

            monkeypatch.setattr(pv, "sample_worlds_history_legal", draw_with_one_short)

        def capture(root, acting, actions, worlds, check_budget=None):
            consumed.extend(worlds)
            return native(root, acting, actions, worlds, check_budget)

        if mode == "misordered-fill":
            with pytest.raises(OracleProbeError, match="conditioned draw constraints"), oracle_play(bot, "kitty", receipts):
                bot.decide_play(rnd, seat)
            return
        with patch.object(bot, "_value_means", capture), oracle_play(bot, "kitty", receipts):
            cards = bot.decide_play(rnd, seat)
        assert bot.last_decision_record["work_complete"], bot.last_decision_record.get("error_message")
        assert bot.unified_shared_hits > 0
    assert receipts[0]["pins_by_receiver"] == [0, 0, 0, 8]
    assert len(consumed) == receipts[0]["worlds"] == 64
    fill = receipts[0]["fill_worlds"]
    assert fill == (0 if mode == "conditioned" else 1)
    assert all(Counter(kitty) == Counter(rnd.buried) for _, kitty in consumed[:len(consumed) - fill])
    if fill:
        assert Counter(consumed[-1][1]) != Counter(rnd.buried)
    rnd.play(seat, cards)


@pytest.mark.parametrize("stage", ["prepare", "draw"])
def test_r55_refuses_belief_fallback_instead_of_committing_unpinned_play(r55_env, stage):
    rnd = fixture()
    with process_env(r55_env):
        _, bot = releases._build(r55_env, False, 7)
        target = (bot.belief_model, "marginals") if stage == "prepare" else (SelectiveProposal, "_refill")
        with (patch.object(*target, side_effect=ValueError("injected")),
              pytest.raises(OracleProbeError, match="full-world contract") as error,
              oracle_play(bot, "partner", [])):
            bot.decide_play(rnd, rnd.turn)
        assert str(error.value.__cause__) == "injected"
        assert f"proposal_built={stage == 'draw'}" in str(error.value)
        assert "belief_fallback=1 belief_error=ValueError" in str(error.value)


def test_optional_stage_cannot_hide_a_treatment_fault(r55_env):
    rnd = fixture()
    with process_env(r55_env):
        _, bot = releases._build(r55_env, False, 7)
        with (patch.object(bot.belief_model, "marginals", side_effect=ValueError("injected")),
              pytest.raises(OracleProbeError, match="full-world contract"),
              oracle_play(bot, "partner", [])):
            try:
                bot.decide_play(rnd, rnd.turn)
            except OracleProbeError:
                pass


def test_banker_show_in_legal_burial_reports_false_hand_pin(r55_env):
    from shengji.engine.cards import make_deck
    from shengji.engine.round import Round
    from shengji.train.bury_wide_value import wide_bury_candidates

    banker = ("S2 S3 S3 S4 S4 S6 S6 S7 S7 S8 S8 S9 S9 SJ SJ SQ SQ "
              "H5 H5 H10 H10 HK HK D5 D5 D10 D10 DK DK C5 C5 C10 C10").split()
    others = iter((Counter(make_deck()) - Counter(banker)).elements())
    dealt = iter(banker[:25])
    rnd = Round("2", 0)
    rnd.deck = [next(dealt) if i % 4 == 0 else next(others) for i in range(100)] + banker[25:]
    rnd.kitty = rnd.deck[100:]
    assert Counter(rnd.deck) == Counter(make_deck())
    while rnd.phase == "deal":
        rnd.deal_next()
    rnd.declare(0, ["S2"])
    rnd.finalize_declare()
    with process_env(r55_env):
        _, bot = releases._build(r55_env, False, 7)
        incumbent = HeuristicBot().decide_bury(rnd, 0)
        ballot, _ = wide_bury_candidates(rnd, 0, bot._bury_candidates(rnd, incumbent), 64)
        rnd.bury(0, next(cards for cards in ballot if "S2" in cards))
        rnd.play(0, ["S7"])
        with pytest.raises(OracleProbeError, match="full-world contract") as error:
            with oracle_play(bot, "opponents", []):
                bot.decide_play(rnd, 1)
    assert str(error.value.__cause__) == "public holder pins exceed true hand or kitty counts"
