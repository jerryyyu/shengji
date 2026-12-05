from copy import deepcopy
from hashlib import sha256

import pytest

from . import denoised_fit, distill_pilot


def _shard(values, *, independent=False):
    row = dict(actor={"seat": 2}, candidates=[{"cards": "PASS"}, {"cards": "S2"}],
               choice="S2", values=values)
    packet = dict(kind="teacher", shard=0, model_sha="rt5", deals=[dict(seed=23, key="key", rows=[row])])
    if independent:
        packet["teacher_seed_offset"] = distill_pilot.INDEPENDENT_SEED_OFFSET
    return packet


def test_overlay_checks_stream_identity_and_uses_the_mean_decision(monkeypatch):
    monkeypatch.setattr(distill_pilot, "registered_window", lambda _: 23)
    monkeypatch.setattr(distill_pilot, "SHARD", 1)
    monkeypatch.setattr(distill_pilot, "COUNT", 1)
    monkeypatch.setitem(distill_pilot.WINDOWS, "teacher", ("fixture", "trajectory", 23, sha256(b"key").hexdigest()))
    original = [_shard([0.2, 0.4])]
    repeat = [_shard([0.4, 0.22], independent=True)]
    keys, rows = denoised_fit.denoised_training(original, repeat, model_sha="rt5", margin=0.02)
    assert keys == {"key"}
    assert rows[0]["values"] == pytest.approx([0.30, 0.31])
    assert rows[0]["choice"] == "PASS"
    assert original[0]["deals"][0]["rows"][0]["choice"] == "S2"
    with pytest.raises(ValueError, match="seed stream"):
        denoised_fit.denoised_training(original, original, model_sha="rt5", margin=0.02)
    bad = deepcopy(repeat)
    bad[0]["deals"][0]["rows"][0]["actor"]["seat"] = 3
    with pytest.raises(ValueError, match="same actor ballot"):
        denoised_fit.denoised_training(original, bad, model_sha="rt5", margin=0.02)
    bad = deepcopy(repeat)
    bad[0]["deals"][0]["rows"].append(bad[0]["deals"][0]["rows"][0])
    with pytest.raises(ValueError, match="trajectory"):
        denoised_fit.denoised_training(original, bad, model_sha="rt5", margin=0.02)


def test_new_gate_uses_regret_sample_size_and_preserves_replayable_head(monkeypatch):
    class Head:
        def to_payload(self):
            return {"head": "fixture"}

    class Trunk:
        package_sha256 = "rt5"

    train = ["training"]
    panel = ["panel"]
    head = Head()
    measurements = {"admitted": 256, "agreement": 0.896, "mean_positive_w64_regret": 0.009, "passed": False}

    fit_scales = []

    def fit(trunk, rows, *, width, second_layer, regret_scale=None):
        fit_scales.append(regret_scale)
        assert rows is train and width == 128 and second_layer
        return head

    def evaluate(trunk, candidate, rows):
        assert candidate is head and rows is panel
        return measurements.copy()

    monkeypatch.setattr(denoised_fit, "fit_head", fit)
    monkeypatch.setattr(denoised_fit, "evaluate_head", evaluate)
    report = denoised_fit.fit_and_evaluate(Trunk(), train, panel)
    assert report["passed"]
    assert report["architecture"] == [128, 128]
    assert report["head"] == head.to_payload()
    assert "regret_loss_scale" not in report
    aware = denoised_fit.fit_and_evaluate(Trunk(), train, panel, regret_aware=True)
    assert aware["regret_loss_scale"] == denoised_fit.REGRET_CEILING
    assert fit_scales == [None, denoised_fit.REGRET_CEILING]
    for change in ({"admitted": 255}, {"mean_positive_w64_regret": 0.00901}):
        before = measurements.copy()
        measurements.update(change)
        assert not denoised_fit.fit_and_evaluate(Trunk(), train, panel)["passed"]
        measurements.update(before)
