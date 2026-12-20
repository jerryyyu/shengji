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
from shengji.train import _slots_fast, pv_tree_search as search, unified_slots as us


def _tiny_readout_model(dtype: type[np.float32] | type[np.float64] = np.float32) -> urn.UnifiedReadoutNumpy:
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
    return urn.UnifiedReadoutNumpy(cfg, trunk_w, head_w, readout_w, {"temperature": 1.0}, dtype=dtype)


@pytest.mark.parametrize("dtype", ["float32", "float64"])
def test_layer_norm_preserves_bits_and_read_only_inputs(dtype: str) -> None:
    rng = np.random.default_rng(19)
    x = rng.standard_normal((8, 54, 128)).astype(dtype)
    x[0] = 1
    x.flags.writeable = False
    w, b = rng.standard_normal((2, 128)).astype(dtype)
    w.flags.writeable = b.flags.writeable = False
    for rows in (x, x[:, ::2], x[1], x[1, 0], x[:, :, ::-1], x[:0]):
        mu = rows.mean(-1, keepdims=True)
        var = ((rows - mu) ** 2).mean(-1, keepdims=True)
        expected = (rows - mu) / np.sqrt(var + bn.LAYERNORM_EPS) * w + b
        actual = bn._ln(rows, w, b)
        assert actual.tobytes() == expected.tobytes()
        assert not np.shares_memory(actual, rows)


def test_layer_norm_preserves_promotion_and_broadcasting() -> None:
    rng = np.random.default_rng(58)
    x = rng.standard_normal((1, 193)).astype(np.float32)
    for rows in (x, x.astype(np.float16)):
        w = rng.standard_normal((3, 193))
        b = rng.standard_normal(193)
        centered = rows - rows.mean(-1, keepdims=True)
        var = (centered ** 2).mean(-1, keepdims=True)
        expected = centered / np.sqrt(var + bn.LAYERNORM_EPS) * w + b
        actual = bn._ln(rows, w, b)
        assert actual.dtype == expected.dtype and actual.shape == expected.shape
        assert actual.tobytes() == expected.tobytes()


def test_cwv_math_residual_add_bias_parity() -> None:
    if urn._residual_add_bias is None:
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


def test_readout_non_aliasing_and_near_tie_value_ordering() -> None:
    model = _tiny_readout_model()
    rng = np.random.default_rng(13)
    s_mat = rng.standard_normal((54, 4)).astype(np.float32)
    ctx = rng.standard_normal((8,)).astype(np.float32)
    fused = model.fused_stem((s_mat, ctx))
    # Only the completed fold should round to the serving dtype.
    double = _tiny_readout_model(dtype=np.float64)
    for actual, reference in zip(fused, double.fused_stem((s_mat, ctx)), strict=True):
        assert actual.dtype == np.float32
        np.testing.assert_array_equal(actual, reference.astype(np.float32))
    planes_a = (rng.random((12, 486)) < 0.08).astype(np.uint8)
    scalars_a = rng.standard_normal((12, 12)).astype(np.float32)
    planes_b = (rng.random((12, 486)) < 0.08).astype(np.uint8)
    scalars_b = rng.standard_normal((12, 12)).astype(np.float32)

    # Consecutive leaf_hidden_fused calls must not alias reusable scratch memory.
    h_a = model.leaf_hidden_fused(fused, planes_a, scalars_a)
    h_a_copy = h_a.copy()
    _ = model.leaf_hidden_fused(fused, planes_b, scalars_b)
    np.testing.assert_array_equal(h_a, h_a_copy)

    # Symmetric near-tie probabilities keep exact served float64 reduction ordering.
    support = np.linspace(-4.0, 4.0, 204, dtype=np.float64)
    probs = model.leaf_value_probs_fused(fused, planes_a[:2], scalars_a[:2])
    z = (model.leaf_hidden_fused(fused, planes_a[:2], scalars_a[:2]) @ model._t["value.weight"]
         + model.r["value.bias"]).astype(np.float64)
    z -= z.max(-1, keepdims=True)
    ref_probs = np.exp(z)
    ref_probs /= ref_probs.sum(-1, keepdims=True)
    np.testing.assert_array_equal(probs, ref_probs)
    assert int(np.argmax(probs @ support)) == int(np.argmax(ref_probs @ support))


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


@pytest.mark.parametrize("plies", [0, 34])
def test_incremental_history_tokens_matches_reference(plies: int) -> None:
    from shengji.rl.encode import CARD_INDEX
    from shengji.train.belief_history import _winner_so_far

    rnd = _advance_deal(12345, plies=plies)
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
            expected = np.zeros(bn.N_CARDS, np.float32)
            for code in tp.cards:
                expected[CARD_INDEX[code]] += 1
            np.testing.assert_array_equal(tokens["tok_cards"][idx], expected)
            idx += 1
    assert idx == len(tokens["tok_int"])
    assert tokens["tok_cards"].shape == tokens["tok_att"].shape == (idx, bn.N_CARDS)
    assert not tokens["tok_att"].any()


def test_encode_history_refused_throw_exact_addition_order() -> None:
    model = _tiny_readout_model().trunk
    rnd = _advance_deal(24680, plies=12)
    inp = bn.decision_inputs(rnd, rnd.turn, ())
    inp_att = {k: (v.copy() if isinstance(v, np.ndarray) else v) for k, v in inp.items()}
    inp_att["tok_att"][0, 3] = 1.0
    inp_att["tok_att"][0, 17] = 1.0

    # Reference computation preserving exact left-to-right addition before pos_emb.
    w = model.w
    ti = np.asarray(inp_att["tok_int"], np.int64)
    n_tok = len(ti)
    ce = model._card_table(inp_att)
    seat, pos, trick, lead = ti[:, 0], ti[:, 1], ti[:, 2], ti[:, 3]
    role = (seat - int(inp_att["banker"])) % 4
    f = model.dtype
    meta = np.concatenate([model._eye[4][pos], model._eye[5][lead],
                           np.asarray(inp_att["tok_f"], f), model._eye[4][role]], -1)
    x = (meta @ w["tok_meta.weight"].T + w["tok_meta.bias"] + w["trick_emb.weight"][trick]
         + np.asarray(inp_att["tok_cards"], f) @ ce
         + (np.asarray(inp_att["tok_att"], f) @ ce) @ w["att_proj.weight"].T
         + w["pos_emb.weight"][:n_tok])
    x = x + w["rel_emb.weight"][(seat - int(inp_att["seat"])) % 4]
    causal = np.tril(np.ones((n_tok, n_tok), bool))
    for i in range(int(model.config["enc_layers"])):
        p = f"encoder.layers.{i}."
        x = x + model._mha(p + "self_attn.", bn._ln(x, w[p + "norm1.weight"], w[p + "norm1.bias"]), causal)
        h = bn._ln(x, w[p + "norm2.weight"], w[p + "norm2.bias"])
        h = np.maximum(h @ w[p + "linear1.weight"].T + w[p + "linear1.bias"], 0.0)
        x = x + h @ w[p + "linear2.weight"].T + w[p + "linear2.bias"]
    ref = bn._ln(x, w["enc_norm.weight"], w["enc_norm.bias"])
    np.testing.assert_array_equal(model.encode_history(inp_att), ref)


def test_trusted_single_card_follow_matches_validated_heuristic() -> None:
    rnd = _advance_deal(54321, plies=5)
    assert rnd.trick is not None and len(rnd.trick.plays) == 1
    assert len(rnd.trick.plays[0].cards) == 1
    seat = rnd.turn
    bot = HeuristicBot()
    untrusted = copy.deepcopy(rnd)
    untrusted._trusted_rollout = False
    trusted = copy.deepcopy(rnd)
    trusted._trusted_rollout = True
    assert bot.decide_play(trusted, seat) == bot.decide_play(untrusted, seat)
    assert isinstance(fast.is_active(), bool)


def test_readout_reply_ply_respects_batch_gate_and_memo_accounting(monkeypatch: pytest.MonkeyPatch) -> None:
    class _BudgetStopError(RuntimeError):
        pass

    model = _tiny_readout_model()
    model.package_sha256 = "0" * 64
    call_sizes: list[int] = []
    orig_reply = model.leaf_reply_logits_fused

    def counting_reply(fused: object, planes: np.ndarray, scalars: np.ndarray) -> np.ndarray:
        call_sizes.append(len(planes))
        return orig_reply(fused, planes, scalars)

    monkeypatch.setattr(model, "leaf_reply_logits_fused", counting_reply)

    base = _advance_deal(98765, plies=5)
    assert base.trick is not None and len(base.trick.plays) == 1
    clones = [copy.deepcopy(base) for _ in range(5)]
    seat = base.turn
    # Give each clone a distinct hand so all 5 produce distinct reply keys.
    for i, c in enumerate(clones):
        c.hands[seat] = list(c.hands[seat])
        c.hands[(seat + 1) % 4] = list(c.hands[(seat + 1) % 4])
        if i > 0:
            c.hands[seat][0], c.hands[(seat + 1) % 4][i - 1] = c.hands[(seat + 1) % 4][i - 1], c.hands[seat][0]

    bot = SimpleNamespace(
        batch_size=2,
        unified_reply_model=model,
        unified_reply_rows=0,
        unified_reply_served=0,
        unified_reply_memo=0,
        predict=None,
        evaluator=SimpleNamespace(),
    )
    rng = np.random.default_rng(11)
    fused = model.fused_stem((rng.standard_normal((54, 4)).astype(np.float32),
                              rng.standard_normal((8,)).astype(np.float32)))
    bot.unified_frame = SimpleNamespace(
        fast=True,
        seat=base.trick.leader,
        tricks=len(base.history),
        pos=0,
        reply_memo={},
        fused=lambda _m: fused,
    )

    batches_seen = 0

    def gate() -> None:
        nonlocal batches_seen
        batches_seen += 1
        if batches_seen >= 2:
            raise _BudgetStopError("batch 2 refused")

    def legal_fn(clone: Round, _seat: int, _cache: object) -> tuple[list[list[str]], np.ndarray]:
        return [[clone.hands[seat][0]], [clone.hands[seat][1]]], np.eye(2, 54, dtype=np.float32)

    ply = us.readout_reply_ply(search.greedy_reply_ply)
    stats = {
        "tree_policy_rows": 0, "tree_forced_plays": 0, "tree_value_batches": 0,
        "tree_reply_evaluations": 0, "tree_reply_plays": 0,
        "tree_reply_differs_heuristic": 0, "tree_reply_differs_policy": 0,
    }
    with pytest.raises(_BudgetStopError):
        ply(bot, clones, gate, {}, stats, 2, 1, legal_fn, lambda *_a, **_kw: (np.zeros(0), 0))
    assert call_sizes == [2]
    assert bot.unified_reply_rows == 2
    assert bot.unified_reply_memo == 0


@pytest.mark.parametrize("frame", ["none", "short"])
def test_an_uncovered_reply_falls_back_to_the_bots_own_policy_head(
        monkeypatch: pytest.MonkeyPatch, frame: str) -> None:
    """A ply whose clones the readout does not all cover (no frame, or a frame listing fewer)
    goes whole to the served ply with the bot's own ``predict`` and the caller's own listing:
    the value package's policy head when no separate prior is bound (release 57,
    `test_served_bot_is_release57`), never a package the bot does not bind."""
    own = SimpleNamespace(sha256="f4f4127e" * 8)
    bot = SimpleNamespace(unified_reply_model=SimpleNamespace(), unified_frame=None,
                          unified_reply_served=0, unified_reply_rows=0, predict=own)
    if frame == "short":
        bot.unified_frame = SimpleNamespace(fast=False)
        monkeypatch.setattr(us, "leaf_features_batch", lambda _frame, active: (active[:-1], None, None))
    seen: list[tuple[object, int, object, object]] = []

    def served(b: SimpleNamespace, active: list[object], gate: object, cache: object, stats: object,
               keep: int, version: int, legal_fn: object, values_fn: object, rows_fn: object = None,
               ) -> str:
        seen.append((b.predict, len(active), legal_fn, rows_fn))
        return "served"

    def legal(*_args: object) -> None:
        return None

    clones = [object(), object(), object()]
    assert us.readout_reply_ply(served)(bot, clones, None, {}, {}, 2, 1, legal, None) == "served"
    assert seen == [(own, 3, legal, None)]
    assert bot.predict is own
    assert bot.unified_reply_served == 3 and bot.unified_reply_rows == 0


def test_slots_fast_partial_finished_lookup_and_recycled_id_miss() -> None:
    hit_pos = SimpleNamespace(phase="play", history=[0, 1, 2], trick=SimpleNamespace(plays=[]))
    miss_pos = SimpleNamespace(phase="play", history=[0, 1, 2], trick=SimpleNamespace(plays=[]))
    other_pos = SimpleNamespace(phase="play", history=[0, 1, 2], trick=SimpleNamespace(plays=[]))
    frame = SimpleNamespace(tricks=2, seat=1, finished_values={})
    _slots_fast.record_finished_values(frame, [(hit_pos, 2)], [0.25, 0.75], seat=1)
    # A different object colliding on the same id key must miss, not inherit stale values.
    frame.finished_values[id(other_pos)] = (hit_pos, 9.99)
    bot = SimpleNamespace(unified_value_rows=0, unified_value_memo=0)
    evaluator = SimpleNamespace(unified_bot=bot, positions=0, model_rows=0)
    res = _slots_fast.lookup_finished_values(frame, [hit_pos, miss_pos, other_pos], [1, 2, 1], evaluator=evaluator)
    assert res is not None
    missing, vals = res
    assert missing == [1, 2]
    assert vals[0] == 0.75
    assert (evaluator.positions, evaluator.model_rows, bot.unified_value_rows, bot.unified_value_memo) == (1, 1, 1, 1)
    assert _slots_fast.lookup_finished_values(frame, [other_pos], [1], evaluator=evaluator) is None


@pytest.mark.parametrize("small,large,exact", [(2.0**-40, 256., True), (2.0**-41, 256., False), (1., 257., False)])
def test_wide_follow_cancellation_and_grid_limits(small: float, large: float, exact: bool) -> None:
    from shengji.train import pv_native

    if not pv_native.HAVE_NATIVE:
        pytest.skip("compiled follow ranking unavailable")
    cards = np.array([0, 1, 2, 1, 0, 2, 2, 2, 2, 0, 0, 1], dtype=np.int8)
    replies = search.CompactReplies.from_arrays(cards, np.arange(0, 13, 3, dtype=np.int32), leads=False)
    scoring = search.LazyScoring(replies, search._DenseSlot(), native=True)
    logits = np.zeros(54)
    logits[:3] = (large, -large, small)
    expected = np.argsort(-(replies.multiplicity() @ logits), kind="stable")
    np.testing.assert_array_equal(search._top_replies(scoring, logits, 4), expected)
    assert (scoring.slot.dense is None) == exact


@pytest.mark.parametrize("dtype", [np.float32, np.float64])
def test_first_lead_caches_match_independent_views(dtype, monkeypatch):
    model = _tiny_readout_model(dtype)
    rng = np.random.default_rng(42)
    qs = rng.standard_normal((8, 54, 16)).astype(dtype)
    gs = rng.standard_normal((8, 16)).astype(dtype)
    qs.setflags(write=False)
    gs.setflags(write=False)
    for rows in (slice(None), slice(None, None, -2), slice(0, 1)):
        actual = urn.first_lead_caches(model, qs[rows], gs[rows])
        for (cards, context), q, g in zip(actual, qs[rows], gs[rows], strict=True):
            expected = model.decision_cache(q, g)
            assert cards.tobytes() == expected[0].tobytes()
            assert context.tobytes() == expected[1].tobytes()
    monkeypatch.setattr(model, "decision_cache", lambda q, g: (q, g))
    assert np.shares_memory(urn.first_lead_caches(model, qs, gs)[0][0], qs)
