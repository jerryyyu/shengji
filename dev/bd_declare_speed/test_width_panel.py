import json
import os
from pathlib import Path

import pytest

from . import distill_pilot, width_panel


def test_width_metrics_keep_actor_identity_and_separate_adaptive_work(monkeypatch):
    monkeypatch.setattr(width_panel, "SHARDS", (0,))
    monkeypatch.setattr(width_panel, "SHARD", 1)
    monkeypatch.setattr(width_panel, "MIN_CALLS", 2)
    actor = {"final": False}
    candidates = [{"cards": "PASS"}, {"cards": "S2"}]
    old = dict(actor=actor, candidates=candidates, choice="S2", values=[0.120, 0.126])

    def packet(rows):
        return dict(kind="panel", shard=0, model_sha="pin",
                    deals=[dict(seed=23, key="same", rows=rows)])

    ref = packet([old, old])
    early = dict(old, choice="PASS", completed=16, scored_positions=32, seconds=0.02)
    late = dict(old, completed=64, scored_positions=80, seconds=0.04)
    report = width_panel.compare([ref], [packet([early, late])], "two_stage", model_sha="pin", seed0=23)
    heuristic = width_panel.heuristic_reference([old, dict(old, choice="PASS")])
    assert heuristic["agreement"] == 0.50
    assert heuristic["mean_positive_w64_regret"] == pytest.approx(0.003)
    assert report["passed"]
    assert report["agreed"] == 1
    assert report["mean_positive_w64_regret"] == pytest.approx(0.003)
    assert report["early_stop_share"] == 0.50 and report["continued_positions_saved"] == 48
    with pytest.raises(ValueError, match="actor ballot"):
        width_panel.compare([ref], [packet([early, dict(late, actor={"final": True})])],
                            "two_stage", model_sha="pin", seed0=23)


@pytest.mark.skipif("S208_FIXTURE_ROOT" not in os.environ, reason="requires pinned local RT5/R55 packages")
def test_real_panel_replays_full_width_and_all_three_candidates(monkeypatch):
    from shengji import releases
    from shengji.engine import fast
    from dev.s175.screen_duel import duel

    assert fast.activate()
    root = Path(os.environ["S208_FIXTURE_ROOT"])
    packages = root / "merged-676c155e/guest/models"
    teacher = width_panel._bd64_baseline([packages], root / "mini-wide.VlR5Xh/local-pair.json")
    manifest = releases.load(55)
    incumbent = duel.Side(releases.local_env(manifest, releases.package_paths(manifest, packages)))
    model_sha = teacher.make(0).unified_value_model.package_sha256
    monkeypatch.setattr(width_panel, "SHARDS", (0,))
    monkeypatch.setattr(width_panel, "SHARD", 4)
    monkeypatch.setattr(distill_pilot, "SHARD", 4)

    def packet(side, score=None):
        rows = distill_pilot.collect_shard("panel", 0, side, incumbent, model_sha, score=score)
        return json.loads(json.dumps(rows))

    reference = packet(teacher)
    for arm in width_panel.ARMS:
        actual = packet(width_panel.WidthSide(teacher, arm), width_panel.score_for(arm))
        result = width_panel.compare([reference], [actual], arm, model_sha=model_sha,
                                     seed0=distill_pilot.registered_window("panel"))
        assert result["admitted"] > 0
        assert not result["passed"]


def test_hybrid_matches_width_and_student_endpoints(monkeypatch):
    from types import SimpleNamespace

    import numpy as np

    from . import hybrid_panel

    monkeypatch.setattr(width_panel, "SHARDS", (0,))
    monkeypatch.setattr(width_panel, "SHARD", 1)
    monkeypatch.setattr(hybrid_panel, "ballot_features", lambda _trunk, actor, _ballot: actor["scores"])
    ballot = [{"cards": "PASS"}, {"cards": "S2"}]
    easy = dict(actor={"final": False, "scores": [[0, 0.0], [1, 0.05]]},
                candidates=ballot, choice="S2", values=[0.10, 0.15])
    hard = dict(easy, actor={"final": False, "scores": [[1, 0.0], [0, 0.0]]})

    singleton = dict(actor={"final": True}, candidates=[ballot[0]], choice="PASS", values=[0.10])

    def packet(rows):
        return dict(kind="panel", shard=0, model_sha="pin",
                    deals=[dict(seed=23, key="same", rows=rows)])

    head = SimpleNamespace(predict=np.asarray)
    sweep = hybrid_panel.HybridSweep(None, head, student_fly_p99=0.025, width_fly_scale=2.0)
    result = width_panel.compare(
        [packet([easy, hard, singleton])],
        [packet([dict(easy, choice="PASS", seconds=0.04), dict(hard, seconds=0.02),
                 dict(singleton, seconds=0.20)])],
        "w16", model_sha="pin", seed0=23, hybrid=sweep,
    )
    frontier = result["hybrid"]["frontier"]
    assert frontier[0]["escalated"] == 0 and frontier[0]["agreement"] == pytest.approx(2 / 3)
    assert frontier[0]["projected_fly_p99_seconds"] == pytest.approx(0.025)
    assert frontier[1]["escalated"] == 1 and frontier[1]["agreement"] == 1.0
    assert frontier[1]["mean_positive_w64_regret"] == 0
    assert frontier[1]["projected_fly_p99_seconds"] == pytest.approx(0.065)
    assert frontier[-1]["escalated"] == 2
    assert frontier[-1]["projected_fly_p99_seconds"] == pytest.approx(0.105)
    assert sweep.rows[-1] == dict(seed=23, row_index=2, phase="final", candidates=1, margin=None,
                                  student_index=0, width_index=0, w64_index=0, student_regret=0,
                                  width_regret=0, width_seconds=0.20)
    assert frontier[-1]["agreement"] == result["agreement"]
    assert frontier[-1]["mean_positive_w64_regret"] == result["mean_positive_w64_regret"]
