"""Verify the R56 initializer witness through RT6 export and duel admission."""

import json

import numpy as np
import pytest
import torch

import heldout_loss
import post_fit
import r55_fit_inputs
import screen_export
from shengji.ai.unified_readout_numpy import load_unified_readout_numpy
from shengji.train import belief_seq, unified_readout, unified_seq
from test_post_fit import extract
from test_r55_fit_inputs import _fit_status, _polish_status, _readout_ckpt


def test_r56_initializer_package_to_rt6_export(tmp_path, monkeypatch, capsys):
    initializer = _readout_ckpt(tmp_path, seed=0)
    init_sha = unified_seq.sha256_file(initializer)
    served = tmp_path / "r56.npz"
    assert unified_readout.main(["export", "--ckpt", str(initializer), "--out", str(served),
                                 "--temperature", str(screen_export.TEMPERATURE)]) == 0
    release_load = screen_export.releases.load
    served_pin = unified_seq.sha256_file(served)

    def fixture_release(number):
        if number == 56:
            return {"env": {"SHENGJI_PV_UNIFIED_SHA256": served_pin}}
        return release_load(number)

    monkeypatch.setattr(screen_export.releases, "load", fixture_release)
    candidate = tmp_path / "fit"
    arm = candidate / "A"
    polish = arm / "polish"
    polish.mkdir(parents=True)
    corpus_sha = "a" * 64
    r55_fit_inputs.bind_fit(candidate, corpus_sha)
    calibrate = extract(tmp_path, "calib", 512)
    part = unified_seq.load_unified_part(unified_seq.entries_for([calibrate], "calib")[0],
                                         belief_seq._Verified(), unified_seq.OutcomeIndex())
    _, rows = next(belief_seq.round_batches(part, 8, None))
    assert len(rows) >= screen_export.PARITY_REQUEST
    extract_root = tmp_path / "calib"
    extract_pin = unified_seq.sha256_file(extract_root / "manifest.json")
    history_pin = unified_seq.sha256_file(extract_root / "hist/manifest.json")
    store_pin = unified_seq.sha256_file(tmp_path / "calib-store/manifest.json")
    recipe = {"init_readout_ckpt": str(initializer), "data": [calibrate], "calib_data": [calibrate]}
    (arm / "run.json").write_text(json.dumps(recipe))
    fit_sha = post_fit.settings_digest(recipe)
    saved = torch.load(initializer, weights_only=True)
    joint = arm / "best.pt"
    torch.save({**saved, "run": recipe}, joint)
    _fit_status(arm, init_sha)
    selected = polish / "selected.pt"
    selected.write_bytes(joint.read_bytes())
    torch.save({**saved, "run": dict(recipe, polish=post_fit.polish_settings(joint, recipe)),
                "calib": {"polish_epoch": 0}}, polish / "best.pt")
    _polish_status(arm, 0)
    argv = ["--out-root", str(candidate), "--arm", "A", "--r55-inputs-sha256", corpus_sha,
            "--fit-settings-sha256", fit_sha, "--init-sha256", init_sha]
    with pytest.raises(ValueError, match="export temperature differs"):
        screen_export.main(argv)
    argv.extend(("--r56-initializer-package", str(served)))
    with pytest.raises(SystemExit):
        screen_export.main(argv)
    parity_args = ["--parity-data", str(extract_root), "--parity-manifest-sha256", extract_pin, history_pin,
                   "--parity-store-manifest-sha256", store_pin]
    with pytest.raises(ValueError, match="parity manifest differs"):
        screen_export.main([*argv, *parity_args[:-3], "0" * 64, *parity_args[-2:]])
    with pytest.raises(ValueError, match="parity outcome manifest differs"):
        screen_export.main([*argv, *parity_args[:-1], "0" * 64])
    assert not (arm / "export").exists()
    assert screen_export.main([*argv, *parity_args]) == 0
    package = load_unified_readout_numpy(arm / "export/cand.npz")
    assert package.metadata["note"] == "RT6-A"
    selection = heldout_loss.selection_identity(selected, unified_seq.sha256_file(selected), 0, fit_sha, init_sha)
    scores = {
        key: heldout_loss._head_result(np.array([3., 3.]), np.array([1., 2.]), np.array([1, 1]), key)
        for key in heldout_loss.LOSSES
    }
    report = {"schema": heldout_loss.A_REPORT_SCHEMA, "cluster_unit": "deal", "r55_inputs_sha256": corpus_sha,
              "baseline_sha256": init_sha, "arms": {"A": selection}, "offline_pass": {"A": True},
              "candidates": {str(selected): scores}}
    (candidate / heldout_loss.A_REPORT_NAME).write_text(json.dumps(report))
    capsys.readouterr()
    assert screen_export.main([*argv, "--arm-a-only", "--duel-words", "--baseline-sha256", init_sha]) == 0
    assert f"SHENGJI_PV_UNIFIED_SHA256={package.package_sha256}" in json.loads(capsys.readouterr().out)
    report_path = candidate / heldout_loss.A_REPORT_NAME
    scores["value"] = heldout_loss._head_result(np.array([1., 1.]), np.array([2., 2.]), np.array([1, 1]), "value")
    report["offline_pass"]["A"] = False
    report_path.write_text(json.dumps(report))
    monkeypatch.setattr(screen_export, "RT6_WAIVER_SELECTED_SHA", selection["selected_sha256"])
    monkeypatch.setattr(screen_export, "RT6_WAIVER_REPORT_SHA", unified_seq.sha256_file(report_path))
    verified = [*argv, "--arm-a-only", "--duel-words", "--baseline-sha256", init_sha]
    waiver = ["--rt6-screen-waiver", screen_export.RT6_WAIVER_WINDOW]
    with pytest.raises(ValueError, match="did not clear the offline bar"):
        screen_export.main(verified)
    with pytest.raises(ValueError, match="limited to the named RT6"):
        screen_export.main([*argv, "--duel-words", "--baseline-sha256", init_sha, *waiver])
    (arm / "export").rename(arm / "default-export")
    assert screen_export.main([*argv, *parity_args, "--arm-a-only", "--baseline-sha256", init_sha, *waiver]) == 0
    assert json.loads(capsys.readouterr().err)["offline_pass"] is False
    package = load_unified_readout_numpy(arm / "export/cand.npz")
    assert screen_export.main([*verified, *waiver]) == 0
    captured = capsys.readouterr()
    assert f"SHENGJI_PV_UNIFIED_SHA256={package.package_sha256}" in json.loads(captured.out)
    assert json.loads(captured.err)["authority"] == screen_export.RT6_WAIVER_AUTHORITY
    report_path.write_text(report_path.read_text() + "\n")
    with pytest.raises(ValueError, match="named failed read"):
        screen_export.main([*verified, *waiver])
    other = _readout_ckpt(tmp_path, seed=1)
    with pytest.raises(ValueError, match="different initializer"):
        screen_export._check_initializer(other, unified_seq.sha256_file(other), served)
