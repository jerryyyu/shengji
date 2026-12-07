"""Exact parity and guard tests for bitwise-identical serving/search fast paths."""
from __future__ import annotations

import copy
import random
from types import SimpleNamespace

import numpy as np
import pytest

from shengji.ai import belief_numpy as bn, unified_numpy as un, unified_readout_numpy as urn
from shengji.ai.heuristic import HeuristicBot
from shengji.engine import fast
from shengji.engine.game import Game
from shengji.engine.round import Round
from shengji.train import _slots_fast, pv_exact_deep


def _tiny_readout_model() -> urn.UnifiedReadoutNumpy:
    rng = np.random.default_rng(42)
    trunk_cfg = {
        "d": 16, "heads": 2, "enc_layers": 1, "xattn_layers": 1,
        "x_hidden": 16, "card_self_attn": True,
    }
    readout_cfg = {"dp": 4, "dc": 8, "width": 16, "hidden": 32, "blocks": 2}
    cfg = {
        "trunk": trunk_cfg,
        "heads": {"policy_hidden": 16, "q_hidden": 16},
        "readout": readout_cfg,
    }
    trunk_w = {
        k: (rng.standard_normal(s) * 0.1).astype(np.float32)
        for k, s in bn.expected_shapes(trunk_cfg, **bn.DIMS).items()
    }
    head_w = {
        k: (rng.standard_normal(s) * 0.1).astype(np.float32)
        for k, s in un.head_shapes(cfg).items()
    }
    readout_w = {
        k: (rng.standard_normal(s) * 0.1).astype(np.float32)
        for k, s in urn.readout_shapes(cfg).items()
    }
    return urn.UnifiedReadoutNumpy(cfg, trunk_w, head_w, readout_w, {"temperature": 1.0})


def test_cwv_math_residual_and_softmax_expected_parity() -> None:
    if urn._residual_add_bias is None or urn._softmax_expected is None:
        pytest.skip("compiled _cwv_math extension unavailable")
    rng = np.random.default_rng(7)
    h_ref = rng.standard_normal((19, 32)).astype(np.float32)
    u = rng.standard_normal((19, 32)).astype(np.float32)
    bias = rng.standard_normal((32,)).astype(np.float32)
    h_fast = h_ref.copy()
    h_ref += u
    h_ref += bias
    urn._residual_add_bias(h_fast, u, bias)
    np.testing.assert_array_equal(h_fast, h_ref)

    with pytest.raises(ValueError, match="residual_add_bias"):
        urn._residual_add_bias(h_fast, u, bias[:16])

    logits = (rng.standard_normal((23, 204)) * 20.0).astype(np.float32)
    v_bias = rng.standard_normal((204,)).astype(np.float32)
    support = np.linspace(-4.0, 4.0, 204, dtype=np.float64)
    z = (logits + v_bias).astype(np.float64)
    z -= z.max(-1, keepdims=True)
    probs = np.exp(z)
    probs /= probs.sum(-1, keepdims=True)
    np.testing.assert_allclose(
        urn._softmax_expected(logits, v_bias, support),
        probs @ support,
        atol=1e-13,
        rtol=0.0,
    )

    with pytest.raises(ValueError, match="softmax_expected_value"):
        urn._softmax_expected(logits, v_bias[:10], support)


def test_readout_expected_fused_grouped_and_non_aliasing() -> None:
    model = _tiny_readout_model()
    rng = np.random.default_rng(13)
    s_mat = rng.standard_normal((54, 4)).astype(np.float32)
    ctx = rng.standard_normal((8,)).astype(np.float32)
    fused = model.fused_stem((s_mat, ctx))
    planes_a = (rng.random((12, 486)) < 0.08).astype(np.uint8)
    scalars_a = rng.standard_normal((12, 12)).astype(np.float32)
    planes_b = (rng.random((12, 486)) < 0.08).astype(np.uint8)
    scalars_b = rng.standard_normal((12, 12)).astype(np.float32)
    support = np.linspace(-4.0, 4.0, 204, dtype=np.float64)

    # Consecutive leaf_hidden_fused calls must not alias reusable scratch memory.
    h_a = model.leaf_hidden_fused(fused, planes_a, scalars_a)
    h_a_copy = h_a.copy()
    _ = model.leaf_hidden_fused(fused, planes_b, scalars_b)
    np.testing.assert_array_equal(h_a, h_a_copy)

    np.testing.assert_allclose(
        model.leaf_value_expected_fused(fused, planes_a, scalars_a, support=support),
        model.leaf_value_probs_fused(fused, planes_a, scalars_a) @ support,
        atol=1e-13,
        rtol=0.0,
    )
    caches = [(s_mat, ctx), (s_mat * 0.5, ctx * 0.5)]
    np.testing.assert_allclose(
        model.leaf_value_expected_grouped(caches, (planes_a, scalars_a), support=support, group_sizes=[5, 7]),
        model.leaf_value_probs_grouped(caches, planes_a, scalars_a, group_sizes=[5, 7]) @ support,
        atol=1e-6,
        rtol=0.0,
    )


def _advance_deal(seed: int, plies: int) -> Round:
    bot = HeuristicBot()
    game = Game(random.Random(seed))
    rnd = game.start_round()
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
    for _ in range(plies):
        if rnd.phase != "play":
            break
        seat = rnd.turn
        rnd.play(seat, bot.decide_play(rnd, seat))
    return rnd


def test_incremental_history_tokens_matches_reference() -> None:
    from shengji.train.belief_history import _winner_so_far

    rnd = _advance_deal(12345, plies=34)
    tokens = bn.history_tokens(rnd)
    tricks = list(rnd.history) + ([rnd.trick] if rnd.trick is not None and rnd.trick.plays else [])
    idx = 0
    for trick in tricks:
        for pos, tp in enumerate(trick.plays):
            before = type(trick)(leader=trick.leader, plays=list(trick.plays[:pos]))
            after = type(trick)(leader=trick.leader, plays=list(trick.plays[:pos + 1]))
            prev_w = _winner_so_far(before, rnd.ordering) if pos else None
            now_w = _winner_so_far(after, rnd.ordering)
            row_f = tokens["tok_f"][idx]
            assert bool(row_f[4]) == (pos > 0 and now_w == tp.seat)
            if prev_w is not None:
                assert bool(row_f[5]) == ((prev_w - tp.seat) % 4 == 2)
                assert bool(row_f[6]) == ((prev_w - tp.seat) % 2 == 1)
            idx += 1
    assert idx == len(tokens["tok_int"])


def test_trusted_rollout_non_throw_lead_matches_pure_round_play() -> None:
    rnd = _advance_deal(54321, plies=4)
    assert rnd.trick is not None and not rnd.trick.plays
    seat = rnd.turn
    hand = rnd.hands[seat]
    single = [hand[0]]
    pair = next(([c, c] for c in hand if hand.count(c) >= 2), None)
    cases = [single] + ([pair] if pair is not None else [])
    pure_play = fast._PURE_PLAY if fast.is_active() and hasattr(fast, "_PURE_PLAY") else Round.play
    for action in cases:
        a = copy.deepcopy(rnd)
        b = copy.deepcopy(rnd)
        a._trusted_rollout = True
        b._trusted_rollout = True
        a.play(seat, list(action))
        pure_play(b, seat, list(action))
        assert a.hands == b.hands
        assert a.turn == b.turn
        assert a.trick.running_points == b.trick.running_points
        assert a.trick.incumbent == b.trick.incumbent
        assert [(p.seat, p.cards) for p in a.trick.plays] == [(p.seat, p.cards) for p in b.trick.plays]


def test_exact_deep_play_key_deduplicates_interchangeable_leads(monkeypatch: pytest.MonkeyPatch) -> None:
    rnd = _advance_deal(77777, plies=76)
    while rnd.phase == "play" and (rnd.trick.plays or max(len(h) for h in rnd.hands) > 5):
        rnd.play(rnd.turn, HeuristicBot().decide_play(rnd, rnd.turn))
    if rnd.phase != "play" or rnd.trick.plays:
        pytest.skip("seed did not land on a <=5-card lead")
    seat = rnd.turn
    actions = [[c] for c in rnd.hands[seat][:3]]
    world = ([list(h) for h in rnd.hands], list(rnd.buried))

    def lead_only(world_root: Round, s: int, _h: object, _b: object, act: list[str], _wi: int) -> Round:
        child = copy.deepcopy(world_root)
        child.play(s, list(act))
        return child

    orig_play_key = pv_exact_deep.CompactWorldSession.play_key
    monkeypatch.setattr(pv_exact_deep.CompactWorldSession, "play_key", lambda _self, _r, _c: None)
    ref_means, _ = pv_exact_deep.exact_root_means(
        rnd, seat, actions, [world], lead_only, None, max_hand_cards=5, max_nodes=200_000, level=True,
    )
    monkeypatch.setattr(pv_exact_deep.CompactWorldSession, "play_key", orig_play_key)
    dedup_means, _ = pv_exact_deep.exact_root_means(
        rnd, seat, actions, [world], lead_only, None, max_hand_cards=5, max_nodes=200_000, level=True,
    )
    np.testing.assert_allclose(dedup_means, ref_means, atol=0.0, rtol=0.0)


def test_slots_fast_prescore_and_partial_finished_lookup() -> None:
    model = _tiny_readout_model()
    rng = np.random.default_rng(99)
    s_mat = rng.standard_normal((54, 4)).astype(np.float32)
    ctx = rng.standard_normal((8,)).astype(np.float32)
    fused = model.fused_stem((s_mat, ctx))
    frame = SimpleNamespace(
        reply_memo={},
        fused=lambda _m: fused,
        tricks=2,
        seat=1,
        finished_values={},
    )
    planes = (rng.random((6, 486)) < 0.08).astype(np.uint8)
    scalars = rng.standard_normal((6, 12)).astype(np.float32)
    keys = [b"k0", b"k1", b"k0", b"k2", b"k1", b"k3"]
    new_count = _slots_fast.prescore_reply_ply(
        frame, model, [0, 1, 2, 3, 4, 5], features=(planes, scalars, keys),
    )
    assert new_count == 4
    assert set(frame.reply_memo) == {b"k0", b"k1", b"k2", b"k3"}
    assert _slots_fast.prescore_reply_ply(
        frame, model, [0, 2, 5], features=(planes, scalars, keys),
    ) == 0

    hit_pos = SimpleNamespace(phase="play", history=[0, 1, 2], trick=SimpleNamespace(plays=[]))
    miss_pos = SimpleNamespace(phase="play", history=[0, 1, 2], trick=SimpleNamespace(plays=[]))
    frame.finished_values[id(hit_pos)] = 0.75
    bot = SimpleNamespace(unified_value_rows=0, unified_value_memo=0)
    evaluator = SimpleNamespace(unified_bot=bot, positions=0, model_rows=0)
    res = _slots_fast.lookup_finished_values(frame, [hit_pos, miss_pos], [1, 2], evaluator=evaluator)
    assert res is not None
    missing, vals = res
    assert missing == [1]
    assert vals[0] == 0.75
    assert (evaluator.positions, evaluator.model_rows, bot.unified_value_rows, bot.unified_value_memo) == (1, 1, 1, 1)
