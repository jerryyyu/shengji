"""Parity and integration tests for opt-in PyTorch/MPS first-lead projection."""
from __future__ import annotations

import random
from types import SimpleNamespace

import numpy as np
import pytest
import torch

from shengji.ai import belief_numpy as bn, unified_mps, unified_numpy as un, unified_readout_numpy as urn
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.game import Game
from shengji.engine.round import Round
from shengji.train import unified_slots as us


def _tiny_model(*, smolgen_dim: int = 0) -> urn.UnifiedReadoutNumpy:
    rng = np.random.default_rng(17 + smolgen_dim)
    trunk_cfg: dict[str, object] = {
        "d": 16, "heads": 2, "enc_layers": 1, "xattn_layers": 2,
        "x_hidden": 16, "card_self_attn": True,
    }
    if smolgen_dim:
        trunk_cfg["smolgen_dim"] = smolgen_dim
    cfg = {
        "trunk": trunk_cfg,
        "heads": {"policy_hidden": 16, "q_hidden": 16},
        "readout": {"dp": 4, "dc": 8, "width": 16, "hidden": 32, "blocks": 1},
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
    model = urn.UnifiedReadoutNumpy(cfg, trunk_w, head_w, readout_w, {"temperature": 1.0})
    model.package_sha256 = "a" * 64
    return model


def _first_lead_rounds(count: int) -> list[Round]:
    bot = HeuristicBot()
    out: list[Round] = []
    for seed in range(count):
        game = Game(random.Random(3000 + seed))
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
        out.append(rnd)
    return out


@pytest.mark.parametrize("smolgen_dim", [0, 8])
@pytest.mark.parametrize(
    "device",
    ["cpu", pytest.param("mps", marks=pytest.mark.skipif(not torch.backends.mps.is_available(), reason="no MPS"))],
)
def test_mps_first_lead_projector_matches_numpy_reference(smolgen_dim: int, device: str) -> None:
    model = _tiny_model(smolgen_dim=smolgen_dim)
    rounds = _first_lead_rounds(6)
    inputs = [bn.decision_inputs(r, r.banker, ()) for r in rounds]
    ref_q, ref_g = model.first_lead_card_states(inputs)

    projector = unified_mps.MPSFirstLeadProjector(model, device=device, batch_size=4)
    got_q, got_g = projector.project_inputs(inputs)
    assert got_q.dtype == np.float32
    assert got_g.dtype == np.float32
    np.testing.assert_allclose(got_q, ref_q, atol=1e-5, rtol=0.0)
    np.testing.assert_allclose(got_g, ref_g, atol=1e-5, rtol=0.0)


def test_mps_first_lead_projector_rejects_history_and_bad_batch() -> None:
    model = _tiny_model()
    with pytest.raises(un.UnifiedNumpyError, match="batch_size"):
        unified_mps.MPSFirstLeadProjector(model, device="cpu", batch_size=0)
    projector = unified_mps.MPSFirstLeadProjector(model, device="cpu", batch_size=4)
    with pytest.raises(un.UnifiedNumpyError, match="at least one input"):
        projector.project_inputs([])
    rnd = _first_lead_rounds(1)[0]
    bot = HeuristicBot()
    rnd.play(rnd.turn, bot.decide_play(rnd, rnd.turn))
    with pytest.raises(un.UnifiedNumpyError, match="play history"):
        projector.project_inputs([bn.decision_inputs(rnd, rnd.turn, ())])


def test_site_values_uses_first_lead_project_and_batch_size() -> None:
    model = _tiny_model(smolgen_dim=8)
    bot = HeuristicBot()
    leaves: list[Round] = []
    for rnd in _first_lead_rounds(5):
        for _ in range(4):
            rnd.play(rnd.turn, bot.decide_play(rnd, rnd.turn))
        leaves.append(rnd)
    seats = [int(leaf.banker) for leaf in leaves]
    support = np.linspace(-4.0, 4.0, 204, dtype=np.float64)
    fake_bot = SimpleNamespace(unified_value_model=model, unified_fast=False)
    evaluator = SimpleNamespace(unified_bot=fake_bot, unified_model=model, support=support, positions=0, model_rows=0)

    site_ref: dict[str, object] = {"site": "bury", "frames": {}, "trunk": 0, "rows": 0, "error": None}
    ref_vals = us.site_values(evaluator, leaves, seats, site_ref)

    projector = unified_mps.MPSFirstLeadProjector(model, device="cpu", batch_size=5)
    seen_batches: list[int] = []

    def spy_project(inps: list[dict[str, np.ndarray]]) -> tuple[np.ndarray, np.ndarray]:
        seen_batches.append(len(inps))
        return projector.project_inputs(inps)

    site_fast: dict[str, object] = {
        "site": "bury", "frames": {}, "trunk": 0, "rows": 0, "error": None,
        "first_lead_project": spy_project,
        "first_lead_batch_size": 5,
    }
    fast_vals = us.site_values(evaluator, leaves, seats, site_fast)
    assert seen_batches == [5]
    assert site_fast["trunk"] == 5
    np.testing.assert_allclose(fast_vals, ref_vals, atol=1e-5, rtol=0.0)
