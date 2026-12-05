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


def test_incumbent_alias_has_equal_outcome_but_different_cards(monkeypatch):
    monkeypatch.setattr(width_panel, "SHARDS", (0,))
    monkeypatch.setattr(width_panel, "SHARD", 1)
    old = dict(actor={"final": True}, candidates=[{"cards": "S2"}, {"cards": "PASS"}],
               choice="S2", values=[0.4, 0.2])
    alt = dict(old, choice="S2 S2", scored_choice="S2", incumbent_admitted=True, incumbent_faulted=False)

    def packet(row):
        return dict(kind="panel", shard=0, model_sha="pin", deals=[dict(seed=23, key="same", rows=[row])])

    report = width_panel.compare([packet(old)], [packet(alt)], "incumbent", model_sha="pin", seed0=23)
    assert report["agreed"] == 0
    assert report["outcome_agreed"] == report["aliases"] == 1
    assert report["mean_positive_w64_regret"] == 0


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

    def packet(side, score=None, observe=None):
        rows = distill_pilot.collect_shard("panel", 0, side, incumbent, model_sha, score=score,
                                           observe_incumbent=observe)
        return json.loads(json.dumps(rows))

    reference = packet(teacher)
    for arm in width_panel.ARMS:
        actual = packet(width_panel.WidthSide(teacher, arm), width_panel.score_for(arm))
        result = width_panel.compare([reference], [actual], arm, model_sha=model_sha,
                                     seed0=distill_pilot.registered_window("panel"))
        assert result["admitted"] > 0
        assert not result["passed"]

    actual_r55 = packet(teacher, width_panel._incumbent_snapshot, width_panel._observe_incumbent)
    report = width_panel.compare([reference], [actual_r55], "incumbent", model_sha=model_sha,
                                 seed0=distill_pilot.registered_window("panel"))
    assert report["incumbent_admitted"] > 0
    assert report["invalid"] == 0
    assert "passed" not in report
    heuristic = width_panel.heuristic_reference([row for deal in reference["deals"] for row in deal["rows"]])
    assert report["admitted"] == heuristic["admitted"]
    assert report["agreed"] != heuristic["agreed"]
