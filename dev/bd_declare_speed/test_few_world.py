import json
import os
from pathlib import Path
import random

import numpy as np
import pytest

from shengji.engine.round import Round

from . import distill_pilot, distill_student, few_world
from .distill_teacher import actor_view


class RecordingTrunk:
    package_sha256 = "fixture"

    def __init__(self):
        self.batches = []

    def first_lead_card_states(self, inputs):
        self.batches.append(inputs)
        assert all(len(row["tok_int"]) == 0 for row in inputs)
        q = np.asarray([row["row_card"][:, :2] for row in inputs])
        g = np.asarray([[row["seat"], row["seat"]] for row in inputs], dtype=np.float32)
        return q, g


def test_few_world_features_rebuild_public_snapshot_and_share_prefix(monkeypatch):
    features = few_world.ballot_with_worlds
    rnd = Round("2", None, random.Random(3))
    rnd.hands = [["S2"], ["H5"], ["H6"], ["H7"]]
    candidates = [dict(banker=0, trump="flip", cards="PASS"),
                  dict(banker=0, trump="S", cards="S2")]
    posted = actor_view(rnd, 0, False)
    trunk = RecordingTrunk()
    seen = []
    real_position = few_world.declare_outcome_position

    def trace(rnd, seat, hands, kitty, option, **kwargs):
        seen.append((hands, kitty))
        return real_position(rnd, seat, hands, kitty, option, **kwargs)

    monkeypatch.setattr(few_world, "declare_outcome_position", trace)
    four = features(trunk, posted, candidates, worlds=4)
    prefix = list(seen)
    assert all(prefix[i] == prefix[i+1] for i in range(0, len(prefix), 2))
    assert [len(batch) for batch in trunk.batches] == [1, 8]
    seen.clear()
    eight = features(trunk, posted, candidates, worlds=8)
    assert seen[:8] == prefix and len(seen) == 16
    assert [len(batch) for batch in trunk.batches[-2:]] == [1, 16]
    assert four.shape == eight.shape and np.isfinite(eight).all()

    rnd.deck.reverse()
    rnd.kitty.reverse()
    rnd.hands[1:] = [["C5"], ["C6"], ["C7"]]
    assert actor_view(rnd, 0, False) == posted
    replay = json.loads(json.dumps(actor_view(rnd, 0, False)))
    np.testing.assert_array_equal(features(trunk, replay, candidates, worlds=4), four)


def test_few_world_report_preserves_separate_actor_reference():
    trunk = RecordingTrunk()
    rnd = Round("2", None, random.Random(7))
    rnd.hands[0] = ["S2"]
    row = dict(actor=actor_view(rnd, 0, False),
               candidates=[dict(banker=0, trump="flip", cards="PASS"), dict(banker=0, trump="S", cards="S2")],
               choice="S2", values=[0.05, 0.15])

    class Selector:
        def __init__(self, shape, index):
            self.shape = shape
            self.index = index

        def predict(self, features):
            assert features.shape[1] == self.shape
            return np.eye(2) if self.index == 0 else np.fliplr(np.eye(2))

    plain = distill_student.ballot_features(trunk, row["actor"], row["candidates"])
    both = few_world.ballot_with_worlds(trunk, row["actor"], row["candidates"], worlds=4)
    elapsed = []
    result = distill_pilot.evaluate_head(
        trunk, Selector(both.shape[1], 1), [row], reference=Selector(plain.shape[1], 0),
        feature_encoder=lambda *args: few_world.ballot_with_worlds(*args, worlds=4), timings=elapsed,
    )
    assert result["agreement"] == 1 and result["reference"]["agreement"] == 0
    assert result["reference"]["successor_minus_reference_regret"] == pytest.approx(-0.10)
    assert len(elapsed) == 1 and elapsed[0] >= 0


@pytest.mark.skipif("S208_FIXTURE_ROOT" not in os.environ, reason="requires pinned RT5/R55 packages")
def test_few_world_real_rt5_trunk_encodes_banker_views():
    from .declare_duel import _bd64_baseline

    root = Path(os.environ["S208_FIXTURE_ROOT"])
    trunk = _bd64_baseline([root / "merged-676c155e/guest/models"],
                          root / "mini-wide.VlR5Xh/local-pair.json").make(0).unified_value_model
    rnd = Round("2", None, random.Random(7))
    rnd.hands = [["S2"], ["H5"], ["H6"], ["H7"]]
    view = actor_view(rnd, 0, False)
    candidates = [dict(banker=0, trump="flip", cards="PASS"),
                  dict(banker=0, trump="S", cards="S2")]
    actor = distill_student.ballot_features(trunk, view, candidates)
    assert actor.shape == (2, 849)
    for width in few_world.WORLD_COUNTS:
        combined = few_world.ballot_with_worlds(trunk, view, candidates, worlds=width)
        assert combined.shape[0] == 2 and combined.shape[1] > actor.shape[1]
        np.testing.assert_array_equal(combined[:, :849], actor)
        assert np.isfinite(combined).all()
        assert not np.array_equal(combined[0, 849:], combined[1, 849:])
