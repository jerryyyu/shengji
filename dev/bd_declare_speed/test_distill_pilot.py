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
