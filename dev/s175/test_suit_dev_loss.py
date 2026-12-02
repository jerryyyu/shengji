import json

import numpy as np
import pytest
import torch

import heldout_loss
import post_fit
import r55_fit_inputs
import suit_dev_loss
from test_r55_fit_inputs import _fit_status, _readout_ckpt, _seal_leg, _write


@pytest.fixture
def paired_fits(tmp_path, monkeypatch):
    monkeypatch.setattr(r55_fit_inputs, "LEG_DEALS", 4)
    monkeypatch.setattr(r55_fit_inputs, "LEG_ROUNDS", 8)
    fleet = tmp_path / "fleet"
    reserve, number, seed, _ = next(r55_fit_inputs.legs(fleet))
    _seal_leg(reserve, number, seed, materialize=True, deals=4)
    pin = r55_fit_inputs._leg_pins(reserve, number, seed, heldout_loss.us.OutcomeIndex())
    pins = tmp_path / "r55-inputs.json"
    pin_sha = _write(pins, {reserve.name: pin})
    initializer = "a" * 64
    # Both fits use the same training and calibration source.
    split = tmp_path / "other-extract"
    source = tmp_path / "other-store"
    _write(split / "manifest.json", {"stores": [str(source)]})
    _write(source / "manifest.json", {"seed0": 1000, "clusters": 2})
    checkpoint = _readout_ckpt(tmp_path)
    recipe = {"data": [str(split)], "calib_data": [str(split)], "store_map": [], "epochs": 1}
    saved = torch.load(checkpoint, weights_only=True)
    saved["epoch"] = 1
    fits = []
    settings = []
    for arm, augmented in (("control", False), ("treatment", True)):
        fit = tmp_path / arm
        run = {**recipe, **({"suit_aug": True} if augmented else {})}
        _write(fit / "run.json", run)
        torch.save({**saved, "run": run}, fit / "best.pt")
        _fit_status(fit, initializer)
        status = fit / "status.log"
        start, done = status.read_text().splitlines()
        status.write_text(f"{start}\n2026-01-01T00:00:00Z EPOCH 1 train {{}} calib {{}} steps=16 (0s)\n{done}\n")
        fits.append(fit)
        settings.append(post_fit.settings_digest(run))
    args = ["--fleet", str(fleet), "--reserve-leg", reserve.name, "--r55-inputs", str(pins),
            "--r55-inputs-sha256", pin_sha, "--control", str(fits[0]), "--treatment", str(fits[1]),
            "--fit-settings-sha256", *settings, "--init-sha256", initializer, "--max-rows", "10000"]
    return args, fits, reserve, source


def test_real_sealed_extract_scores_both_arms_in_original_frame(paired_fits, capsys):
    args, _, _, _ = paired_fits
    suit_dev_loss.main(args)
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "DIAGNOSTIC"
    assert report["deals"] == 4
    assert report["optimizer_steps_by_epoch"] == [16]
    assert len(report["deal_hashes_sha256"]) == 64
    assert report["mean_relative_reduction"] == report["one_sided_80pct_lower"] == 0
    assert not report["proxy_threshold_met"]
    for head in ("policy", "reply"):
        stats = report["heads"][head]
        assert stats["targets"] > 0
        assert stats["baseline_loss"] == stats["candidate_loss"]


def test_refuses_production_holdout_before_fit_or_reserve_access(paired_fits):
    args, _, _, _ = paired_fits
    args[args.index("--reserve-leg") + 1] = "codex-r55-tranche5-leg09-v1"
    with pytest.raises(SystemExit, match="2"):
        suit_dev_loss.main(args)


@pytest.mark.parametrize(("reason", "message"), [
    ("overlapping_store", "overlaps the reserved leg"),
    ("row_cap", "above the declared cap"),
    ("optimizer_steps", "differing only in suit augmentation"),
])
def test_refuses_invalid_comparison_before_scoring(paired_fits, monkeypatch, reason, message):
    args, fits, _, store = paired_fits
    if reason == "overlapping_store":
        _write(store / "manifest.json", {"seed0": r55_fit_inputs.TRANCHE_SEEDS[0], "clusters": 4})
    elif reason == "row_cap":
        args[-1] = "1"
    else:
        status = fits[1] / "status.log"
        status.write_text(status.read_text().replace("steps=16", "steps=15"))
    monkeypatch.setattr(suit_dev_loss.held, "clustered_losses", lambda *_a, **_kw: pytest.fail("reserve scored"))
    with pytest.raises(ValueError, match=message):
        suit_dev_loss.main(args)


def test_preregistered_relative_gate_and_deal_bootstrap():
    columns = [list(heldout_loss.LOSSES).index(head) for head in suit_dev_loss.HEADS]
    sums = np.zeros((4, 2, len(heldout_loss.LOSSES)))
    counts = np.ones((4, len(heldout_loss.LOSSES)), dtype=int)
    sums[:, 0, columns] = [[10, 100], [20, 200], [30, 300], [40, 400]]
    sums[:, 1, columns] = sums[:, 0, columns] * [.98, .99]
    measured = suit_dev_loss._proxy(sums, counts)
    assert measured["mean_relative_reduction"] == pytest.approx(.015)
    assert measured["one_sided_80pct_lower"] == pytest.approx(.015)
    assert measured["proxy_threshold_met"]

    policy, reply = columns
    sums[:, 1, reply] = sums[:, 0, reply] * 1.01
    sums[:, 1, policy] = sums[:, 0, policy] * .96
    assert not suit_dev_loss._proxy(sums, counts)["proxy_threshold_met"]

    # One exceptional deal passes the point bar, but not the paired lower bound.
    sums[:, 1] = sums[:, 0]
    sums[-1, 1, columns] *= .9
    measured = suit_dev_loss._proxy(sums, counts)
    assert measured["mean_relative_reduction"] == pytest.approx(.04)
    assert measured["one_sided_80pct_lower"] == 0
    assert not measured["proxy_threshold_met"]
