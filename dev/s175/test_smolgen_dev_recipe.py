"""Check the matched-fit plan through the real trainer and exposure guard."""

from hashlib import sha256
import json
from pathlib import Path

import pytest

from dev.s175 import smolgen_dev_recipe as plan
from shengji.train import unified_readout as ur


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
    kwargs = {"fleet": tmp_path, "reserve_sha": pin, "initializer_sha": "a" * 64, "output": tmp_path / "out"}
    result = plan.build_plan(recipe, **kwargs)
    control, treatment = [ur._run_identity(parser.parse_args(result["argv"][arm][4:]))
                          for arm in ("control", "treatment")]
    assert treatment == {**control, "smolgen_dim": 16}
    assert control["init_readout_ckpt"] == "small.pt"
    assert control["init_sha256"] == "a" * 64
    assert control["max_train_rows"] == 24_000_000
    assert (control["data"], control["calib_data"]) == ([str(train)], [str(selection)])

    alias = tmp_path / "alias"
    write_manifest(alias, stores=[str(reserve / "store")])
    with pytest.raises(ValueError, match="overlaps the reserved leg"):
        plan.build_plan({**recipe, "calib_data": [str(alias)]}, **kwargs)
