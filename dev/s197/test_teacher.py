"""Exercise sampled-cache source selection, true-world replay, publication and consumption."""
import json
from pathlib import Path
import shutil

import numpy as np
import pytest
import torch

from dev.s197 import teacher
from shengji.ai.endgame import solve_exact_endgame
from shengji.engine import fast
from shengji.train import unified_readout
from shengji.train.sparse_leaf_teacher import load_targets
from tests.test_unified_readout import _readout_ckpt
from tests.test_unified_seq import world  # noqa: F401


@pytest.mark.skipif(not fast.is_active(), reason="pricing uses the compiled solver")
@pytest.mark.parametrize("relocated", [False, True])
def test_price_sampled_shard(world, tmp_path, capsys, monkeypatch, relocated):
    cache, sidecars = tmp_path / "cache", tmp_path / "teachers"
    sidecars.mkdir()
    ckpt = _readout_ckpt(tmp_path)
    extract = tmp_path / "original"
    shutil.copytree(world["data"], extract)
    cmd = ["cache", "--data", str(extract), "--calib-data", str(extract), "--ckpt", str(ckpt),
           "--store-map", f"{extract}@{world['store']}={world['store']}",
           "--out", str(cache), "--threads", "1", "--sample-train-rows", "10000",
           "--encode-rounds-per-batch", "4", "--compress-cache"]
    assert unified_readout.main(cmd) == 0
    capsys.readouterr()
    args = ["--group", "0", "--sidecars", str(sidecars), "--max-cards", "3", "--max-nodes", "100000"]
    if relocated:
        recovered = tmp_path / "recovered"
        extract.rename(recovered)
        args += ["--extract-map", f"{extract}={recovered}"]
    reference = {}
    load = teacher.unified_seq.load_unified_part
    price = teacher._price

    def check_location(entry, *args, **kwargs):
        assert entry["dir"] == str(extract)
        assert Path(entry["path"]).parent == (recovered if relocated else extract)
        return load(entry, *args, **kwargs)

    def check_price(leaf, frames, cached, max_cards, max_nodes, labels, stats):
        if max(map(len, leaf.hands)) <= max_cards:
            points = solve_exact_endgame(leaf, max_hand_cards=max_cards, max_nodes=max_nodes).attacker_points
            for frame, ordinal in frames:
                reference[ordinal] = teacher.unified_seq.outcome_category(points, leaf.is_attacker(frame.seat))
        price(leaf, frames, cached, max_cards, max_nodes, labels, stats)

    monkeypatch.setattr(teacher, "_price", check_price)
    monkeypatch.setattr(teacher.unified_seq, "load_unified_part", check_location)
    teacher.main(args + cmd)
    report = json.loads(capsys.readouterr().out.splitlines()[-1])
    shard = cache / "train-0000.npz"
    with np.load(shard) as z:
        targets = load_targets(sidecars, shard, z)
        labelled = targets >= 0
        assert dict(zip(np.flatnonzero(labelled), targets[labelled], strict=True)) == reference
        assert labelled.sum() == report["labels"] == 4 * report["solved_positions"] > 0
        assert np.all(z["leaf_scalars"][labelled, 2] == 1)
        assert np.all(z["leaf_planes"][labelled, :4].sum(axis=(1, 2)) <= 12)
    common = ["polish", "--cache", str(cache), "--ckpt", str(ckpt), "--epochs", "1", "--threads", "1"]
    for name, weight in [("ordinary", "0"), ("distilled", "0.1")]:
        out = tmp_path / name
        assert unified_readout.main(common + ["--out", str(out), "--teacher-dir", str(sidecars),
                                              "--teacher-weight", weight]) == 0
    models = [unified_readout.load_checkpoint(tmp_path / name / "best.pt")[0].state_dict()
              for name in ("ordinary", "distilled")]
    assert any(not torch.equal(models[0][key], models[1][key])
               for key in models[0] if key.startswith("readout.value."))
    with pytest.raises(ValueError, match="selection differs"):
        teacher.main(args + cmd + ["--seed", "239"])
    if relocated:
        history = recovered / "hist/manifest.json"
        manifest = json.loads(history.read_bytes())
        history.write_text(json.dumps(manifest | {"extra": True}))
        with pytest.raises(ValueError, match="selection differs"):
            teacher.main(args + cmd)
