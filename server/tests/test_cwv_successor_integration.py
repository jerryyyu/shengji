"""Witness bounded reuse in real shortlist → evaluator → MC wiring."""
from __future__ import annotations

import pytest

from scripts.cwv_prepared_lead_probe import ScoreTrace
from shengji.ai import cwv_policy
from shengji.ai.cwv_policy import CompleteWorldEvaluator
from shengji.harvest.legal import enumerate_legal
from shengji.rl.value_model import ValueModelConfig, ValueNetwork
from shengji.train.cwv_shortlist import CWVShortlistBot, CWVShortlistConfig
from tests.test_cwv_static_public import _state_after
from tests.game_state_helpers import round_signature


@pytest.mark.parametrize("architecture,encoding", [
    ("mlp", "reference"), ("mlp", "mlp-static"), ("transformer", "reference")])
def test_real_decision_reuses_work_but_keeps_cross_world_batches(architecture, encoding, monkeypatch):
    import torch

    monkeypatch.setenv("SHENGJI_REQUIRE_VOIDS", "1")
    torch.manual_seed(29)
    model = ValueNetwork(ValueModelConfig(
        architecture=architecture, width=16, feedforward_width=32,
        history_layers=1, attention_heads=1))
    rnd = _state_after(73, 40)
    original = round_signature(rnd)
    legal_count = len(enumerate_legal(rnd, rnd.turn, cap=None).actions)
    assert 17 < legal_count < 300 and legal_count % 17 != 0
    calls = {"finish": 0, "encode": 0}
    finish = cwv_policy.finish_current_trick
    encoder_name = ("tensors_from_round_static" if encoding == "mlp-static"
                    else "tensors_from_round")
    encoder = getattr(cwv_policy, encoder_name)

    def count_finish(leaf, policy=None):
        calls["finish"] += 1
        return finish(leaf, policy)

    def count_encode(leaf, seat):
        calls["encode"] += 1
        return encoder(leaf, seat)

    monkeypatch.setattr(cwv_policy, "finish_current_trick", count_finish)
    monkeypatch.setattr(cwv_policy, encoder_name, count_encode)
    config = CWVShortlistConfig(worlds=3, selection_worlds=2, batch_size=17)
    runs = []
    for reuse in (False, True):
        calls.update(finish=0, encode=0)
        evaluator = CompleteWorldEvaluator(None, model=model, encoding=encoding, max_batch=13)
        trace = ScoreTrace(evaluator)
        bot = CWVShortlistBot(trace, seed=13, config=config, reuse_successors=reuse)
        bot.REPORT_FOLD_WORLDS = 30
        played = bot.decide_play(rnd, rnd.turn)
        runs.append((bot, played, trace, evaluator, dict(calls)))
        assert round_signature(rnd) == original
    (a, played_a, trace_a, evaluator_a, counts_a), (b, played_b, trace_b, evaluator_b, counts_b) = runs
    assert played_a == played_b and a.rng.getstate() == b.rng.getstate()
    assert trace_a.digest.hexdigest() == trace_b.digest.hexdigest()
    assert trace_a.batches == trace_b.batches
    assert evaluator_a.forward_calls == evaluator_b.forward_calls
    assert evaluator_a.model_rows == evaluator_b.model_rows == legal_count * 3
    assert a.shortlist_counts == b.shortlist_counts
    # Cache telemetry is not a policy change. Every other deterministic
    # shortlist field, including means and sampler counters, stays identical.
    clean = lambda value: {k: v for k, v in value.items()
                           if k not in ("wall_seconds", "successor_reuse")}
    assert clean(a.last_shortlist) == clean(b.last_shortlist)
    receipt = b.last_shortlist["successor_reuse"]
    assert counts_a == {"finish": legal_count * 3, "encode": legal_count * 3}
    assert 0 < counts_b["finish"] < counts_a["finish"]
    assert 0 < counts_b["encode"] < counts_a["encode"]
    assert receipt["root_actions"] == legal_count * 3
    assert receipt["leaf_completions"] == counts_b["finish"]
    assert receipt["leaf_hits"] == legal_count * 3 - counts_b["finish"]
    assert receipt["tensor_completions"] == counts_b["encode"]
    assert receipt["tensor_hits"] == legal_count * 3 - counts_b["encode"]
    assert 0 < receipt["peak_entries"] <= 128
    assert 0 < receipt["peak_tensor_entries"] <= 128


def test_uniform_cannot_silently_accept_reuse():
    with pytest.raises(ValueError, match="^successor reuse requires the learned shortlist$"):
        CWVShortlistBot(None, config=CWVShortlistConfig(uniform=True), reuse_successors=True)
