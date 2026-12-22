"""Unit and served-bot integration tests for dev.adaptive_refinement."""
from __future__ import annotations

import copy
import time

import numpy as np
import pytest

from dev.adaptive_refinement import (
    AdaptiveRefinementConfig,
    combine_contender_means,
    evaluate_heldout_challengers,
    select_contenders,
    wrap_with_adaptive_refinement,
)
from dev.adaptive_refinement.refinement import ARMS, SCHEMA, arm_config, validate_tape_identity
from shengji.ai.belief_numpy import BeliefNumpy, DIMS, expected_shapes
from shengji.ai.heuristic import HeuristicBot
from shengji.train.pv_search_policy import PVSearchBot, PVSearchConfig
from tests.test_pv_search_serving import _play_state


def test_config_validation_refuses_invalid_bounds():
    AdaptiveRefinementConfig()
    AdaptiveRefinementConfig(lead_confirm_k=32)
    with pytest.raises(ValueError, match="z_trigger"):
        AdaptiveRefinementConfig(z_trigger=-0.1)
    with pytest.raises(ValueError, match="contender_z"):
        AdaptiveRefinementConfig(z_trigger=2.0, contender_z=1.5)
    with pytest.raises(ValueError, match="max_contenders"):
        AdaptiveRefinementConfig(max_contenders=1)
    with pytest.raises(ValueError, match="extra_rounds"):
        AdaptiveRefinementConfig(extra_rounds=-1)
    with pytest.raises(ValueError, match="start_fraction"):
        AdaptiveRefinementConfig(start_fraction=0.8, soft_fraction=0.7)
    with pytest.raises(ValueError, match="lead_confirm_k"):
        AdaptiveRefinementConfig(lead_confirm_k=-1)


def test_select_contenders_distinguishes_resolved_from_unresolved_and_caps():
    rng = np.random.default_rng(7)
    w = 64
    base = rng.normal(0.0, 0.25, size=(w, 1))
    # Clearly resolved: arm 0 beats arm 1 by 0.5 with tiny paired noise -> not triggered.
    resolved = np.column_stack([
        base[:, 0] + 0.50,
        base[:, 0] + rng.normal(0.0, 0.02, w),
        base[:, 0] - 0.30,
    ])
    sel_r = select_contenders(resolved, z_trigger=2.0, contender_z=2.5, max_contenders=4)
    assert not sel_r.triggered
    assert sel_r.leader == 0 and sel_r.runner_up == 1
    assert sel_r.contenders == (0,)

    # Unresolved: arms 0, 1, 2 close within noise; arm 3 far behind; arm 4 also close.
    noise = rng.normal(0.0, 0.12, size=(w, 5))
    unresolved = base + np.column_stack([
        0.02 + noise[:, 0],
        0.015 + noise[:, 1],
        0.01 + noise[:, 2],
        -0.80 + 0.01 * noise[:, 3],
        0.005 + noise[:, 4],
    ])
    sel_u = select_contenders(unresolved, z_trigger=2.0, contender_z=2.5, max_contenders=3)
    assert sel_u.triggered
    assert len(sel_u.contenders) <= 3
    assert 3 not in sel_u.contenders

    # Exact zero-variance tie triggers refinement between lowest two indices.
    tied = np.zeros((16, 4), dtype=np.float64)
    sel_t = select_contenders(tied, z_trigger=2.0, contender_z=2.5, max_contenders=2)
    assert sel_t.triggered
    assert sel_t.contenders == (0, 1)


def test_combine_contender_means_weights_exact_totals_and_clamps_non_contenders():
    base = np.array([
        [0.50, 0.48, 0.45],
        [0.50, 0.48, 0.45],
    ])
    # Extra worlds reveal both contenders 0 and 1 are worse than base arm 2's stale 0.45,
    # with arm 1 beating arm 0 on the combined 6 worlds.
    extra = np.array([
        [0.10, 0.25],
        [0.10, 0.25],
        [0.10, 0.25],
        [0.10, 0.25],
    ])
    combined = combine_contender_means(base, extra, [0, 1])
    assert combined[0] == pytest.approx((1.0 + 0.4) / 6.0)
    assert combined[1] == pytest.approx((0.96 + 1.0) / 6.0)
    # Non-contender arm 2 must be clamped strictly below refined winner arm 1.
    assert combined[2] < combined[1]
    assert int(np.argmax(combined)) == 1


def test_evaluate_heldout_challengers_applies_paired_z_gate():
    rng = np.random.default_rng(13)
    w = 128
    served = rng.normal(0.0, 0.5, size=w)
    # Challenger 0: small noisy positive gain (below 1 SE); Challenger 1: clear +0.08 gain.
    c0 = served + 0.005 + rng.normal(0.0, 0.20, size=w)
    c1 = served + 0.08 + rng.normal(0.0, 0.05, size=w)
    res = evaluate_heldout_challengers(served, np.column_stack([c0, c1]), z_threshold=1.0)
    assert res.winner_pos == 1
    assert res.fresh_worlds == w
    assert res.deltas[1] > res.ses[1]

    # When both fail the z gate, returns None.
    res_none = evaluate_heldout_challengers(served, c0[:, None], z_threshold=2.0)
    assert res_none.winner_pos is None


def _tiny_belief_model():
    cfg = {"d": 16, "heads": 4, "enc_layers": 1, "xattn_layers": 1, "x_hidden": 16, "card_self_attn": True}
    shapes = expected_shapes(cfg, **DIMS)
    weights = {k: np.zeros(shape, dtype=np.float32) for k, shape in shapes.items()}
    return BeliefNumpy(cfg, weights, {"temperature": 1.0})


class _CountingBeliefModel:
    """Thin delegate counting trunk forward calls (``logits`` / ``marginals``)."""

    def __init__(self, inner: BeliefNumpy):
        self._inner = inner
        self.marginals_calls = 0

    def __deepcopy__(self, memo):
        return self

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def marginals(self, inp):
        self.marginals_calls += 1
        return self._inner.marginals(inp)


class _StubEval:
    def __init__(self, score_fn):
        self.score_fn = score_fn
        self.package_sha256 = "0" * 64
        self.calls = 0

    def predict(self, x):
        return np.zeros((len(x), 204), dtype=np.float32)

    def values(self, positions, seats):
        self.calls += 1
        return np.asarray([self.score_fn(pos, seat) for pos, seat in zip(positions, seats, strict=True)], dtype=np.float64)


class _StubPrior:
    def __init__(self, card_scores: dict[str, float] | None = None):
        self.card_scores = card_scores or {}
        self.package_sha256 = "1" * 64

    def predict(self, x):
        return np.zeros((len(x), 54), dtype=np.float32)


def _make_served_bot(score_fn, *, worlds=16, candidates=4, belief_model=None, budget=3.0,
                     exact_lead_endgame=False):
    ev = _StubEval(score_fn)
    prior = _StubPrior()
    cfg = PVSearchConfig(
        checkpoint_sha256="0" * 64,
        worlds=worlds,
        candidates=candidates,
        serving_budget_seconds=budget,
        world_history_legal=True,
        world_history_draw=True,
        exact_lead_endgame=exact_lead_endgame,
    )
    bot = PVSearchBot(
        prior.predict,
        evaluator=ev,
        version=5,
        config=cfg,
        checkpoint="stub.npz",
        seed=42,
    )
    if belief_model is not None:
        bot.belief_worlds = True
        bot.belief_model = belief_model
    # Deterministic flat preferences over legal actions (so tests control exact candidate order).
    bot.scores = lambda rnd, seat, actions, ws: np.tile(
        np.linspace(1.0, 0.0, len(actions), dtype=np.float64), (len(ws), 1)
    )

    def _stub_score_leaves(rnd, seat, actions, ws, check_budget=None, capture=None):
        n_w, n_a = len(ws), len(actions)
        mat = np.zeros((n_w, n_a), dtype=np.float64)
        for wi in range(n_w):
            if check_budget is not None:
                check_budget()
            for ai, act in enumerate(actions):
                mat[wi, ai] = score_fn(wi, act, ws[wi])
        if capture is not None:
            capture[:, :] = mat
        return mat.sum(axis=0), 1

    bot._score_leaves = _stub_score_leaves
    return bot


def _midgame_lead_state():
    rnd = _play_state(seed=7)
    h = HeuristicBot()
    # Advance 2 tricks so hands are midgame (well above 7-card exact cutoff) with history.
    while rnd.phase == "play" and len(rnd.history) < 2:
        rnd.play(rnd.turn, h.decide_play(rnd, rnd.turn))
    assert rnd.phase == "play" and (rnd.trick is None or not rnd.trick.plays)
    return rnd


def test_cached_belief_proposal_uses_zero_extra_trunk_forwards_and_flips_close_decision():
    rnd = _midgame_lead_state()
    seat = rnd.turn
    belief = _CountingBeliefModel(_tiny_belief_model())

    call_idx = [0]
    first_two_actions: list[tuple[str, ...]] = []

    def score_fn(wi, act, world):
        key = tuple(sorted(act))
        if len(first_two_actions) < 2 and key not in first_two_actions:
            first_two_actions.append(key)
        # Base pass (call 0): arm 0 edges arm 1 slightly within paired noise; others clearly worse.
        # Fresh passes (calls >= 1): arm 1 clearly beats arm 0 on every fresh world!
        if key == first_two_actions[0]:
            return 0.51 + (0.20 if wi % 2 == 0 else -0.20) if call_idx[0] == 0 else 0.10
        if len(first_two_actions) > 1 and key == first_two_actions[1]:
            return 0.50 + (-0.20 if wi % 2 == 0 else 0.20) if call_idx[0] == 0 else 0.85
        return -1.0

    bot = _make_served_bot(score_fn, worlds=8, candidates=4, belief_model=belief)
    orig_score = bot._score_leaves

    def tracked_score(r, s, acts, ws, check_budget=None, capture=None):
        res = orig_score(r, s, acts, ws, check_budget=check_budget, capture=capture)
        call_idx[0] += 1
        return res

    bot._score_leaves = tracked_score

    wrapped = wrap_with_adaptive_refinement(
        bot,
        AdaptiveRefinementConfig(z_trigger=2.0, contender_z=2.5, max_contenders=4, extra_rounds=3),
    )
    chosen = wrapped.decide_play(copy.deepcopy(rnd), seat)
    assert tuple(sorted(chosen)) == first_two_actions[1]
    # CRITICAL INVARIANT: belief trunk forward ran ONCE for W=8 base + 24 fresh worlds!
    assert belief.marginals_calls == 1
    totals = wrapped._ref_totals
    assert totals["decisions"] == 1
    assert totals["applied"] == 1
    assert totals["triggered"] == 1
    assert totals["winner_changed"] == 1
    assert totals["extra_worlds"] == 24
    assert totals["cached_proposal_draws"] == 3
    assert totals["fallback_world_draws"] == 0
    assert totals["fallbacks"] == 0
    assert totals["errors"] == 0


def test_resolved_decision_draws_zero_extra_worlds_and_matches_base_release():
    rnd = _midgame_lead_state()
    seat = rnd.turn
    belief_base = _CountingBeliefModel(_tiny_belief_model())
    belief_wrap = _CountingBeliefModel(_tiny_belief_model())

    seen_first: list[tuple[str, ...]] = []

    def score_fn(wi, act, world):
        key = tuple(sorted(act))
        if not seen_first:
            seen_first.append(key)
        return 1.5 if key == seen_first[0] else -0.5

    base_bot = _make_served_bot(score_fn, worlds=8, candidates=4, belief_model=belief_base)
    cand_bot = wrap_with_adaptive_refinement(
        _make_served_bot(score_fn, worlds=8, candidates=4, belief_model=belief_wrap),
        AdaptiveRefinementConfig(z_trigger=2.0, extra_rounds=3),
    )
    a_base = base_bot.decide_play(copy.deepcopy(rnd), seat)
    a_cand = cand_bot.decide_play(copy.deepcopy(rnd), seat)
    assert sorted(a_base) == sorted(a_cand)
    assert belief_wrap.marginals_calls == 1
    assert cand_bot._ref_totals["triggered"] == 0
    assert cand_bot._ref_totals["extra_worlds"] == 0
    assert cand_bot._ref_totals["cached_proposal_draws"] == 0


def test_soft_deadline_anytime_rollback_produces_zero_fallbacks(monkeypatch):
    rnd = _midgame_lead_state()
    seat = rnd.turn
    belief = _CountingBeliefModel(_tiny_belief_model())

    now = [100.0]
    monkeypatch.setattr("dev.adaptive_refinement.bot.time.perf_counter", lambda: now[0])

    # Exact tie on base pass triggers refinement; advance clock past soft_fraction (0.75 * 3.0 = 2.25s)
    # right after the 1st fresh chunk completes, while staying under the 3.0s hard budget.
    bot = _make_served_bot(lambda wi, act, w: 0.0, worlds=8, candidates=4, belief_model=belief, budget=3.0)
    wrapped = wrap_with_adaptive_refinement(
        bot,
        AdaptiveRefinementConfig(z_trigger=2.0, extra_rounds=3, start_fraction=0.45, soft_fraction=0.75),
    )
    orig_draw = wrapped._draw_cached_belief_worlds
    draw_calls = [0]

    def expire_on_second_draw(r, s, cb):
        draw_calls[0] += 1
        if draw_calls[0] >= 2:
            now[0] = 102.5  # elapsed 2.5s >= 2.25s soft deadline, < 3.0s hard deadline
            cb()
        return orig_draw(r, s, cb)

    wrapped._draw_cached_belief_worlds = expire_on_second_draw
    action = wrapped.decide_play(copy.deepcopy(rnd), seat)
    assert action
    totals = wrapped._ref_totals
    assert totals["fallbacks"] == 0
    assert totals["soft_stops"] == 1
    assert totals["extra_worlds"] == 8  # kept the 1 completed chunk cleanly!
    assert belief.marginals_calls == 1


def test_exact_stage_is_skipped_and_untouched():
    rnd = _play_state(seed=9)
    h = HeuristicBot()
    while rnd.phase == "play" and len(rnd.hands[rnd.turn]) > 4:
        rnd.play(rnd.turn, h.decide_play(rnd, rnd.turn))
    assert rnd.phase == "play" and len(rnd.hands[rnd.turn]) <= 4
    seat = rnd.turn
    belief = _CountingBeliefModel(_tiny_belief_model())
    bot = _make_served_bot(
        lambda wi, act, w: 0.0, worlds=4, candidates=4, belief_model=belief, exact_lead_endgame=True
    )
    # Mark exact skip directly as the served bot does for exact-eligible endgames.
    bot._leaf_greedy_exact_skipped = True
    wrapped = wrap_with_adaptive_refinement(bot, AdaptiveRefinementConfig(extra_rounds=3))
    action = wrapped.decide_play(copy.deepcopy(rnd), seat)
    assert action
    assert wrapped._ref_totals["extra_worlds"] == 0
    assert wrapped._ref_totals["fallbacks"] == 0


def test_arm2_heldout_lcc32_draws_independent_confirmation_worlds_via_cached_proposal():
    """Lead confirmation draws an independent confirmation batch through the cached
    root proposal AFTER incumbent and challengers are fixed: zero extra trunk
    forwards, and zero world-ID overlap with base, refinement, or screen worlds."""
    rnd = _midgame_lead_state()
    seat = rnd.turn
    belief = _CountingBeliefModel(_tiny_belief_model())

    legal = _make_served_bot(lambda *a: 0.0, worlds=4, candidates=4)._legal(
        rnd, seat, [HeuristicBot().decide_play(rnd, seat)]
    )
    assert len(legal.actions) >= 6
    target_key = tuple(sorted(legal.actions[5]))

    def score_fn(wi, act, world):
        key = tuple(sorted(act))
        if key == target_key:
            return 1.25 + (0.01 if wi % 2 == 0 else -0.01)
        return 0.0

    bot = _make_served_bot(score_fn, worlds=8, candidates=4, belief_model=belief)
    wrapped = wrap_with_adaptive_refinement(
        bot,
        AdaptiveRefinementConfig(
            z_trigger=2.0,
            extra_rounds=3,
            lead_confirm_k=32,
            lead_screen_worlds=8,
            lead_max_challengers=2,
            lead_confirm_rounds=2,
            lead_confirm_z=1.0,
        ),
    )

    # Record exact world object IDs scored at every stage in call order:
    # 0 = base W=8 pass, 1..3 = Arm 1 contender refinement (3x8=24 worlds),
    # 4 = LCC32 challenger screen (8 worlds from base), 5 = LCC32 confirmation (2x8=16 fresh worlds).
    stage_world_ids: list[set[int]] = []
    orig_score_leaves = wrapped._score_leaves

    def recording_score_leaves(r, s, acts, ws, check_budget=None, capture=None):
        stage_world_ids.append({id(w) for w in ws})
        return orig_score_leaves(r, s, acts, ws, check_budget=check_budget, capture=capture)

    wrapped._score_leaves = recording_score_leaves

    chosen = wrapped.decide_play(copy.deepcopy(rnd), seat)
    assert tuple(sorted(chosen)) == target_key
    # Still ONLY ONE belief trunk forward across base + Arm 1 (3x8) + Arm 2 confirmation (2x8).
    assert belief.marginals_calls == 1
    assert len(stage_world_ids) == 6
    base_ids = stage_world_ids[0]
    refine_ids = stage_world_ids[1] | stage_world_ids[2] | stage_world_ids[3]
    screen_ids = stage_world_ids[4]
    confirm_ids = stage_world_ids[5]
    assert len(confirm_ids) == 16
    assert confirm_ids.isdisjoint(base_ids)
    assert confirm_ids.isdisjoint(refine_ids)
    assert confirm_ids.isdisjoint(screen_ids)

    totals = wrapped._ref_totals
    assert totals["lead_confirm_attempted"] == 1
    assert totals["lead_confirm_applied"] == 1
    assert totals["lead_confirm_independent_worlds"] == 16
    assert totals["cached_proposal_draws"] == 5  # 3 refinement + 2 independent confirm draws
    assert totals["fallbacks"] == 0


def test_deepcopy_wrapped_play_bot_isolates_totals():
    rnd = _midgame_lead_state()
    seat = rnd.turn
    belief = _CountingBeliefModel(_tiny_belief_model())
    base = _make_served_bot(lambda wi, act, w: 0.0, worlds=4, candidates=4, belief_model=belief)
    # Simulate an instance-bound decide_play (as installed by unified_slots).
    import types
    base_play = type(base).decide_play
    base.decide_play = types.MethodType(base_play, base)

    wrapped = wrap_with_adaptive_refinement(base, AdaptiveRefinementConfig(extra_rounds=1))
    clone = copy.deepcopy(wrapped)
    clone.decide_play(copy.deepcopy(rnd), seat)
    assert clone._ref_totals["decisions"] == 1
    assert wrapped._ref_totals is None


def test_duel_arm_config_and_validation_guards():
    assert ARMS == ("contender_w256", "contender_w256_lcc32")
    assert SCHEMA == "adaptive-refinement-paired-duel-v2"
    c1 = arm_config("contender_w256")
    c2 = arm_config("contender_w256_lcc32")
    assert c1.lead_confirm_k == 0 and c1.extra_rounds == 3
    assert c2.lead_confirm_k == 32 and c2.extra_rounds == 3
    with pytest.raises(ValueError, match="unknown arm"):
        arm_config("bogus")

    policy = {"manifest_sha256": "f" * 64}
    bad_row = {"schema": "wrong", "arm": "contender_w256", "seed": 1, "seed0": 1, "release_sha256": "f" * 64}
    with pytest.raises(ValueError, match="wrong adaptive-refinement tape identity"):
        validate_tape_identity(bad_row, "contender_w256", 1, seed0=1, policy=policy)


def test_combined_arm_reader_requires_completed_lead_confirmation_batch(monkeypatch):
    """Producer-to-reader exercise gate: a completed rejection passes, while no-challenger
    and abandoned confirmation calls fail even when lead_confirm_attempted > 0."""
    from dev.adaptive_refinement import refinement_duel
    from shengji.train.seed_clearance import key_for_seed

    rnd = _midgame_lead_state()
    seat = rnd.turn
    legal = _make_served_bot(lambda *a: 0.0, worlds=4, candidates=4)._legal(
        rnd, seat, [HeuristicBot().decide_play(rnd, seat)]
    )
    assert len(legal.actions) >= 6
    target_key = tuple(sorted(legal.actions[5]))

    cfg = AdaptiveRefinementConfig(
        z_trigger=2.0,
        extra_rounds=1,
        lead_confirm_k=32,
        lead_screen_worlds=4,
        lead_max_challengers=2,
        lead_confirm_rounds=1,
        lead_confirm_z=2.0,
    )

    policy = {"manifest_sha256": "f" * 64}
    seed = 500_000

    def _tape_row(totals):
        cand = {k: int(totals.get(k, 0)) for k in refinement_duel._TELEMETRY}
        mirrors = [
            {
                "mirror": m,
                "deal_key": key_for_seed(seed),
                "play_cap": refinement_duel.PLAY_CAP,
                "ex_levels": 0.0,
                "plays": ([("ex", "search", 64, 0, 0.1)] if m == 0 else []) + [("def", "search", 64, 0, 0.1)],
            }
            for m in (0, 1)
        ]
        return {
            "schema": SCHEMA,
            "arm": "contender_w256_lcc32",
            "seed": seed,
            "seed0": seed,
            "release_sha256": policy["manifest_sha256"],
            "mirrors": mirrors,
            "faults": [],
            "candidate": cand,
        }

    monkeypatch.setattr(refinement_duel, "_validate_mirrors", lambda _s, _s0, ms, *, policy, faults: ms)

    # Case 1: Completed confirmation rejection (screen picks challenger, confirmation rejects it).
    stage_calls = [0]

    def reject_score(wi, act, _world):
        if tuple(sorted(act)) == target_key:
            # Stage 1 = base, Stage 2 = Arm 1 refine, Stage 3 = screen (+1.0), Stage 4 = confirm (-1.0).
            return 1.0 if stage_calls[0] <= 3 else -1.0
        return 0.0

    bot_rej = wrap_with_adaptive_refinement(
        _make_served_bot(reject_score, worlds=4, candidates=4, belief_model=_CountingBeliefModel(_tiny_belief_model())),
        cfg,
    )
    orig_sl = bot_rej._score_leaves

    def track_sl(*a, **kw):
        stage_calls[0] += 1
        return orig_sl(*a, **kw)

    bot_rej._score_leaves = track_sl
    bot_rej.decide_play(copy.deepcopy(rnd), seat)
    assert bot_rej._lead_confirm["lead_confirm_status"] == "rejected"
    assert bot_rej._ref_totals["lead_confirm_attempted"] == 1
    assert bot_rej._ref_totals["lead_confirm_completed"] == 1
    assert bot_rej._ref_totals["lead_confirm_applied"] == 0
    summary = refinement_duel.summarize([_tape_row(bot_rej._ref_totals)], "contender_w256_lcc32", seed, deals=1, policy=policy)
    assert summary["telemetry"]["lead_confirm_completed"] == 1

    # Case 2: No-challenger only (screen finds no positive challenger -> attempted=1, completed=0).
    bot_none = wrap_with_adaptive_refinement(
        _make_served_bot(lambda wi, act, _w: 0.0, worlds=4, candidates=4, belief_model=_CountingBeliefModel(_tiny_belief_model())),
        cfg,
    )
    bot_none.decide_play(copy.deepcopy(rnd), seat)
    assert bot_none._lead_confirm["lead_confirm_status"] == "no_challenger"
    assert bot_none._ref_totals["lead_confirm_attempted"] == 1
    assert bot_none._ref_totals["lead_confirm_completed"] == 0
    with pytest.raises(ValueError, match="did not complete a held-out lead confirmation batch"):
        refinement_duel.summarize([_tape_row(bot_none._ref_totals)], "contender_w256_lcc32", seed, deals=1, policy=policy)

    # Case 3: Crash inside confirmation stage records a fault (errors=1), refused by _validate.
    bot_ab = wrap_with_adaptive_refinement(
        _make_served_bot(
            lambda wi, act, _w: 1.0 if tuple(sorted(act)) == target_key else 0.0,
            worlds=4, candidates=4, belief_model=_CountingBeliefModel(_tiny_belief_model()),
        ),
        cfg,
    )
    orig_draw = bot_ab._draw_cached_belief_worlds
    draw_n = [0]

    def fail_on_confirm_draw(r, s, cb):
        draw_n[0] += 1
        if draw_n[0] >= 2:  # 1st draw is Arm 1 refinement, 2nd draw is LCC32 confirmation
            raise RuntimeError("injected confirm abandon")
        return orig_draw(r, s, cb)

    bot_ab._draw_cached_belief_worlds = fail_on_confirm_draw
    bot_ab.decide_play(copy.deepcopy(rnd), seat)
    assert bot_ab._lead_confirm["lead_confirm_status"] == "abandoned"
    assert bot_ab._lead_confirm["lead_confirm_abandon_reason"] == "error"
    assert bot_ab._ref_totals["lead_confirm_attempted"] == 1
    assert bot_ab._ref_totals["lead_confirm_completed"] == 0
    assert bot_ab._ref_totals["errors"] == 1
    assert bot_ab._ref_totals["soft_stops"] == 0
    with pytest.raises(ValueError, match="invalid adaptive-refinement telemetry or fault evidence"):
        refinement_duel.summarize([_tape_row(bot_ab._ref_totals)], "contender_w256_lcc32", seed, deals=1, policy=policy)

    # Case 4: Soft-deadline abandonment stays a soft stop (errors=0), passes _validate,
    # and is only refused by the exercise gate when no deal completes confirmation.
    base_soft = _make_served_bot(
        lambda wi, act, _w: 1.0 if tuple(sorted(act)) == target_key else 0.0,
        worlds=4, candidates=4, belief_model=_CountingBeliefModel(_tiny_belief_model()),
    )
    base_soft.serving_budget_seconds = 10.0
    bot_soft = wrap_with_adaptive_refinement(base_soft, cfg)
    orig_soft_draw = bot_soft._draw_cached_belief_worlds
    real_clock = time.perf_counter
    clock_offset = [0.0]
    soft_draw_n = [0]
    monkeypatch.setattr("dev.adaptive_refinement.bot.time.perf_counter", lambda: real_clock() + clock_offset[0])

    def expire_on_confirm_draw(r, s, cb):
        soft_draw_n[0] += 1
        if soft_draw_n[0] >= 2:
            clock_offset[0] = 9.0
            cb()
        return orig_soft_draw(r, s, cb)

    bot_soft._draw_cached_belief_worlds = expire_on_confirm_draw
    bot_soft.decide_play(copy.deepcopy(rnd), seat)
    assert bot_soft._lead_confirm["lead_confirm_status"] == "abandoned"
    assert bot_soft._lead_confirm["lead_confirm_abandon_reason"] == "soft_budget"
    assert bot_soft._ref_totals["lead_confirm_attempted"] == 1
    assert bot_soft._ref_totals["lead_confirm_completed"] == 0
    assert bot_soft._ref_totals["errors"] == 0
    assert bot_soft._ref_totals["soft_stops"] == 1
    row_soft = _tape_row(bot_soft._ref_totals)
    refinement_duel._validate(row_soft, "contender_w256_lcc32", seed, seed0=seed, policy=policy)
    with pytest.raises(ValueError, match="did not complete a held-out lead confirmation batch"):
        refinement_duel.summarize([row_soft], "contender_w256_lcc32", seed, deals=1, policy=policy)


def _synthetic_reader_row(
    seed: int,
    seed0: int,
    *,
    arm: str = "contender_w256",
    policy: dict[str, str],
    ex_levels: float = 1.0,
    play_cap: int | None = None,
    deal_key: str | None = None,
    telemetry: dict[str, int] | None = None,
) -> dict:
    from dev.adaptive_refinement import refinement_duel
    from shengji.train.seed_clearance import key_for_seed

    dk = key_for_seed(seed) if deal_key is None else deal_key
    cap = refinement_duel.PLAY_CAP if play_cap is None else play_cap
    cand = dict.fromkeys(refinement_duel._TELEMETRY, 0)
    cand.update(decisions=2, applied=2, triggered=1, extra_worlds=64)
    if telemetry:
        cand.update(telemetry)
    mirrors = [
        {
            "mirror": m,
            "deal_key": dk,
            "play_cap": cap,
            "ex_levels": ex_levels,
            "plays": [("ex", "search", 64, 0, 0.1), ("def", "search", 64, 0, 0.1)],
        }
        for m in (0, 1)
    ]
    return {
        "schema": SCHEMA,
        "arm": arm,
        "seed": seed,
        "seed0": seed0,
        "release_sha256": policy["manifest_sha256"],
        "mirrors": mirrors,
        "faults": [],
        "candidate": cand,
    }


def test_reader_refuses_faults_exercise_gaps_arm_leak_and_bad_mirrors(monkeypatch):
    from dev.adaptive_refinement import refinement_duel

    assert refinement_duel.BASELINE_RELEASE == 57
    with pytest.raises(TypeError, match="PVSearchBot"):
        wrap_with_adaptive_refinement(HeuristicBot())

    monkeypatch.setattr(refinement_duel, "_validate_mirrors", lambda _s, _s0, ms, *, policy, faults: ms)
    policy = {"manifest_sha256": "e" * 64}
    seed0 = 600_000

    # Fault ceiling: errors > 0 and fallbacks > 0 are each refused.
    for fault in ({"errors": 1}, {"fallbacks": 1}):
        row = _synthetic_reader_row(seed0, seed0, policy=policy, telemetry=fault)
        with pytest.raises(ValueError, match="invalid adaptive-refinement telemetry or fault evidence"):
            refinement_duel.summarize([row], "contender_w256", seed0, deals=1, policy=policy)

    # Exercise refusal when applied, triggered, or extra_worlds is zero.
    for gap in ({"applied": 0, "triggered": 0}, {"triggered": 0}, {"extra_worlds": 0}):
        row = _synthetic_reader_row(seed0, seed0, policy=policy, telemetry=gap)
        with pytest.raises(ValueError, match="did not exercise its required contender refinement stage"):
            refinement_duel.summarize([row], "contender_w256", seed0, deals=1, policy=policy)

    # contender_w256 refuses any nonzero lead-confirm count.
    for leak in (
        {"lead_confirm_attempted": 1},
        {"lead_confirm_attempted": 1, "lead_confirm_completed": 1},
        {"lead_confirm_attempted": 1, "lead_confirm_completed": 1, "lead_confirm_applied": 1},
    ):
        row = _synthetic_reader_row(seed0, seed0, arm="contender_w256", policy=policy, telemetry=leak)
        with pytest.raises(ValueError, match="invalid adaptive-refinement telemetry or fault evidence"):
            refinement_duel.summarize([row], "contender_w256", seed0, deals=1, policy=policy)

    # Wrong deal_key and wrong play_cap are each refused.
    bad_deal = _synthetic_reader_row(seed0, seed0, policy=policy, deal_key="deck:" + "0" * 64)
    with pytest.raises(ValueError, match="deal differs from the reserved generator"):
        refinement_duel.summarize([bad_deal], "contender_w256", seed0, deals=1, policy=policy)
    bad_cap = _synthetic_reader_row(seed0, seed0, policy=policy, play_cap=120)
    with pytest.raises(ValueError, match="wrong play cap"):
        refinement_duel.summarize([bad_cap], "contender_w256", seed0, deals=1, policy=policy)


def test_reader_cli_sha_mismatch_and_dev_pass_gating(monkeypatch, tmp_path, capsys):
    import hashlib
    import json

    from dev.adaptive_refinement import refinement_duel

    monkeypatch.setattr(refinement_duel, "_validate_mirrors", lambda _s, _s0, ms, *, policy, faults: ms)
    policy = refinement_duel.load_policy()
    seed0 = 700_000
    rows = [_synthetic_reader_row(seed0 + i, seed0, policy=policy, ex_levels=1.0) for i in range(2)]

    # Partial deals (< DEALS) leave dev_pass as None; exact DEALS evaluates bool.
    partial = refinement_duel.summarize(rows[:1], "contender_w256", seed0, deals=1, policy=policy)
    assert partial["dev_pass"] is None
    monkeypatch.setattr(refinement_duel, "DEALS", 2)
    full = refinement_duel.summarize(rows, "contender_w256", seed0, deals=2, policy=policy)
    assert full["dev_pass"] is True

    # CLI read refuses a tape SHA-256 mismatch and succeeds on the exact SHA-256.
    tape = tmp_path / "tape.jsonl"
    raw = "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows).encode()
    tape.write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    monkeypatch.setattr(refinement_duel.matched, "reservation", lambda _w, _r: (seed0, 2))

    with pytest.raises(ValueError, match="duel tape SHA-256 differs"):
        refinement_duel.main([
            "read", "--arm", "contender_w256", "--window", "dummy-win",
            "--tape", str(tape), "--tape-sha256", "0" * 64,
        ])

    assert refinement_duel.main([
        "read", "--arm", "contender_w256", "--window", "dummy-win",
        "--tape", str(tape), "--tape-sha256", digest,
    ]) == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["deals"] == 2 and parsed["dev_pass"] is True
