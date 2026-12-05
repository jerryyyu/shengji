import hashlib
import json
from types import SimpleNamespace

import numpy as np
import pytest

from dev.bd_declare_speed import distill_pilot as pilot


def test_label_shard_consumer_requires_exact_deal_inventory(tmp_path, monkeypatch):
    monkeypatch.setattr(pilot, "COUNT", 2)
    monkeypatch.setattr(pilot, "SHARD", 1)
    monkeypatch.setattr(pilot, "registered_window", lambda _: 23)
    digest = hashlib.sha256(b"first\nsecond").hexdigest()
    monkeypatch.setitem(pilot.WINDOWS, "panel", ("fixture", "screen", 23, digest))
    rows = [{"choice": "PASS"}, {"choice": "S2"}]
    for shard, key in enumerate(("first", "second")):
        body = dict(kind="panel", shard=shard, model_sha="rt5",
                    deals=[dict(seed=23+shard, key=key, rows=[rows[shard]])])
        (tmp_path / f"panel-{shard:02d}.json").write_text(json.dumps(body))
    assert pilot.load_window(tmp_path, "panel", "rt5") == ({"first", "second"}, rows)
    body["deals"][0]["key"] = "other"
    (tmp_path / "panel-01.json").write_text(json.dumps(body))
    with pytest.raises(ValueError, match="exposure-cleared"):
        pilot.load_window(tmp_path, "panel", "rt5")
    with pytest.raises(ValueError, match="identity"):
        pilot.load_window(tmp_path, "panel", "different-model")


def test_panel_compares_the_published_choice_with_w64_values(monkeypatch):
    monkeypatch.setattr(pilot, "ballot_features", lambda *_: None)
    predictor = SimpleNamespace(predict=lambda _: np.array([[2.0, 99.0], [1.0, 0.0]]))
    row = dict(actor={}, candidates=[{"cards": "PASS"}, {"cards": "S2"}],
               values=[0.15, 0.20], choice="S2")
    report = pilot.evaluate_head(None, predictor, [row] * 256)
    assert report["agreement"] == 0
    assert report["mean_positive_w64_regret"] == pytest.approx(0.05)
    assert not report["passed"]
    assert pilot.evaluate_head(None, predictor, [{**row, "choice": "PASS"}] * 256)["passed"]


def test_successor_panel_from_collector_rejects_old_or_independent_labels(monkeypatch):
    from shengji.train.seed_clearance import key_for_seed

    kind = pilot.SUCCESSOR_PANEL
    start = 23
    size = 2
    name = "fresh-panel-fixture"
    keys = {key_for_seed(seed) for seed in range(start, start + size)}
    digest = hashlib.sha256("\n".join(sorted(keys)).encode()).hexdigest()
    monkeypatch.setattr(pilot, "COUNT", size)
    monkeypatch.setattr(pilot, "SHARD", size)
    monkeypatch.setitem(pilot.WINDOWS, kind, (name, "screen", start, digest))
    monkeypatch.setattr(pilot.seeds, "load", lambda: {"windows": [
        {"name": name, "purpose": "screen", "seed0": start, "clusters": size},
    ]})
    monkeypatch.setattr(pilot, "deal_rows", lambda *args, **kwargs: [{"choice": "PASS"}])
    side = SimpleNamespace(make=lambda _: None)
    packet = pilot.collect_shard(kind, 0, side, side, "rt5")
    assert pilot.validate_window([packet], kind, "rt5") == (keys, [{"choice": "PASS"}] * size)
    with pytest.raises(ValueError, match="shard identity"):
        pilot.validate_window([dict(packet, kind="panel")], kind, "rt5")
    with pytest.raises(ValueError, match="canonical W64 teacher"):
        pilot.validate_window([dict(packet, teacher_seed_offset=1)], kind, "rt5")


def test_reference_and_successor_use_one_feature_pass_and_the_same_ballots(monkeypatch):
    views = []
    monkeypatch.setattr(pilot, "ballot_features", lambda *args: views.append(args) or None)
    prefer_pass = SimpleNamespace(predict=lambda _: np.array([[2.0, 0.0], [1.0, 0.0]]))
    prefer_show = SimpleNamespace(predict=lambda _: np.array([[1.0, 0.0], [2.0, 0.0]]))
    row = dict(actor={}, candidates=[{"cards": "PASS"}, {"cards": "S2"}],
               values=[0.15, 0.2], choice="S2")
    report = pilot.evaluate_head(None, prefer_show, [row], reference=prefer_pass)
    assert len(views) == 1
    assert report["agreement"] == 1 and report["mean_positive_w64_regret"] == 0
    assert report["reference"] == pytest.approx({
        "agreement": 0, "mean_positive_w64_regret": 0.05,
        "successor_minus_reference_regret": -0.05, "changed_choices": 1,
    })
