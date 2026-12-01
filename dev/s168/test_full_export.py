import hashlib
import json
from pathlib import Path

import pytest

import fit_inputs
import full_export
from shengji.ai import belief_numpy, unified_readout_numpy
from shengji.train import belief_seq, unified_slots


def test_completed_fit_publishes_matching_serving_packages(tmp_path, monkeypatch, capsys):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "server" / "tests"))
    from test_belief_seq_eval_rows import build_extract
    from test_unified_serving import _random_pair

    fleet = tmp_path / "fleet"
    source = []
    legs = []
    for leg in fit_inputs.LEGS:
        root = fleet / fit_inputs._leg(leg)
        extract = root / "rt4-extract"
        build_extract(root, sampler=False, splits=("train", "train", "calib")).rename(extract)
        source.append(str(extract))
        names = ("manifest.json", "hist/manifest.json")
        manifests = {name: hashlib.sha256((extract / name).read_bytes()).hexdigest() for name in names}
        legs.append(dict(leg=leg, manifests=manifests))
    plan = tmp_path / "plan.json"
    raw = json.dumps(dict(schema=fit_inputs.SCHEMA, fit_legs=legs)).encode()
    plan.write_bytes(raw)

    package_dir = tmp_path / "models"
    package_dir.mkdir()
    inputs = _random_pair(package_dir)
    belief, belief_sha = inputs["belief"]
    unified, unified_sha = inputs["unified"]
    env = {
        "SHENGJI_PV_UNIFIED_CKPT": f"/data/{Path(unified).name}",
        "SHENGJI_PV_UNIFIED_SHA256": unified_sha,
        "SHENGJI_PV_BELIEF_CKPT": f"/data/{Path(belief).name}",
        "SHENGJI_PV_BELIEF_SHA256": belief_sha,
    }
    monkeypatch.setattr(full_export.releases, "load", lambda release: {"env": env})
    train = ["train", "--data", *source, "--init", belief, "--init-sha256", belief_sha,
             "--belief-head-only", "--eval-rows", "all", "--epochs", "1", "--threads", "2"]
    fit = tmp_path / "fit"
    assert belief_seq.main([*train, "--out", str(fit)]) == 0
    capacity = tmp_path / "capacity"
    assert belief_seq.main([*train, "--out", str(capacity), "--max-train-rows", "32000"]) == 0
    capsys.readouterr()

    out = tmp_path / "candidate"
    cli = ["--fleet", str(fleet), "--plan", str(plan), "--plan-sha256", hashlib.sha256(raw).hexdigest(),
           "--package-dir", str(package_dir), "--out", str(out)]
    trainer_status = fit / "status.log"
    completed = trainer_status.read_bytes()
    trainer_status.write_bytes(b"\n".join(completed.splitlines()[:-1]) + b"\n")
    with pytest.raises(ValueError, match="final TRAIN DONE"):
        full_export.main([*cli, "--fit", str(fit)])
    assert not out.exists()

    trainer_status.write_bytes(completed)
    with pytest.raises(ValueError, match="row-capped checkpoint"):
        full_export.main([*cli, "--fit", str(capacity)])
    assert not out.exists()

    for name, selection in (("subsampled", ["--row-frac", "0.75"]),
                            ("excluded", ["--exclude-seed-window", "3000:3001"])):
        partial = tmp_path / name
        assert belief_seq.main([*train, "--out", str(partial), *selection]) == 0
        with pytest.raises(ValueError, match="full row selection"):
            full_export.main([*cli, "--fit", str(partial)])
        assert not out.exists()
        if name == "subsampled":
            with pytest.raises(belief_seq.BeliefSeqError, match="row fraction differs"):
                belief_seq.main([*train, "--out", str(partial)])
    capsys.readouterr()

    assert full_export.main([*cli, "--fit", str(fit)]) == 0
    pair = json.loads(capsys.readouterr().out)
    assert pair["unified"]["path"] == str(out / "unified.npz")
    assert pair["belief"]["path"] == str(out / "belief.npz")
    candidate = unified_readout_numpy.load_unified_readout_numpy(**pair["unified"])
    proposal = belief_numpy.load_belief_numpy(**pair["belief"])
    unified_slots.shared_trunk_belief(proposal, candidate)

    with pytest.raises(FileExistsError):
        full_export.main([*cli, "--fit", str(fit)])
    assert all(hashlib.sha256(Path(item["path"]).read_bytes()).hexdigest() == item["sha256"]
               for item in pair.values())
