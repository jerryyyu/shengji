import copy
import hashlib
import json

import pytest

from . import teacher_repeatability as reader


def _packet(choice, values):
    row = dict(actor={"seat": 0}, candidates=[{"cards": "pass"}, {"cards": "S2"}],
               choice=choice, values=values)
    return dict(kind="teacher", shard=0, model_sha="rt5",
                deals=[dict(seed=23, key="fixed", rows=[row])])


def test_sealed_teacher_replay_reports_bidirectional_regret(tmp_path, monkeypatch):
    monkeypatch.setattr(reader, "TRAIN_SHARDS", (0,))
    monkeypatch.setattr(reader, "SHARD", 1)
    original = _packet("pass", [0.25, 0.20])
    raw = json.dumps(original).encode()
    source = tmp_path / "teacher-00.json"
    source.write_bytes(raw)
    manifest = tmp_path / "SHA256SUMS"
    manifest_bytes = f"{hashlib.sha256(raw).hexdigest()}  {source.name}\n".encode()
    manifest.write_bytes(manifest_bytes)
    pin = hashlib.sha256(manifest_bytes).hexdigest()
    reference = reader.read_sealed_training(tmp_path, manifest, pin)
    repeat = _packet("S2", [0.20, 0.30])
    report = reader.compare(reference, [repeat], model_sha="rt5", seed0=23)
    assert report["admitted"] == 1
    assert report["agreement"] == 0
    assert report["mean_positive_w64_regret"] == pytest.approx(0.05)
    assert report["mean_positive_w64_regret_reverse"] == pytest.approx(0.10)
    invalid = copy.deepcopy(repeat)
    invalid["deals"][0]["rows"][0]["actor"]["seat"] = 1
    with pytest.raises(ValueError, match="actor state"):
        reader.compare(reference, [invalid], model_sha="rt5", seed0=23)
    source.write_bytes(b"invalid")
    with pytest.raises(ValueError, match="seal differs"):
        reader.read_sealed_training(tmp_path, manifest, pin)


def test_real_w64_replay_has_same_admitted_snapshots(monkeypatch):
    import os
    from pathlib import Path

    from shengji import releases
    from shengji.engine import fast

    from dev.s175.screen_duel import duel
    from . import distill_pilot as pilot

    root = os.environ.get("S208_FIXTURE_ROOT")
    if root is None:
        pytest.skip("requires a local pinned RT5/R55 package")
    assert fast.activate()
    root = Path(root)
    packages = root / "merged-676c155e/guest/models"
    teacher = reader._bd64_baseline([packages], root / "mini-wide.VlR5Xh/local-pair.json")
    manifest = releases.load(55)
    incumbent = duel.Side(releases.local_env(manifest, releases.package_paths(manifest, packages)))
    model_sha = teacher.make(0).unified_value_model.package_sha256
    monkeypatch.setattr(reader, "TRAIN_SHARDS", (0,))
    monkeypatch.setattr(reader, "SHARD", 4)
    monkeypatch.setattr(pilot, "SHARD", 4)

    def packet(offset):
        result = pilot.collect_shard("teacher", 0, teacher, incumbent, model_sha, teacher_seed_offset=offset)
        return json.loads(json.dumps(result))

    initial = packet(0)
    repeated = packet(reader.TEACHER_SEED_OFFSET)
    report = reader.compare([initial], [repeated], model_sha=model_sha, seed0=pilot.registered_window("teacher"))
    assert report["admitted"] > 0
    assert [row["values"] for deal in initial["deals"] for row in deal["rows"]] != [
        row["values"] for deal in repeated["deals"] for row in deal["rows"]
    ]
