import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from shengji.train import unified_readout as ur

import matched_recipe
from post_fit import settings_digest
import post_fit_plan
from warm_start import initialize


@pytest.mark.parametrize("script", ["matched_recipe", "heldout_loss", "post_fit", "post_fit_plan", "screen_export", "screen_duel", "screen_seal", "smolgen_dev_loss"])
def test_planned_scripts_start_with_safe_path(script, tmp_path):
    root = Path(__file__).resolve().parents[2]
    path = root / "dev/s175" / f"{script}.py"
    env = dict(os.environ, PYTHONPATH=str(root / "server"), PYTHONSAFEPATH="1")
    subprocess.run([sys.executable, "-B", str(path), "--help"], env=env, cwd=tmp_path,
                   capture_output=True, text=True, check=True)


@pytest.fixture(scope="module")
def initializers(tmp_path_factory):
    packages = Path.home() / "model-vault" / "rt4-r55"
    if not packages.is_dir():
        pytest.skip("release 55 package pair required")
    root = tmp_path_factory.mktemp("matched-recipe")
    small, medium = root / "small.pt", root / "medium.pt"
    initialize(packages, small)
    initialize(packages, medium, medium_seed=175)
    return small, medium


@pytest.mark.parametrize(("device", "microbatch_rounds"), [
    ("cpu", None),
    ("mps", 4),
])
def test_both_trainer_commands_share_mix_and_exclude_final_legs(
    tmp_path, initializers, device, microbatch_rounds,
):
    small, medium = initializers
    legacy = str(tmp_path / "legacy")
    calibration = str(tmp_path / "baseline-calibration")
    base_args = ur.build_parser().parse_args(["train", "--data", legacy, "--calib-data", calibration,
                                              "--init-readout-ckpt", "rt4.pt", "--out", "old",
                                              "--rounds-per-batch", "16",
                                              "--corpus-weight", f"{legacy}=q:0.5"])
    base = ur._run_identity(base_args)
    split_cache = [str(tmp_path / "external"), "2F94AE89-D930-3DA1-AD63-FFD2B87B8D9F", "3", "2"]
    plan = matched_recipe.build_plan(base, tmp_path, initializers, tmp_path / "out", device, cache_sample_rows=500,
                                     suit_aug=device == "mps", smolgen_dim=32 if device == "mps" else 0,
                                     compress_cache=device == "mps",
                                     split_cache=split_cache if device == "mps" else None,
                                     cache_internal_stride=6 if device == "mps" else None)
    assert len(plan["r55_fit"]) == 48 and len(set(plan["r55_fit"] + plan["r55_heldout"])) == 50
    assert len(set(plan["init_sha256"].values())) == 2
    assert "heldout_comparison" not in plan

    identities = []
    for label, args in plan["arms"].items():
        parsed = ur.build_parser().parse_args(args)
        identity = ur._run_identity(parsed)
        assert parsed.out == str(tmp_path / "out" / label)
        assert parsed.rounds_per_batch == identity["rounds_per_batch"] == 16
        assert parsed.microbatch_rounds == identity.get("microbatch_rounds") == microbatch_rounds
        assert ("microbatch_rounds" in identity) is (device == "mps")
        assert identity.get("suit_aug") is (True if device == "mps" else None)
        assert identity.get("smolgen_dim") == (32 if device == "mps" else None)
        fit_digest = settings_digest(identity)
        assert identity.pop("init_readout_ckpt") == str(small if label == "A" else medium)
        assert not set(plan["r55_heldout"]) & set(parsed.data + parsed.calib_data)
        post = ["dev/s175/post_fit.py", "--fit", str(tmp_path / "out" / label), "--arm", label,
                "--fit-settings-sha256", fit_digest, "--init-sha256", plan["init_sha256"][label],
                "--cache-sample-rows", "500", "--device", device]
        if device == "mps":
            post.extend(["--compress-cache", "--split-cache", *split_cache, "--cache-internal-stride", "6"])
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


def test_plan_refuses_stride_without_split_or_below_two(tmp_path):
    args = ({}, tmp_path, (), tmp_path / "out", "mps")
    with pytest.raises(ValueError, match="requires --split-cache"):
        matched_recipe.build_plan(*args, cache_sample_rows=500, cache_internal_stride=6)
    with pytest.raises(ValueError, match="requires --split-cache"):
        matched_recipe.build_plan(*args, cache_sample_rows=500, cache_calibration_only_internal=True)
    with pytest.raises(ValueError, match="without a stride"):
        matched_recipe.build_plan(*args, cache_sample_rows=500, cache_calibration_only_internal=True,
                                  cache_internal_stride=9, split_cache=["unused"] * 4)
    with pytest.raises(ValueError, match="integer at least 2"):
        matched_recipe.build_plan(*args, cache_sample_rows=500, cache_internal_stride=1,
                                  split_cache=[str(tmp_path / "external"), "2F94AE89-D930-3DA1-AD63-FFD2B87B8D9F", "3", "2"])


def test_post_fit_plan_refuses_stale_input_and_aliased_arm_roots(tmp_path):
    source = tmp_path / "fit-plan.json"
    source.write_text(json.dumps({
        "fit_settings": {arm: dict(calib_data=["calib"], init_readout_ckpt=f"{arm}.pt") for arm in ("A", "B")},
        "init_sha256": {"A": "a" * 64, "B": "b" * 64},
    }))
    output = tmp_path / "actual-fit"
    digest = ur.us.sha256_file(source)
    with pytest.raises(ValueError, match="cache sample row cap"):
        post_fit_plan.build_plan(source, digest, output, cache_sample_rows=0)
    with pytest.raises(ValueError, match="pinned source"):
        post_fit_plan.build_plan(source, "0" * 64, output, cache_sample_rows=500)
    assert not output.exists()

    output.mkdir()
    (output / "A").mkdir()
    (output / "B").symlink_to(output / "A")
    with pytest.raises(ValueError, match="distinct and disjoint"):
        post_fit_plan.build_plan(source, digest, output, cache_sample_rows=500)


@pytest.mark.parametrize("bad_dim", [-1, True])
def test_matched_recipe_refuses_invalid_smolgen_dim(tmp_path, bad_dim):
    # matched_recipe refuses negative or bool smolgen_dim before reading inputs.
    with pytest.raises(ValueError, match="smolgen_dim must be a non-negative integer"):
        matched_recipe.build_plan({}, tmp_path, [], tmp_path / "out", "cpu", smolgen_dim=bad_dim)
