import os
import sys
from pathlib import Path

import pytest
import torch

from scripts.sz2_export_parity import measure_parity
from shengji import releases
from shengji.train import unified_readout as ur
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server" / "tests"))
from test_unified_readout_device import make_data

from warm_start import initialize


@pytest.mark.parametrize("seed,width", [(None, 192), (175, 288)])
def test_production_warm_start_through_joint_trainer(tmp_path, seed, width):
    packages = Path(os.environ.get("S175_PACKAGE_DIR", Path.home() / "model-vault" / "rt4-r55"))
    if not packages.is_dir():
        pytest.skip("release 55 package pair required")
    init = tmp_path / "init.pt"
    initialize(packages, init, medium_seed=seed)
    model, saved = ur.load_checkpoint(init)
    assert model.trunk.config["d"] == width
    manifest = releases.load(55)["packages"]
    assert saved["initialization"]["belief_sha256"] == manifest["ut-rt4-belief-35e225cf"]["sha256"]
    unified = manifest["ut-rt4-e2951d35"]
    assert saved["initialization"]["unified_sha256"] == unified["sha256"]
    data = make_data(tmp_path)
    parity = measure_parity(init, packages / unified["basename"], str(data), 12, root_heads=True)
    assert parity["rows"] == 12 and parity["parity"] == "OK", parity
    print(f"warm width {width} max absolute logit error: {parity['max_abs_diff']}")
    assert set(parity["max_abs_diff"]) == {"belief", "outcome", "policy", "value", "reply"}
    assert ur.main(["train", "--init-readout-ckpt", str(init), "--data", str(data),
                    "--out", str(tmp_path / "fit"), "--threads", "1", "--loader-threads", "1",
                    "--rounds-per-batch", "1", "--epochs", "1", "--buffer-chunks", "1",
                    "--report-buffer", "1", "--pause-at-report"]) == 7
    after = torch.load(tmp_path / "fit" / "checkpoint.pt", weights_only=False, map_location="cpu")["model"]
    before = model.state_dict()
    for layer in ("trunk.x_logits", "trunk.encoder", "q_head", "p_head", "readout.value", "readout.reply"):
        assert any(not torch.equal(after[k], before[k]) for k in before if k.startswith(layer)), layer
