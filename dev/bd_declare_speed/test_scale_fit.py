from hashlib import sha256
import json
from types import SimpleNamespace

import numpy as np
import pytest

from . import distill_pilot as pilot, distill_student, scale_fit
from .teacher_repeatability import iter_sealed_shards


@pytest.mark.parametrize("regret_aware", [False, True])
def test_sealed_scale_training_matches_full_batch_preferences_and_values(tmp_path, monkeypatch, regret_aware):
    pytest.importorskip("torch")
    trunk = SimpleNamespace(package_sha256="rt5")
    kind = pilot.SCALE_TEACHER
    key_digest = sha256(b"first\nsecond").hexdigest()
    monkeypatch.setattr(pilot, "SHARD", 1)
    monkeypatch.setattr(pilot, "SCALE_COUNT", 2)
    monkeypatch.setattr(pilot, "registered_window", lambda _: 20)
    monkeypatch.setitem(pilot.WINDOWS, kind, ("fixture", "trajectory", 20, key_digest))
    monkeypatch.setattr(distill_student, "ballot_features",
                        lambda _trunk, actor, _ballot: np.asarray(actor, dtype=np.float32))
    rows = [
        dict(actor=[[0, 1], [2, 0]], candidates=[{"cards": "PASS"}, {"cards": "S2"}],
             choice="S2", values=[0.05, 0.14]),
        dict(actor=[[1, -1], [2, 2], [0, 3]],
             candidates=[{"cards": "PASS"}, {"cards": "S2"}, {"cards": "H2"}],
             choice="PASS", values=[0.25, 0.18, 0.1]),
    ]
    files = []
    for index, (key, row) in enumerate(zip(("first", "second"), rows, strict=True)):
        name = f"{kind}-{index:02d}.json"
        data = json.dumps(dict(kind=kind, shard=index, model_sha="rt5",
                               deals=[dict(seed=20 + index, key=key, rows=[row])])).encode()
        (tmp_path / name).write_bytes(data)
        files.append(f"{sha256(data).hexdigest()}  {name}\n")
    manifest = tmp_path / "SHA256SUMS"
    manifest.write_text("".join(files))
    pin = sha256(manifest.read_bytes()).hexdigest()

    def packets(indices=range(2)):
        return iter_sealed_shards(tmp_path, manifest, pin, kind, indices, exact=True)

    cache = tmp_path / "cache"
    cache.mkdir()
    with pytest.raises(ValueError, match="inventory differs"):
        next(packets(range(1)))
    with pytest.raises(ValueError, match="share a deal"):
        scale_fit.prepare_features(trunk, packets(), cache, guard=lambda: None, holdout_keys={"first"})

    encoded = scale_fit.prepare_features(trunk, packets(), cache, guard=lambda: None, holdout_keys={"new"})
    assert encoded[1:3] == (2, 5)
    original = distill_student.fit_head(
        trunk, rows, width=8, epochs=2, second_layer=True,
        regret_scale=scale_fit.REGRET_CEILING if regret_aware else None,
    )
    streamed = scale_fit.fit_cached(trunk, encoded, width=8, epochs=2, regret_aware=regret_aware,
                                    guard=lambda: None)
    for row in rows:
        features = np.asarray(row["actor"], dtype=np.float32)
        observed = streamed.predict(features)
        expected = original.predict(features)
        # The classification loss is invariant to an additive shift of every logit.
        np.testing.assert_allclose(observed[:, 0] - observed[0, 0], expected[:, 0] - expected[0, 0],
                                   atol=2e-7, rtol=2e-6)
        np.testing.assert_allclose(observed[:, 1], expected[:, 1], atol=2e-7, rtol=2e-6)
        assert observed[:, 0].argmax() == expected[:, 0].argmax()


def test_first_fit_publishes_the_validated_report_consumers_require(tmp_path, monkeypatch):
    import sys

    pair = tmp_path / "pair.json"
    pair.write_text("{}")
    monkeypatch.setattr(scale_fit, "PAIR_SHA", sha256(pair.read_bytes()).hexdigest())
    monkeypatch.setattr(scale_fit.fast, "activate", lambda: True)
    trunk = SimpleNamespace(package_sha256=scale_fit.MODEL_SHA)
    side = SimpleNamespace(make=lambda _: SimpleNamespace(unified_value_model=trunk))
    monkeypatch.setattr(scale_fit, "_bd64_baseline", lambda *args: side)
    monkeypatch.setattr(scale_fit, "iter_sealed_shards", lambda *args, **kwargs: ())
    monkeypatch.setattr(pilot, "validate_window", lambda *args: (set(), []))
    monkeypatch.setattr(scale_fit, "load_reference", lambda *args: None)
    monkeypatch.setattr(scale_fit, "prepare_features", lambda *args, **kwargs: ([], 5, 10))
    monkeypatch.setattr(scale_fit, "fit_cached",
                        lambda *args, **kwargs: SimpleNamespace(to_payload=lambda: {"fixture": True}))
    monkeypatch.setattr(pilot, "evaluate_head", lambda *args, **kwargs:
                        dict(admitted=300, mean_positive_w64_regret=0.0))
    monkeypatch.setattr(scale_fit, "evaluate_training_cache", lambda *args, **kwargs: {"admitted": 5})
    argv = ["scale_fit", "--rt5-pair", str(pair), "--packages", str(tmp_path),
            "--reference-report", str(pair), "--reference-sha", "d" * 64,
            "--report-dir", str(tmp_path), "--scratch-dir", str(tmp_path),
            "--hold", str(tmp_path / "HOLD"), "--variant", "plain"]
    for label in ("training", "panel"):
        argv.extend([f"--{label}-dir", str(tmp_path), f"--{label}-manifest", str(pair),
                     f"--{label}-sha", "a" * 64])
    monkeypatch.setattr(sys, "argv", argv)
    scale_fit.main()
    report = json.loads((tmp_path / "scale-128-plain-shard.json").read_bytes())
    assert report["passed"] is True and report["invalid"] == 0
    assert report["architecture"] == [128, 128]
    assert report["schedule"] == "shard" and report["epochs"] == 8
    assert report["train_metrics"] == {"admitted": 5}


def test_shard_schedule_scales_optimizer_updates_with_encoded_shards(tmp_path, monkeypatch):
    torch = pytest.importorskip("torch")
    trunk = SimpleNamespace(package_sha256="rt5")
    paths = []
    for index, values in enumerate(((0.0, 1.0), (1.0, 0.0), (0.5, 0.7))):
        path = tmp_path / f"{index}.npz"
        np.savez(path, features=np.array([[index], [index + 1]], dtype=np.float32),
                 choices=np.array([np.argmax(values)]), lengths=np.array([2]), values=np.array(values, dtype=np.float32))
        paths.append(path)
    cache = paths, 3, 6, np.zeros(1, np.float32), np.ones(1, np.float32)
    real_step = torch.optim.AdamW.step
    updates = []

    def step(optimizer, *args, **kwargs):
        updates.append(True)
        return real_step(optimizer, *args, **kwargs)

    monkeypatch.setattr(torch.optim.AdamW, "step", step)
    options = dict(width=8, epochs=2, regret_aware=True, guard=lambda: None)
    scale_fit.fit_cached(trunk, cache, schedule="pilot", **options)
    assert len(updates) == 2
    updates.clear()
    head = scale_fit.fit_cached(trunk, cache, schedule="shard", **options)
    assert len(updates) == 6
    repeated = scale_fit.fit_cached(trunk, cache, schedule="shard", **options)
    np.testing.assert_array_equal(head.hidden_weight, repeated.hidden_weight)
    metrics = scale_fit.evaluate_training_cache(head, cache, guard=lambda: None)
    assert metrics["admitted"] == 3 and 0 <= metrics["agreement"] <= 1
    assert metrics["mean_positive_w64_regret"] >= 0
