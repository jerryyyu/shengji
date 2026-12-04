"""Unit and integration tests for fast two-stage + event-gated BD declarations."""
from __future__ import annotations

import random
import types

import numpy as np
import pytest

from dev.bd_declare_speed.bot import FastDeclareMixin, wrap_with_fast_declare
from dev.bd_declare_speed.duel import ARMS, SCHEMA, _validate, arm_config, load_bd64_policy
from dev.bd_declare_speed.screen import (
    FastDeclareConfig,
    MidDealCacheEntry,
    combine_declare_means,
    screen_declare_outcomes,
    should_skip_mid_deal_reeval,
)
from shengji.engine.game import Game
from shengji.train import value_declare as value_declare_model
from shengji.train.pv_search_policy import PVSearchBot


def _make_stub_bot(
    *,
    value_declare_worlds: int = 64,
    value_declare_margin: float = 0.0,
    score_fn=None,
    with_instance_site: bool = False,
) -> PVSearchBot:
    """Build a minimal deterministic PVSearchBot with a custom evaluator for declare tests."""

    class _StubEval:
        def __init__(self, fn):
            self._fn = fn
            self.calls = 0
            self.rows = 0

        def score(self, positions, seat):
            self.calls += 1
            self.rows += len(positions)
            return np.asarray([self._fn(pos, seat) for pos in positions], dtype=np.float64)

    class _StubBot(PVSearchBot):
        def __init__(self):
            self.seed = 42
            self.rng = random.Random(42)
            self.policy_name = "stub-bd64"
            self.evaluator = _StubEval(score_fn or (lambda pos, seat: 0.0))
            self.batch_size = 256
            self.serving_budget_seconds = None
            self.value_declare = True
            self.value_declare_worlds = value_declare_worlds
            self.value_declare_margin = value_declare_margin
            self.value_declare_every_first = True
            self.value_declare_every = False
            self.value_declare_pass_worlds = False
            self.value_declare_served_bury = False
            self.value_declare_wait = False
            self.declare_asap_first = False
            self.partner_declare_margin_milli = 0
            self.leaf_policy_first_trick = False
            self.last_declare_record = None
            self.unified_sites = ()

        def _policy_first_trick(self, finisher, check_budget):
            return None

        def model_ids(self, stage):
            return {"value": "stub1234"}

    bot = _StubBot()
    if with_instance_site:
        bot.unified_sites = ("declare",)
        base_decide = type(bot).decide_declare

        def _site_wrap(self, rnd, seat, *args, **kw):
            before = self.evaluator.rows
            res = base_decide(self, rnd, seat, *args, **kw)
            rec = getattr(self, "last_declare_record", None)
            if isinstance(rec, dict) and rec.get("evaluated"):
                rec["unified_value"] = {
                    "package": "stub1234",
                    "rows": self.evaluator.rows - before,
                    "trunk_forwards": max(1, (self.evaluator.rows - before) // 2),
                    "error": None,
                }
            return res

        bot.decide_declare = types.MethodType(_site_wrap, bot)
    return bot


def _find_multi_option_state(seed: int = 17):
    """Advance a first-round deal until some seat has >= 2 legal declaration options."""
    game = Game(random.Random(seed))
    rnd = game.start_round()
    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        opts = rnd.declare_options(seat)
        if len(opts) >= 2:
            return rnd, seat, opts
    raise AssertionError("expected a state with >= 2 declare options")


# -- FastDeclareConfig & pure statistical screening tests --------------------


def test_config_validation():
    cfg = FastDeclareConfig()
    assert cfg.screen_worlds == 16
    assert cfg.early_stop_z == 1.5
    assert cfg.prune_z == 2.0
    assert cfg.event_gate is False
    assert cfg.refresh_every_cards == 4

    with pytest.raises(ValueError):
        FastDeclareConfig(screen_worlds=1)
    with pytest.raises(ValueError):
        FastDeclareConfig(early_stop_z=-0.1)
    with pytest.raises(ValueError):
        FastDeclareConfig(early_stop_z=3.0, prune_z=2.0)
    with pytest.raises(ValueError):
        FastDeclareConfig(event_gate="yes")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        FastDeclareConfig(refresh_every_cards=0)


def test_screen_declare_outcomes_early_stops_on_clear_separation():
    rng = np.random.default_rng(7)
    base = rng.normal(0.0, 0.2, size=(16, 1))
    # Outcome 1 clearly dominates 0 and 2 across paired worlds with tiny diff variance.
    mat = np.hstack([base, base + 0.50 + rng.normal(0.0, 0.02, (16, 1)), base - 0.30 + rng.normal(0.0, 0.02, (16, 1))])
    res = screen_declare_outcomes(mat, early_stop_z=2.5, prune_z=3.0)
    assert res.early_stopped is True
    assert res.leader == 1
    assert res.runner_up == 0
    assert res.survivors == (1,)


def test_screen_declare_outcomes_respects_value_declare_margin():
    rng = np.random.default_rng(11)
    base = rng.normal(0.0, 0.1, size=(16, 1))
    # Outcome 1 beats 0 by +0.12 with low SE, but value_declare_margin is 0.11 so gap-over-margin is tiny.
    mat = np.hstack([base, base + 0.12 + rng.normal(0.0, 0.03, (16, 1))])
    res_no_margin = screen_declare_outcomes(mat, early_stop_z=2.5, prune_z=3.0, value_declare_margin=0.0)
    res_with_margin = screen_declare_outcomes(mat, early_stop_z=2.5, prune_z=3.0, value_declare_margin=0.11)
    assert res_no_margin.early_stopped is True
    assert res_with_margin.early_stopped is False
    assert res_with_margin.survivors == (0, 1)


def test_screen_declare_outcomes_prunes_dominated_and_always_keeps_slot_zero():
    rng = np.random.default_rng(13)
    base = rng.normal(0.0, 0.2, size=(16, 1))
    # Slot 0 is weak (must still be kept!), slots 1 & 2 are neck-and-neck, slot 3 is clearly dominated.
    mat = np.hstack([
        base - 0.80 + rng.normal(0.0, 0.01, (16, 1)),
        base + 0.40 + rng.normal(0.0, 0.05, (16, 1)),
        base + 0.39 + rng.normal(0.0, 0.05, (16, 1)),
        base - 0.90 + rng.normal(0.0, 0.01, (16, 1)),
    ])
    res = screen_declare_outcomes(mat, early_stop_z=2.5, prune_z=3.0)
    assert res.early_stopped is False
    assert 0 in res.survivors
    assert 1 in res.survivors and 2 in res.survivors
    assert 3 not in res.survivors


def test_combine_declare_means_matches_full_64_worlds_and_clamps_pruned():
    rng = np.random.default_rng(19)
    full = rng.normal(0.0, 0.5, size=(64, 4))
    # Make slot 3 pruned while slots 0, 1, 2 survive, and artificially give slot 3 a higher Stage-1 mean
    # than the Stage-2 survivors' final mean to verify clamping below min(survivors).
    full[:16, 3] = 2.0
    full[16:, :3] = -1.0
    means = combine_declare_means(full[:16], full[16:, [0, 1, 2]], (0, 1, 2))
    np.testing.assert_allclose(means[:3], full[:, :3].mean(axis=0), rtol=0, atol=1e-12)
    assert means[3] < min(means[0], means[1], means[2])


def test_should_skip_mid_deal_reeval_all_triggers():
    prev = MidDealCacheEntry(
        round_id=100,
        hand_size=6,
        heuristic_key=None,
        options_key=(("H2",),),
        declaration_key=None,
        hand_snapshot=("C4", "C7", "D5", "H2", "S6", "S9"),
        played=None,
    )
    # Junk off-suit card -> skip.
    skip, reason = should_skip_mid_deal_reeval(
        prev,
        round_id=100,
        hand_size=7,
        heuristic_key=None,
        options_key=(("H2",),),
        declaration_key=None,
        new_cards=["C8"],
        trump_rank="2",
        refresh_every_cards=4,
    )
    assert (skip, reason) == (True, "cached-pass")

    # Relevant suit card (H = declarable suit) -> evaluate.
    assert should_skip_mid_deal_reeval(
        prev, round_id=100, hand_size=7, heuristic_key=None, options_key=(("H2",),),
        declaration_key=None, new_cards=["H9"], trump_rank="2", refresh_every_cards=4,
    ) == (False, "relevant-card")

    # Joker or trump rank -> evaluate.
    assert should_skip_mid_deal_reeval(
        prev, round_id=100, hand_size=7, heuristic_key=None, options_key=(("H2",),),
        declaration_key=None, new_cards=["LJ"], trump_rank="2", refresh_every_cards=4,
    ) == (False, "relevant-card")
    assert should_skip_mid_deal_reeval(
        prev, round_id=100, hand_size=7, heuristic_key=None, options_key=(("H2",),),
        declaration_key=None, new_cards=["BJ"], trump_rank="2", refresh_every_cards=4,
    ) == (False, "relevant-card")
    assert should_skip_mid_deal_reeval(
        prev, round_id=100, hand_size=7, heuristic_key=None, options_key=(("H2",),),
        declaration_key=None, new_cards=["C2"], trump_rank="2", refresh_every_cards=4,
    ) == (False, "relevant-card")

    # Refresh interval -> evaluate.
    assert should_skip_mid_deal_reeval(
        prev, round_id=100, hand_size=10, heuristic_key=None, options_key=(("H2",),),
        declaration_key=None, new_cards=["C8"], trump_rank="2", refresh_every_cards=4,
    ) == (False, "refresh-interval")

    # Heuristic crossed threshold -> evaluate.
    assert should_skip_mid_deal_reeval(
        prev, round_id=100, hand_size=7, heuristic_key=("H2",), options_key=(("H2",),),
        declaration_key=None, new_cards=["C8"], trump_rank="2", refresh_every_cards=4,
    ) == (False, "heuristic-changed")

    # Declaration state changed -> evaluate.
    assert should_skip_mid_deal_reeval(
        prev, round_id=100, hand_size=7, heuristic_key=None, options_key=(("H2",),),
        declaration_key=(1, ("S2",)), new_cards=["C8"], trump_rank="2", refresh_every_cards=4,
    ) == (False, "declaration-changed")

    # Previously declared -> never skip.
    prev_decl = MidDealCacheEntry(**{**prev.__dict__, "played": ("H2",)})
    assert should_skip_mid_deal_reeval(
        prev_decl, round_id=100, hand_size=7, heuristic_key=None, options_key=(("H2",),),
        declaration_key=None, new_cards=["C8"], trump_rank="2", refresh_every_cards=4,
    ) == (False, "prev-declared")


# -- FastDeclareMixin integration tests on real PVSearchBot ------------------


def test_exact_64_world_parity_when_all_outcomes_survive():
    rnd, seat, _ = _find_multi_option_state(seed=23)

    def noisy_score(pos, s):
        # Deterministic per-position score with zero separation so all outcomes survive Stage 1.
        h = hash((pos.trump_suit, pos.banker, tuple(sorted(pos.hands[s]))))
        return ((h % 1000) - 500) / 1000.0

    base = _make_stub_bot(score_fn=noisy_score, with_instance_site=True)
    # Huge z thresholds guarantee no early-stop and no pruning -> must match BD64 bit-for-bit!
    fast_bot = wrap_with_fast_declare(
        base,
        FastDeclareConfig(screen_worlds=16, early_stop_z=1e6, prune_z=1e6, event_gate=False),
    )

    c_base = base.decide_declare(rnd, seat, final=False)
    c_fast = fast_bot.decide_declare(rnd, seat, final=False)
    assert c_fast == c_base
    np.testing.assert_allclose(
        fast_bot.last_declare_record["outcome_means"],
        base.last_declare_record["outcome_means"],
        rtol=0,
        atol=1e-12,
    )
    t = fast_bot._fd_totals
    assert t["declare_calls"] == 1
    assert t["evaluated"] == 1
    assert t["stage2_runs"] == 1
    assert t["early_stopped"] == 0
    assert t["unified_errors"] == 0
    assert t["unified_rows"] == t["leaves_scored"]


def test_early_stop_saves_48_worlds_and_preserves_decision():
    rnd, seat, opts = _find_multi_option_state(seed=23)
    target_suit = opts[0][0][0]

    def strong_pref(pos, s):
        # Strong preference for target_suit with small world-dependent noise so SE > 0.
        jitter = (hash(tuple(sorted(pos.hands[s]))) % 17) * 0.001
        return (1.2 if pos.trump_suit == target_suit else -0.4) + jitter

    base = _make_stub_bot(score_fn=strong_pref, with_instance_site=True)
    fast_bot = wrap_with_fast_declare(base, FastDeclareConfig(screen_worlds=16, early_stop_z=2.5, prune_z=3.0))

    c_base = base.decide_declare(rnd, seat, final=False)
    c_fast = fast_bot.decide_declare(rnd, seat, final=False)
    assert c_fast == c_base
    assert fast_bot.last_declare_record["worlds_completed"] == 16
    assert fast_bot.evaluator.rows < base.evaluator.rows
    t = fast_bot._fd_totals
    assert t["early_stopped"] == 1
    assert t["worlds_scored"] == 16
    assert t["worlds_saved"] == 48
    assert t["unified_errors"] == 0
    assert t["unified_rows"] == t["leaves_scored"]


def test_event_gate_skips_irrelevant_mid_deal_and_never_skips_final():
    # Score always favors PASS so the mid-deal evaluation caches a PASS.
    base = _make_stub_bot(score_fn=lambda pos, s: -1.0 if pos.trump_suit else 1.0, with_instance_site=True)
    gated = wrap_with_fast_declare(base, FastDeclareConfig(event_gate=True, refresh_every_cards=4))

    game = Game(random.Random(31))
    rnd = game.start_round()
    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        cards = gated.decide_declare(rnd, seat, final=False)
        if cards:
            rnd.declare(seat, cards)

    t = gated._fd_totals
    assert t["event_skipped"] > 0
    assert t["evaluated"] > 0
    assert t["unified_errors"] == 0

    # Every final=True call with an option must still evaluate (never event-skipped).
    skips_before = t["event_skipped"]
    evals_before = t["evaluated"]
    for seat in range(4):
        _, admitted = gated.declare_gate(rnd, seat, final=True)
        gated.decide_declare(rnd, seat, final=True)
        if admitted:
            assert gated.last_declare_record is not None
    assert t["event_skipped"] == skips_before
    assert t["evaluated"] >= evals_before


def test_duel_arm_config_and_validation_guard():
    assert ARMS == ("early_stop_w16", "early_stop_w16_gated")
    assert arm_config("early_stop_w16").event_gate is False
    assert arm_config("early_stop_w16_gated").event_gate is True
    policy = load_bd64_policy()
    assert policy["release"] == 55
    assert policy["bot_name"].endswith("-ubv-udv")
    assert policy["declare_worlds"] == 64
    assert len(policy["unified_model"]) == 8
    with pytest.raises(ValueError):
        arm_config("unknown_arm")
    with pytest.raises(ValueError):
        _validate({"schema": "wrong"}, "early_stop_w16", 0, 0, {"manifest_sha256": "abc"})
    assert SCHEMA == "bd-declare-speed-paired-duel-v1"
