"""Check the matched-fit plan through the real trainer and exposure guard."""

from hashlib import sha256
import json
from pathlib import Path

import pytest

from dev.s175 import smolgen_dev_recipe as plan
from shengji.train import belief_seq as bs
from shengji.train import unified_readout as ur
from shengji.train import unified_seq as us


def write_manifest(directory: Path, **fields: object) -> str:
    directory.mkdir(parents=True)
    raw = json.dumps(fields).encode()
    (directory / "manifest.json").write_bytes(raw)
    return sha256(raw).hexdigest()


def test_same_initializer_and_budget_and_holdout_alias_refusal(tmp_path: Path) -> None:
    reserve = tmp_path / plan.RESERVE_LEG
    reserve_seed = 2_675_395_000
    pin = write_manifest(reserve / "store", seed0=reserve_seed, clusters=5_000)
    held_extracted = reserve / "rt4-extract"
    held_extracted.mkdir()
    other = tmp_path / "other-store"
    write_manifest(other, seed0=reserve_seed - 10_000, clusters=5_000)
    train = tmp_path / "train"
    selection = tmp_path / "selection"
    write_manifest(train, stores=[str(other)])
    write_manifest(selection, stores=[str(other)])
    parser = ur.build_parser()
    original = parser.parse_args(["train", "--out", "old", "--init-readout-ckpt", "small.pt",
                                  "--data", str(held_extracted), str(train),
                                  "--calib-data", str(selection), str(held_extracted),
                                  "--device", "mps", "--microbatch-rounds", "4",
                                  "--corpus-weight", f"{train}=q:0.5"])
    recipe = ur._run_identity(original)
    kwargs = {"fleet": tmp_path, "reserve_sha": pin, "initializer_sha": "a" * 64}
    matched, _ = plan.prepare_settings(recipe, **kwargs)
    argv, _ = plan.paired_commands(matched, tmp_path / "out")
    control, treatment = [ur._run_identity(parser.parse_args(argv[arm][4:]))
                          for arm in ("control", "treatment")]
    assert treatment == {**control, "smolgen_dim": 16}
    assert control["init_readout_ckpt"] == "small.pt"
    assert control["init_sha256"] == "a" * 64
    assert control["max_train_rows"] == 24_000_000
    assert (control["data"], control["calib_data"]) == ([str(train)], [str(selection)])

    alias = tmp_path / "alias"
    write_manifest(alias, stores=[str(reserve / "store")])
    with pytest.raises(ValueError, match="overlaps the reserved leg"):
        plan.prepare_settings({**recipe, "calib_data": [str(alias)]}, **kwargs)

def test_archived_store_uses_the_same_pinned_outcome_in_both_arms(tmp_path: Path) -> None:
    store = tmp_path / "store"
    sidecar = "shards/cluster-000000.json"
    rounds = [{"mirror": 0, "decisions": 2, "attacker_points": 40}]
    shard_sha = "d" * 64
    raw = json.dumps({"cluster": 0, "sha256": shard_sha, "rounds": rounds}).encode()
    pin = write_manifest(store, seed0=100, clusters=1, shards=[
        {"path": "shards/cluster-000000.jsonl", "sidecar": sidecar, "cluster": 0,
         "sha256": shard_sha, "sidecar_sha256": sha256(raw).hexdigest()},
    ])
    (store / "shards").mkdir()
    (store / sidecar).write_bytes(raw)
    alias = tmp_path / "original-key"
    alias.symlink_to(store, target_is_directory=True)
    extract = tmp_path / "extract"
    chunk = {"file": "chunk.npz", "sha256": "a" * 64, "rows": 2}
    features = write_manifest(extract, stores=[str(alias)], chunks=[{"files": {"train": chunk, "calib": chunk}}])
    write_manifest(extract / "hist", schema=bs.HIST_SCHEMA, source_extract_manifest_sha256=features,
                   files={"chunk.npz": "b" * 64})
    parser = ur.build_parser()
    recipe = ur._run_identity(parser.parse_args(["train", "--out", "old", "--init-readout-ckpt", "small.pt",
                                                 "--init-sha256", "c" * 64, "--data", str(extract), "--calib-data",
                                                 str(extract), "--microbatch-rounds", "4",
                                                 "--corpus-weight", f"{extract}=q:0.5",
                                                 "--max-train-rows", str(plan.TRAIN_ROWS)]))
    with pytest.raises(ValueError, match="missing an exact input pin"):
        plan.pin_selected_outcomes(recipe, {})
    with pytest.raises(us.UnifiedSeqError, match="outcome manifest differs"):
        plan.pin_selected_outcomes(recipe, {str(store): {"sha256": "0" * 64}})
    assert plan.pin_selected_outcomes(recipe, {str(store): {"sha256": pin}})["outcome_stores"] == 1
    commands, _ = plan.paired_commands(recipe, tmp_path / "fit")
    train = us.entries_for([str(extract)], "train")
    for argv in commands.values():
        parsed = parser.parse_args(argv[4:])
        index = ur._outcome_index(parsed, train)
        assert index.rounds(str(alias), 0, str(extract)) == rounds
