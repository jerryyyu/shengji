import errno
import json
import os
from pathlib import Path
import sys

import pytest
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server" / "tests"))

from shengji.train import unified_readout as ur
from tests.test_unified_readout import _readout_ckpt
from tests.test_unified_seq import extract_dir, synthetic_cluster, write_store

import heldout_loss
import post_fit


def extract(root, name, start):
    store = write_store(root / f"{name}-store", [synthetic_cluster(seed) for seed in range(start, start + 6)])
    return str(extract_dir(store, root / name, calib=.5, test=0, task_clusters=1))


@pytest.fixture(scope="module")
def inputs(tmp_path_factory):
    root = tmp_path_factory.mktemp("post-fit")
    return root, [extract(root, name, start) for name, start in [("fit", 500), ("calib", 506), ("holdout", 512)]]


def run_fit(root, arm, init, train, calibration):
    fit = root / arm
    argv = ["train", "--data", train, "--calib-data", calibration, "--init-readout-ckpt", str(init),
            "--out", str(fit), "--epochs", "1", "--threads", "1", "--loader-threads", "1",
            "--rounds-per-batch", "2", "--buffer-chunks", "1", "--calib-rows", "32",
            "--corpus-weight", f"{train}=value:0.5,reply:2"]
    assert ur.main(argv) == 0
    return fit, ["--fit", str(fit), "--arm", arm, "--fit-settings-sha256",
                 post_fit.settings_digest(ur._run_identity(ur.build_parser().parse_args(argv))),
                 "--init-sha256", ur.us.sha256_file(init), "--cache-sample-rows", "1000", "--device", "cpu"]


def test_real_fit_cache_selection_and_heldout_consumer(inputs, capsys, monkeypatch):
    root, (train, calibration, heldout) = inputs
    init = _readout_ckpt(root)
    checkpoints = []
    for seed, arm in enumerate(("A", "B")):
        fit, argv = run_fit(root, arm, _readout_ckpt(root, seed=seed), train, calibration)
        for worker in range(post_fit.WORKERS):
            assert post_fit.main(argv + ["--cache-worker", str(worker)]) == 0
        encode_path = fit / "cache" / ur.CACHE_ENCODE
        encode = json.loads(encode_path.read_text())
        assert encode["rounds_per_batch"] == (ur.CACHE_DEFAULT_ENCODE_ROUNDS if arm == "A" else post_fit.MEDIUM_ENCODE_ROUNDS)
        assert encode["sample"]["receipt"]["cap_rows"] == 1000
        assert len(encode["calibration"]) == 64
        selected = fit / "polish" / "selected.pt"
        if arm == "B":
            original_link = os.link

            def interrupted_link(source, target, *args, **kwargs):
                if target == selected:
                    raise OSError(errno.EINTR, "interrupted selection")
                return original_link(source, target, *args, **kwargs)

            with monkeypatch.context() as patch:
                patch.setattr(os, "link", interrupted_link)
                with pytest.raises(OSError, match="interrupted selection"):
                    post_fit.main(argv + ["--polish"])
            assert not selected.exists()
            status = selected.parent / "status.log"
            before = status.read_bytes()
            assert post_fit.main(argv + ["--finish-selection"]) == 0
            assert status.read_bytes() == before
        else:
            assert post_fit.main(argv + ["--polish"]) == 0
        polish_path = fit / "polish" / "best.pt"
        polished = torch.load(polish_path, weights_only=True)
        assert polished["run"]["polish"]["epochs"] == 8 and polished["run"]["polish"]["lr"] == 1e-3
        winner = polish_path if polished["calib"]["polish_epoch"] else fit / "best.pt"
        assert selected.samefile(winner)
        consumed, payload = heldout_loss._load_matched_candidate(
            selected, argv[argv.index("--fit-settings-sha256") + 1], argv[argv.index("--init-sha256") + 1],
        )
        assert payload["run"] == torch.load(winner, weights_only=True)["run"]
        assert consumed.config == polished["config"]
        checkpoints += ["--candidate", str(selected)]

    baseline = torch.load(init, weights_only=True)
    baseline["run"] = {"data": [train], "calib_data": [calibration]}
    torch.save(baseline, init)
    capsys.readouterr()
    heldout_loss.main(["--baseline", str(init), *checkpoints, "--data", heldout])
    report = json.loads(capsys.readouterr().out)
    assert list(report["candidates"]) == checkpoints[1::2]
    for candidate in report["candidates"].values():
        assert all(head["deals"] >= 2 for head in candidate.values())


def test_refuses_incomplete_foreign_and_stale_cache(inputs):
    root, (train, calibration, _) = inputs
    case = root / "refusals"
    fit, argv = run_fit(case, "A", _readout_ckpt(root, seed=2), train, calibration)
    bad_init = list(argv)
    bad_init[bad_init.index("--init-sha256") + 1] = "0" * 64
    with pytest.raises(ValueError, match="pinned initializer"):
        post_fit.main(bad_init + ["--cache-worker", "0"])

    assert post_fit.main(argv + ["--cache-worker", "0"]) == 0
    with pytest.raises(FileNotFoundError, match="worker-1.lock"):
        post_fit.main(argv + ["--polish"])
    for worker in (1, 2):
        assert post_fit.main(argv + ["--cache-worker", str(worker)]) == 0
    marker = fit / "cache" / ur.CACHE_ENCODE
    encode = json.loads(marker.read_text())
    marker.write_text(json.dumps(dict(encode, calibration="0" * 64)))
    with pytest.raises(ValueError, match="cache does not match"):
        post_fit.main(argv + ["--polish"])
    marker.write_text(json.dumps(encode))
    with (fit / "best.pt").open("ab") as out:
        out.write(b"foreign bytes")
    with pytest.raises(ValueError, match="trainer terminal"):
        post_fit.main(argv + ["--polish"])
    assert not (fit / "polish").exists()
