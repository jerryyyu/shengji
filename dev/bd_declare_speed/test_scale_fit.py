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
