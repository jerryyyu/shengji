import json
from pathlib import Path

import pytest

import fit_capacity
import fit_inputs
from shengji.train import belief_seq


def test_real_capacity_fit_publishes_only_a_complete_receipt(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "server" / "tests"))
    from test_belief_seq_eval_rows import build_extract
    from test_unified_serving import _random_pair

    fleet = tmp_path / "fleet"
    models = fleet / "claude-s170-v1" / "inputs"
    models.mkdir(parents=True)
    belief, digest = _random_pair(models)["belief"]
    Path(belief).rename(models / "ut-rt4-belief-35e225cf.npz")
    monkeypatch.setattr(fit_capacity, "BELIEF_SHA256", digest)

    extracts = []
    for leg in fit_inputs.LEGS:
        root = fleet / fit_inputs._leg(leg)
        splits = ("train", "train", "calib") if leg == 1 else ("train", "calib")
        extract = root / "rt4-extract"
        build_extract(root, sampler=False, splits=splits).rename(extract)
        extracts.append(str(extract))
    train_entries = belief_seq.extract_entries(extracts, "train")
    capacity = tmp_path / "rehearsal"

    receipt = fit_capacity.run_capacity(fleet, capacity)
    assert json.loads((capacity / "capacity.json").read_text()) == receipt
    assert receipt["status"] == "DONE"
    assert receipt["selected_chunks"] == len(train_entries) == 9
    assert receipt["selected_rows"] == sum(entry["rows"] for entry in train_entries)
    assert receipt["buffer_checkpoint_writes"] == 1
    assert receipt["checkpoint_writes"] == 2
    assert receipt["elapsed_seconds"] > 0
    assert receipt["trainer_peak_rss_bytes"] > 0
    assert receipt["free_disk_before_bytes"] > 0
    assert receipt["free_disk_after_bytes"] > 0

    best = capacity / "best.pt"
    import torch

    settings = torch.load(best, map_location="meta", weights_only=True)["args"]
    assert settings["data"] == extracts
    assert settings["init_sha256"] == digest
    assert settings["belief_head_only"] and settings["eval_rows"] == "all"
    assert settings["max_train_rows"] == 32_000
    assert settings["calib_rows"] == 60_000
    assert settings["save_every"] == 0
    assert not list(capacity.glob("*.npz"))

    with pytest.raises(FileExistsError):
        fit_capacity.run_capacity(fleet, capacity)
    assert json.loads((capacity / "capacity.json").read_text()) == receipt

    status = capacity / "status.log"
    original = status.read_text()
    status.write_text("\n".join(original.splitlines()[:-1]) + "\n")
    with pytest.raises(ValueError):
        fit_capacity.training_progress(capacity, fleet)

    status.write_text(original)
    best.rename(capacity / "interrupted.pt")
    with pytest.raises(ValueError):
        fit_capacity.training_progress(capacity, fleet)


def test_interrupted_trainer_keeps_partial_output_without_a_receipt(tmp_path, monkeypatch):
    def interrupted_trainer(fleet, out):
        return [fit_capacity.sys.executable, "-c",
                "import sys; from pathlib import Path; "
                "Path(sys.argv[1], 'checkpoint.pt').write_bytes(b'partial'); sys.exit(3)",
                str(out)]

    capacity = tmp_path / "interrupted"
    monkeypatch.setattr(fit_capacity, "train_argv", interrupted_trainer)
    with pytest.raises(ValueError, match="trainer exited with status 3"):
        fit_capacity.run_capacity(tmp_path, capacity)

    assert (capacity / "checkpoint.pt").read_bytes() == b"partial"
    assert not (capacity / "capacity.json").exists()
