from pathlib import Path
import random

import pytest

from shengji import releases
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.game import Game
from shengji.eval.served_config import process_env

from score_gate import score_position, summarize


def test_gate_pools_copies_and_positions_and_clusters_deals():
    result = summarize(["a", "a", "b"], [(10, 20, 18, .3, .5, .55),
                                         (4, 5, 4, .4, .5, .55),
                                         (8, 15, 14, .5, .6, .65)])
    assert result["improvement"] == pytest.approx(.1)
    assert result["ci95"] == pytest.approx((1 - 14 / 15, 1 - 22 / 25))
    assert result["delta_q_eff"] == pytest.approx(.05 / .6)
    assert result["clears_metric_bars"]
    with pytest.raises(ValueError):
        summarize(["a", "b"], [(1, 2, 1, 1, 1, 1)] * 2)


def test_gate_keeps_forced_copies_and_checks_the_pooled_denominators():
    forced = (8, 0., 0., 1., 1., 1.)
    normal = (2, 4., 3., .4, .5, .6)
    result = summarize(["a", "a", "b"], [forced, normal, normal])
    assert result["r55_loss_per_copy"] == pytest.approx(8 / 12)
    assert result["refreshed_loss_per_copy"] == pytest.approx(6 / 12)
    assert result["ci95"] == pytest.approx((.25, .25))
    with pytest.raises(ValueError, match="undefined in a deal bootstrap resample"):
        summarize(["a", "b"], [forced, normal])
    with pytest.raises(ValueError, match="denominator"):
        summarize(["a", "b"], [(1, 0., 1., .4, .5, .6)] * 2)


def test_served_identity_pair_has_identical_copy_losses_and_agreement(monkeypatch):
    manifest = releases.load(55)
    packages = {}
    for name in ("prod-r52", "rt4-r55", "unified-winner"):
        packages.update(releases.package_paths(manifest, Path.home() / "model-vault" / name))
    if set(packages) != set(manifest["packages"]):
        pytest.skip("requires release 55 packages")
    env = releases.local_env(manifest, packages)
    rnd = Game(random.Random(168)).start_round()
    heuristic = HeuristicBot()
    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        cards = heuristic.decide_declare(rnd, seat)
        if cards:
            rnd.declare(seat, cards)
    rnd.finalize_declare()
    rnd.bury(rnd.banker, heuristic.decide_bury(rnd, rnd.banker))
    with process_env(env):
        baseline, control, candidate = [releases._build(env, False, 168)[1] for _ in range(3)]
        baseline.belief_worlds = False
        n, old, new, base_acc, old_acc, new_acc = score_position(
            rnd, rnd.turn, (), baseline, control, candidate)
        assert n > 0 and old == new > 0
        assert 0 <= base_acc <= 1 and 0 <= old_acc == new_acc <= 1
        monkeypatch.setattr(candidate, "_worlds", lambda *args: ([], 0))
        with pytest.raises(ValueError, match="incomplete"):
            score_position(rnd, rnd.turn, (), baseline, control, candidate)
