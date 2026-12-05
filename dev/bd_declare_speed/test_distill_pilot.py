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


def test_scale_collection_preserves_partial_shards_and_seals_exact_inventory(tmp_path, monkeypatch):
    from dev.bd_declare_speed import scale_teacher
    from shengji.luna.atomic_io import publish_exclusive_bytes
    from shengji.train.seed_clearance import key_for_seed

    kind = pilot.SCALE_TEACHER
    start = 23
    keys = [key_for_seed(seed) for seed in range(start, start + 3)]
    digest = hashlib.sha256("\n".join(sorted(keys)).encode()).hexdigest()
    monkeypatch.setattr(pilot, "SCALE_COUNT", 3)
    monkeypatch.setattr(pilot, "SHARD", 1)
    monkeypatch.setattr(scale_teacher, "WORKERS", 1)
    monkeypatch.setitem(pilot.WINDOWS, kind, ("fixture", "trajectory", start, digest))
    monkeypatch.setattr(pilot.seeds, "load", lambda: {"windows": [
        {"name": "fixture", "purpose": "trajectory", "seed0": start, "clusters": 3},
    ]})
    monkeypatch.setattr(pilot, "deal_rows", lambda *args, **kwargs: [{"choice": "PASS"}])
    side = SimpleNamespace(make=lambda _: None)
    out = tmp_path / "shards"
    calls = []
    identity = {"source_head": "fixture"}

    def run_shard(index):
        calls.append(index)
        packet = pilot.collect_shard(kind, index, side, side, scale_teacher.MODEL_SHA)
        publish_exclusive_bytes(out / scale_teacher.shard_name(index), json.dumps(packet).encode())

    def interrupted(index):
        if index:
            raise RuntimeError("interrupted")
        run_shard(index)

    with pytest.raises(RuntimeError, match="interrupted"):
        scale_teacher.collect(out, identity, interrupted)
    assert not (out / "SHA256SUMS").exists()
    with pytest.raises(ValueError, match="different identity"):
        scale_teacher.collect(out, {"source_head": "another"}, run_shard)

    manifest_sha = scale_teacher.collect(out, identity, run_shard)
    assert calls == [0, 1, 2]
    manifest = out / "SHA256SUMS"
    assert manifest_sha == hashlib.sha256(manifest.read_bytes()).hexdigest()
    from .teacher_repeatability import read_sealed_shards

    packets = read_sealed_shards(out, manifest, manifest_sha, kind, range(3))
    actual_keys, rows = pilot.validate_window(packets, kind, scale_teacher.MODEL_SHA)
    assert actual_keys == set(keys) and len(rows) == 3
    with pytest.raises(ValueError, match="already sealed"):
        scale_teacher.collect(out, identity, run_shard)
    with pytest.raises(ValueError, match="outside"):
        pilot.collect_shard(kind, 3, side, side, scale_teacher.MODEL_SHA)
    with pytest.raises(ValueError, match="pilot training split"):
        pilot.collect_shard(kind, 0, side, side, scale_teacher.MODEL_SHA, teacher_seed_offset=1)


def test_scale_releases_a_worker_without_waiting_for_the_slowest_shard(tmp_path, monkeypatch):
    from threading import Event

    from dev.bd_declare_speed import scale_teacher
    from shengji.luna.atomic_io import publish_exclusive_bytes

    kind = pilot.SCALE_TEACHER
    keys = [f"key-{index}" for index in range(3)]
    digest = hashlib.sha256("\n".join(keys).encode()).hexdigest()
    monkeypatch.setattr(pilot, "SCALE_COUNT", len(keys))
    monkeypatch.setattr(pilot, "SHARD", 1)
    monkeypatch.setattr(scale_teacher, "WORKERS", 2)
    monkeypatch.setattr(pilot, "registered_window", lambda _: 23)
    monkeypatch.setitem(pilot.WINDOWS, kind, ("fixture", "trajectory", 23, digest))
    third_started = Event()

    def run_shard(index):
        if index == 0:
            assert third_started.wait(3), "a free worker must take the next shard"
        elif index == 2:
            third_started.set()
        packet = dict(kind=kind, shard=index, model_sha=scale_teacher.MODEL_SHA,
                      deals=[dict(seed=23 + index, key=keys[index], rows=[])])
        publish_exclusive_bytes(tmp_path / scale_teacher.shard_name(index), json.dumps(packet).encode())

    scale_teacher.collect(tmp_path, {"source_head": "fixture"}, run_shard)
    assert [line.split()[1] for line in (tmp_path / "SHA256SUMS").read_text().splitlines()] == [
        scale_teacher.shard_name(index) for index in range(3)
    ]
