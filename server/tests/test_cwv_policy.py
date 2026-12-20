"""Witnesses for the complete-world value evaluator and its world/afterstate helpers.

Every test carries its mutation: the assertion that would go RED if the
guarded behaviour were dropped is exercised against an explicit mutant, so a
GREEN here means the check discriminates rather than merely passes.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import numpy as np
import pytest

from shengji.ai import cwv_policy
from shengji.ai.cwv_policy import (
    CWVCheckpointMismatch,
    CWVError,
    CompleteWorldEvaluator,
    afterstate_encoder_identity,
    load_cwv_checkpoint,
    verify_checkpoint_identity,
)
from shengji.ai.mcbot import MCBot
from shengji.ai.memory import Memory
from shengji.rl.value_afterstate import apply_action, category_signed_level
from shengji.rl.value_checkpoint import save_checkpoint
from shengji.rl.value_inference import predict_round
from shengji.rl.value_model import ValueModelConfig, ValueNetwork
from game_state_helpers import state_after as _state_after


def _load_script(name: str):
    path = Path(__file__).parents[1] / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("explicit_none", [False, True])
def test_score_preserves_legacy_score_many_signature_without_cache(explicit_none):
    """The opt-in cache must not add kwargs to an uncached override."""
    positions = [object(), object()]
    expected = np.array([0.25, -0.5])
    calls = []

    class LegacyEvaluator(CompleteWorldEvaluator):
        def score_many(self, rows, seats):
            calls.append((rows, seats))
            return expected

    evaluator = object.__new__(LegacyEvaluator)
    kwargs = {"tensor_cache": None} if explicit_none else {}
    assert evaluator.score(positions, 2, **kwargs) is expected
    assert len(calls) == 1
    assert calls[0][0] is positions
    assert calls[0][1] == [2, 2]


def test_score_forwards_explicit_tensor_cache_without_replacing_it():
    positions = [object(), object()]
    cache = object()
    expected = np.array([0.25, -0.5])
    calls = []

    class CacheAwareEvaluator(CompleteWorldEvaluator):
        def score_many(self, rows, seats, *, tensor_cache):
            calls.append((rows, seats, tensor_cache))
            return expected

    evaluator = object.__new__(CacheAwareEvaluator)
    assert evaluator.score(positions, 3, tensor_cache=cache) is expected
    assert len(calls) == 1
    assert calls[0][0] is positions
    assert calls[0][1] == [3, 3]
    assert calls[0][2] is cache


@pytest.fixture(scope="module")
def checkpoint(tmp_path_factory, cwv_gru_checkpoint_factory) -> str:
    """An isolated consumer copy of the session's tiny GRU checkpoint."""
    out = tmp_path_factory.mktemp("cwv") / "tiny.pt"
    return cwv_gru_checkpoint_factory(
        out, _load_script("cwv_dev_checkpoint").build_dev_checkpoint)


def _state_where(seed: int, predicate, *, start: int = 0, limit: int = 100):
    for plies in range(start, limit):
        rnd = _state_after(seed, plies)
        if rnd.phase == "play" and predicate(rnd):
            return rnd
    raise AssertionError("no state satisfied the predicate")


def _root_play(position, seat: int) -> list[str]:
    """The cards ``seat`` played in the position's newest trick."""
    if position.trick is not None:
        for play in position.trick.plays:
            if play.seat == seat:
                return list(play.cards)
    for play in position.history[-1].plays:
        if play.seat == seat:
            return list(play.cards)
    raise AssertionError("root seat has not played in the newest trick")


# ------------------------------------------------------------ 1. evaluator

def test_batched_scores_equal_per_position_api_and_terminals_bypass_model(checkpoint):
    model, _meta, _sha = load_cwv_checkpoint(checkpoint)
    rnd = _state_where(3, lambda r: len(MCBot(seed=0)._candidates(r, r.turn)) >= 3,
                       start=6)
    seat = rnd.turn
    candidates = MCBot(seed=0)._candidates(rnd, seat)[:3]
    positions = [apply_action(rnd, seat, cand)[0] for cand in candidates]
    terminal = _state_after(5, 100)
    assert terminal.phase == "round_end"
    positions.append(terminal)

    for max_batch in (4096, 2):          # one forward, and forced chunking
        evaluator = CompleteWorldEvaluator(checkpoint, max_batch=max_batch)
        batched = evaluator.score(positions, seat)
        single = [predict_round(model, p, seat).expected_signed_level
                  for p in positions]
        assert batched.shape == (4,)
        assert np.allclose(batched, single, atol=1e-6), (batched, single)
    assert evaluator.forward_calls == 2 and evaluator.terminal_rows == 1

    # RED when the perspective is taken from the wrong seat: the same
    # positions scored for the opponent's seat are different numbers, and the
    # exact terminal value flips its sign.
    other = (seat + 1) % 4
    flipped = evaluator.score(positions, other)
    assert not np.allclose(flipped[:3], batched[:3])
    assert flipped[3] == pytest.approx(-batched[3])
    assert batched[3] == category_signed_level(
        __import__("shengji.rl.value_afterstate", fromlist=["x"])
        .signed_level_category(terminal.attacker_points, terminal.is_attacker(seat)))

    # Terminal positions bypass the model exactly: a model that refuses to run
    # scores a terminal, and is what RED looks like for any other position.
    class MustNotRun:
        def __call__(self, *args, **kwargs):
            raise AssertionError("terminal evaluation called the model")

    guarded = CompleteWorldEvaluator(None, model=MustNotRun())
    assert guarded.score([terminal], seat)[0] == batched[3]
    with pytest.raises(AssertionError, match="called the model"):
        guarded.score([positions[0]], seat)


def test_mlp_architecture_receives_a_history_free_batch_with_identical_scores():
    """The training build's ``mlp`` ignores history; the evaluator must not
    pay for the padded sequence, and the fixed-size tensors must be intact."""
    import torch
    from types import SimpleNamespace
    from shengji.rl.value_afterstate import (PERSPECTIVE_DIM, PUBLIC_DIM, WORLD_RECEIVERS,
                                             tensors_from_round)
    from shengji.rl.encode import N_CARDS

    class HistoryFree(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.config = SimpleNamespace(architecture="mlp")
            self.head = torch.nn.Linear(PUBLIC_DIM + WORLD_RECEIVERS * N_CARDS + PERSPECTIVE_DIM,
                                        204)
            self.history_lengths = []

        def forward(self, public, history, mask, world, perspective):
            self.history_lengths.append(int(history.shape[1]))
            assert mask.dtype == torch.bool and bool(torch.all(mask.any(dim=1)))
            return self.head(torch.cat((public, world.flatten(start_dim=1), perspective), dim=1))

    torch.manual_seed(3)
    model = HistoryFree()
    rnd = _state_after(23, 30)
    seat = rnd.turn
    candidates = MCBot(seed=0)._candidates(rnd, seat)[:3]
    positions = [apply_action(rnd, seat, cand)[0] for cand in candidates]
    evaluator = CompleteWorldEvaluator(None, model=model)
    scores = evaluator.score(positions, seat)
    assert model.history_lengths == [1], "the mlp path sends a one-row history"
    rows = [tensors_from_round(p, seat) for p in positions]
    full = [predict_tensors_reference(model, row) for row in rows]
    assert np.allclose(scores, full, atol=1e-6)
    # RED when the history-free path corrupts the fixed-size tensors: the
    # sequence path (full history) must give the same numbers.
    model.config.architecture = "gru"
    assert np.allclose(evaluator.score(positions, seat), scores, atol=1e-6)
    assert model.history_lengths[-1] > 1


def predict_tensors_reference(model, row):
    """#214's predict_tensors on one row (full padded history)."""
    from shengji.rl.value_inference import predict_tensors
    return predict_tensors(model, [row])[0].expected_signed_level


def test_encoder_identity_is_the_published_recipe():
    import hashlib
    from shengji.rl.value_afterstate import AFTERSTATE_SCHEMA

    identity = afterstate_encoder_identity()
    assert identity["identity_schema"] == "shengji-cwv-encoder-identity-v1"
    assert set(identity["source_sha256s"]) == {
        "value_afterstate", "encode", "douzero_micro", "memory", "cards",
        "combos", "round", "rebuild", "teacher_v1", "public_history"}
    payload = "|".join(
        ["shengji-cwv-encoder-identity-v1", AFTERSTATE_SCHEMA]
        + [f"{name}:{sha}" for name, sha in sorted(identity["source_sha256s"].items())])
    assert identity["implementation_sha256"] == hashlib.sha256(payload.encode("ascii")).hexdigest()
    # memory.py and encode.py are hashed at their PINNED pre-change digests
    # (PUBLISHED_SOURCE_SHA256, 2026-09-19); every other source is the live file
    for name, path in cwv_policy.AFTERSTATE_SOURCE_PATHS.items():
        expected = cwv_policy.PUBLISHED_SOURCE_SHA256.get(name, cwv_policy.file_sha256(path))
        assert identity["source_sha256s"][name] == expected
    assert cwv_policy.PUBLISHED_SOURCE_SHA256["memory"] != cwv_policy.file_sha256(
        cwv_policy.AFTERSTATE_SOURCE_PATHS["memory"]), "the pin is live: memory.py has moved"
    assert cwv_policy.local_encoder_identity()["implementation_sha256"] == \
        identity["implementation_sha256"]
    # a declaration carrying drifted sources is refused and the file is named
    drifted = {"encoder": {**identity, "implementation_sha256": "f" * 64,
                           "source_sha256s": {**identity["source_sha256s"], "memory": "0" * 64}}}
    with pytest.raises(CWVCheckpointMismatch, match="drifted sources: memory"):
        verify_checkpoint_identity(drifted)


# ------------------------------------------------------------- 2. sampler

def test_world_sampling_is_productions_canonicalised_sampler():
    rnd = _state_after(11, 9)
    seat = rnd.turn
    prod = MCBot(seed=21)
    bot = MCBot(seed=21)
    mem_p = Memory(rnd, seat, own_kitty=True)
    mem_b = Memory(rnd, seat, own_kitty=True)
    expected, raw = [], []
    while len(expected) < 6:
        sampled = prod._sample_hands(rnd, seat, mem_p)
        if sampled is None:
            continue
        hands, buried = sampled
        raw.append(hands)
        expected.append((prod._complete_determinized_hands(
            rnd, seat, hands, buried=buried), sorted(buried)))
    got, attempts = cwv_policy.sample_worlds(bot, rnd, seat, 6, mem=mem_b)
    assert got == expected and attempts >= 6
    assert bot.accepted_worlds == prod.accepted_worlds

    # RED when the canonicalisation is skipped: the raw sampler hands are
    # multisets in incidental order, so an uncanonicalised world differs.
    assert any(hand != sorted(hand) for hands in raw for hand in hands.values())

    class Uncanonical(MCBot):
        def _complete_determinized_hands(self, rnd_, seat_, sampled, *, buried):
            return [list(rnd_.hands[s]) if s == seat_ else list(sampled[s])
                    for s in range(4)]
    mutated, _ = cwv_policy.sample_worlds(Uncanonical(seed=21), rnd, seat, 6,
                                          mem=Memory(rnd, seat, own_kitty=True))
    assert mutated != expected


# ---------------------------------------------------------- 3. finish trick

def _check_finish_trick(positions, root, seat, finish: bool):
    for position in positions:
        if position.phase == "round_end":
            continue
        if finish:
            assert len(position.history) == len(root.history) + 1, \
                "the root's trick must be resolved -- and only that trick"
            assert position.trick.plays == [], "no play beyond the current trick"
            assert _root_play(position, seat)
        elif len(root.trick.plays) == 3:
            assert len(position.history) == len(root.history) + 1
            assert position.trick.plays == []
        else:
            assert len(position.history) == len(root.history)
            assert len(position.trick.plays) == len(root.trick.plays) + 1
            assert position.trick.plays[-1].seat == seat


@pytest.mark.parametrize("finish", [True, False])
def test_finish_trick_finishes_exactly_the_current_trick(finish, monkeypatch):
    lead_state = _state_where(
        13, lambda r: not r.trick.plays and len(MCBot(seed=0)._candidates(r, r.turn)) >= 2,
        start=4)
    follow_state = _state_where(
        13, lambda r: len(r.trick.plays) == 2
        and len(MCBot(seed=0)._candidates(r, r.turn)) >= 2, start=4)
    for root in (lead_state, follow_state):
        seat = root.turn
        sampler = MCBot(seed=2)
        candidates = sampler._candidates(root, seat)
        worlds, _ = cwv_policy.sample_worlds(sampler, root, seat, 3)
        before = [list(h) for h in root.hands]
        positions = cwv_policy.positions_from_candidates(
            root, seat, candidates, worlds, finish_trick=finish)
        assert len(positions) == len(worlds) * len(candidates)
        _check_finish_trick(positions, root, seat, finish)
        assert [list(h) for h in root.hands] == before, "the root is never mutated"

    if finish:
        # RED when it plays an extra trick: a mutant finisher that keeps going
        # past the resolved trick leaves plays in the next trick, which the
        # check refuses.
        original = cwv_policy.finish_current_trick

        def one_play_too_many(clone, policy=None):
            original(clone, policy)
            if clone.phase == "play":
                s = clone.turn
                clone.play(s, cwv_policy.default_finisher().decide_play(clone, s))
        monkeypatch.setattr(cwv_policy, "finish_current_trick", one_play_too_many)
        sampler = MCBot(seed=2)
        seat = lead_state.turn
        worlds, _ = cwv_policy.sample_worlds(sampler, lead_state, seat, 3)
        mutated = cwv_policy.positions_from_candidates(
            lead_state, seat, sampler._candidates(lead_state, seat), worlds, finish_trick=True)
        with pytest.raises(AssertionError):
            _check_finish_trick(mutated, lead_state, seat, True)


def test_a_torch_checkpoint_is_not_served(checkpoint):
    with pytest.raises(CWVError, match="NumPy packages"):
        cwv_policy.shared_evaluator(checkpoint)


# ------------------------------------------------------------ 4. identity gate

def test_foreign_or_mismatched_checkpoint_is_refused(tmp_path, monkeypatch):
    config = ValueModelConfig(architecture="gru", width=8, history_layers=1,
                              attention_heads=2, feedforward_width=16)
    identity = afterstate_encoder_identity()
    foreign = tmp_path / "foreign.pt"
    save_checkpoint(foreign, ValueNetwork(config), metadata={"best_epoch": 1})
    with pytest.raises(CWVCheckpointMismatch, match="no afterstate encoder identity"):
        load_cwv_checkpoint(foreign)

    drifted = tmp_path / "drifted.pt"
    save_checkpoint(drifted, ValueNetwork(config), metadata={
        "encoder": {"implementation_sha256": "0" * 64}})
    with pytest.raises(CWVCheckpointMismatch, match="matches neither"):
        load_cwv_checkpoint(drifted)

    # every accepted declaration form
    for meta in ({"encoder": {"implementation_sha256": identity["implementation_sha256"]}},
                 {"encoder_identity": identity["source_sha256s"]["value_afterstate"]},
                 {"afterstate_encoder": identity["implementation_sha256"]}):
        assert verify_checkpoint_identity(meta) in (
            identity["implementation_sha256"],
            identity["source_sha256s"]["value_afterstate"])

    # RED when the check is skipped: with the gate disabled the foreign
    # checkpoint loads, so the gate is the only thing refusing it.
    monkeypatch.setattr(cwv_policy, "verify_checkpoint_identity",
                        lambda metadata, **kw: "skipped")
    skipped = tmp_path / "skipped.pt"
    save_checkpoint(skipped, ValueNetwork(config), metadata={"best_epoch": 1})
    model, metadata, sha = load_cwv_checkpoint(skipped)
    assert metadata == {"best_epoch": 1} and len(sha) == 64




# The training worktree and the archived checkpoint are named by the environment (no
# machine-specific defaults; #688). SHENGJI_CWV_REAL_CKPT is honoured for older invocations.
TRAIN_WORKTREE = os.environ.get("SHENGJI_CWV_TRAIN_WORKTREE") or ""
REAL_CHECKPOINT = os.environ.get("SHENGJI_TEST_CWV_CKPT") or os.environ.get("SHENGJI_CWV_REAL_CKPT") or ""


@pytest.mark.integration
@pytest.mark.skipif(
    not (REAL_CHECKPOINT and os.path.exists(REAL_CHECKPOINT) and TRAIN_WORKTREE
         and os.path.exists(os.path.join(TRAIN_WORKTREE, "shengji", "rl", "value_model.py"))),
    reason="needs the real mlp checkpoint and the training worktree's value_model.py")
def test_integration_real_mlp_checkpoint_scores_through_the_evaluator(monkeypatch):
    """The unmerged training build's value_model.py (mlp arch) is loaded
    TEST-ONLY and swapped into value_checkpoint; production code untouched."""
    import importlib.util
    from shengji.rl import value_checkpoint

    spec = importlib.util.spec_from_file_location(
        "shengji.rl._train_value_model",
        os.path.join(TRAIN_WORKTREE, "shengji", "rl", "value_model.py"))
    train_model = importlib.util.module_from_spec(spec)
    import sys
    monkeypatch.setitem(sys.modules, spec.name, train_model)   # dataclasses resolve it
    spec.loader.exec_module(train_model)
    monkeypatch.setattr(value_checkpoint, "ValueModelConfig", train_model.ValueModelConfig)
    monkeypatch.setattr(value_checkpoint, "ValueNetwork", train_model.ValueNetwork)
    monkeypatch.setattr(value_checkpoint, "model_state_sha256", train_model.model_state_sha256)
    cwv_policy._cached_checkpoint.cache_clear()
    try:
        _model, metadata, _sha = load_cwv_checkpoint(REAL_CHECKPOINT)
        assert metadata["arch"] == "mlp" and metadata["sees_hidden_hands"] is True
        evaluator = CompleteWorldEvaluator(REAL_CHECKPOINT)
        rnd = _state_after(29, 12)
        seat = rnd.turn
        candidates = MCBot(seed=0)._candidates(rnd, seat)[:3]
        positions = [apply_action(rnd, seat, cand)[0] for cand in candidates]
        positions.append(_state_after(29, 100))
        scores = evaluator.score(positions, seat)
        assert scores.shape == (4,) and np.all(np.isfinite(scores))
        assert -101.5 <= scores[:3].min() and scores[:3].max() <= 101.5
    finally:
        cwv_policy._cached_checkpoint.cache_clear()
