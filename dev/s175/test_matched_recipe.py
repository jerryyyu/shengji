from pathlib import Path

import pytest

from shengji.train import unified_readout as ur

import matched_recipe
from post_fit import settings_digest
from warm_start import initialize


def test_both_trainer_commands_share_mix_and_exclude_final_legs(tmp_path):
    packages = Path.home() / "model-vault" / "rt4-r55"
    if not packages.is_dir():
        pytest.skip("release 55 package pair required")
    small, medium = tmp_path / "small.pt", tmp_path / "medium.pt"
    initialize(packages, small)
    initialize(packages, medium, medium_seed=175)
    legacy = str(tmp_path / "legacy")
    calibration = str(tmp_path / "baseline-calibration")
    base_args = ur.build_parser().parse_args(["train", "--data", legacy, "--calib-data", calibration,
                                              "--init-readout-ckpt", "rt4.pt", "--out", "old",
                                              "--corpus-weight", f"{legacy}=q:0.5"])
    base = ur._run_identity(base_args)
    plan = matched_recipe.build_plan(base, tmp_path, [small, medium], tmp_path / "out", "cpu", cache_sample_rows=500)
    assert len(plan["r55_fit"]) == 48 and len(set(plan["r55_fit"] + plan["r55_heldout"])) == 50
    assert len(set(plan["init_sha256"].values())) == 2
    comparison = plan["heldout_comparison"]
    assert comparison == [
        "dev/s175/heldout_loss.py", "--baseline", str(small),
        "--candidate", str(tmp_path / "out/A/polish/selected.pt"),
        "--candidate", str(tmp_path / "out/B/polish/selected.pt"),
        "--data", *plan["r55_heldout"],
        *(token for mapping in base["store_map"] for token in ("--store-map", mapping)),
    ]
    identities = []
    for label, args in plan["arms"].items():
        parsed = ur.build_parser().parse_args(args)
        identity = ur._run_identity(parsed)
        assert parsed.out == str(tmp_path / "out" / label)
        fit_digest = settings_digest(identity)
        assert identity.pop("init_readout_ckpt") == str(small if label == "A" else medium)
        assert not set(plan["r55_heldout"]) & set(parsed.data + parsed.calib_data)
        post = ["dev/s175/post_fit.py", "--fit", str(tmp_path / "out" / label), "--arm", label,
                "--fit-settings-sha256", fit_digest, "--init-sha256", plan["init_sha256"][label],
                "--cache-sample-rows", "500", "--device", "cpu"]
        assert plan["cache_partitions"][label] == [post + ["--cache-worker", str(i)] for i in range(3)]
        assert plan["polish"][label] == post + ["--polish"]
        assert plan["finish_polish_selection"][label] == post + ["--finish-selection"]
        entries = [{"dir": d} for d in parsed.data]
        ur.weight_entries(entries, ur.parse_corpus_weights(parsed.corpus_weight))
        assert entries[0]["corpus_w"] == [1, .5, 1, 1, 1]
        assert all(e["corpus_w"] == [1, 1, 2, 1, 2] for e in entries[1:])
        identities.append(identity)
    assert identities[0] == identities[1]
    with pytest.raises(ValueError, match="wrong production initializer"):
        matched_recipe.build_plan(base, tmp_path, [medium, small], tmp_path / "out", "cpu")
