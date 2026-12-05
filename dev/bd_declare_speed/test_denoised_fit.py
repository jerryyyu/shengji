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


def test_regret_aware_cli_consumes_only_the_successor_panel(tmp_path, monkeypatch):
    import json
    import sys
    from types import SimpleNamespace

    panel_kind = distill_pilot.SUCCESSOR_PANEL
    trunk = SimpleNamespace(package_sha256="rt5")
    teacher = SimpleNamespace(unified_value_model=trunk, value_declare_served_bury=False,
                              value_declare_wait=False, partner_declare_margin_milli=0, value_declare_margin=0.02)
    monkeypatch.setattr(denoised_fit.fast, "activate", lambda: True)
    monkeypatch.setattr(denoised_fit.rules_profile, "active", lambda: denoised_fit.rules_profile.DEFAULT)
    monkeypatch.setattr(denoised_fit, "_bd64_baseline", lambda *_: SimpleNamespace(make=lambda _: teacher))
    reads = []

    def read(directory, manifest, sha, kind, shards):
        reads.append((directory.name, kind))
        return kind

    monkeypatch.setattr(denoised_fit, "read_sealed_shards", read)
    monkeypatch.setattr(denoised_fit, "denoised_training", lambda *_, **__: ({"teacher"}, ["train"]))
    monkeypatch.setattr(denoised_fit, "validate_window", lambda packet, kind, _: ({packet}, [kind]))

    predecessor = object()
    monkeypatch.setattr(denoised_fit, "load_reference", lambda path, pin, model_sha: predecessor)

    def fit(_trunk, train, panel, *, regret_aware, reference):
        assert reference is predecessor
        assert regret_aware and train == ["train"] and panel == [panel_kind]
        return {"admitted": 256}

    monkeypatch.setattr(denoised_fit, "fit_and_evaluate", fit)
    out = tmp_path / "report.json"
    argv = ["denoised_fit", "--rt5-pair", "pair.json", "--packages", "models",
            "--regret-aware", "--reference-report", "reference.json", "--reference-sha256", "pin",
            "--report", str(out)]
    for label in ("original", "repeat", "panel"):
        argv += [f"--{label}-dir", label, f"--{label}-manifest", label + ".manifest", f"--{label}-sha", label]
    monkeypatch.setattr(sys, "argv", argv)
    denoised_fit.main()
    assert reads == [("original", "teacher"), ("repeat", "teacher"), ("panel", panel_kind)]
    report = json.loads(out.read_text())
    assert report["panel_window"] == distill_pilot.WINDOWS[panel_kind][0]
    assert report["reference_report_sha256"] == "pin"


def test_reference_requires_exact_bytes_and_model(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    path = tmp_path / "reference.json"
    raw = json.dumps({"head": {"model_sha": "former"}, "model_sha": "former"}).encode()
    path.write_bytes(raw)
    pin = sha256(raw).hexdigest()
    monkeypatch.setattr(denoised_fit.DeclareHead, "from_payload", lambda payload: SimpleNamespace(**payload))
    assert denoised_fit.load_reference(path, pin, "former").model_sha == "former"
    with pytest.raises(ValueError, match="seal differs"):
        denoised_fit.load_reference(path, "0" * 64, "former")
    with pytest.raises(ValueError, match="share the successor trunk"):
        denoised_fit.load_reference(path, pin, "new")
