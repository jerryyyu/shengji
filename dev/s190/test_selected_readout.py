import hashlib
import json
from pathlib import Path
import sys

import pytest
import torch

root = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(root), str(root / "dev" / "s175")]

from dev.s190 import selected_readout as readout
from test_post_fit import extract, run_fit
from tests.test_unified_readout import _readout_ckpt
from tests.test_unified_seq import extract_dir, synthetic_cluster, write_store


def _hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def test_b_cache_polish_selections_reach_the_heldout_metrics(tmp_path, capsys, monkeypatch):
    fit_root, scratch = tmp_path / "fit", tmp_path / "scratch"
    fit_root.mkdir()
    scratch.mkdir()
    train = extract(tmp_path, "training", 501)
    calib = extract(tmp_path, "calibration", 511)
    init = _readout_ckpt(fit_root)
    fit, fit_argv = run_fit(fit_root, "B", init, train, calib)
    post_fit, ur = readout.post_fit, readout.ur
    for worker in range(post_fit.WORKERS):
        assert post_fit.main([*fit_argv, "--cache-worker", str(worker)]) == 0
    checkpoint = fit / "best.pt"
    fit_sha, settings_sha = _hash(checkpoint), post_fit.settings_digest(json.loads((fit / "run.json").read_text()))
    recipe = json.loads((fit / "run.json").read_text())

    epochs = {"baseline": 0, "wide": 0, "end-only": 1}
    args = ["--fit-b", str(fit), "--fit-sha256", fit_sha, "--fit-settings-sha256", settings_sha,
            "--init-sha256", _hash(init), "--scratch", str(scratch), "--max-rows", "2000", "--reply-cap", "16"]

    original_eval = ur.polish_eval
    for name, (wide, end_only) in readout.VARIANTS.items():
        # Force the selection branches while leaving the trainer and saved weights real.
        scores = iter(float(abs(i - epochs[name])) for i in range(post_fit.POLISH_EPOCHS + 1))

        def select_epoch(*eval_args, **kwargs):
            return {**original_eval(*eval_args, **kwargs), "leaf_value_end": next(scores)}

        monkeypatch.setattr(ur, "polish_eval", select_epoch)
        out = scratch / name
        assert post_fit.polish_checkpoint(checkpoint, fit / "cache", recipe, out,
                                          epochs=post_fit.POLISH_EPOCHS, lr=post_fit.POLISH_LR,
                                          threads=1, epoch_checkpoint=True, copy_initial_selection=True,
                                          double_readout_width=wide,
                                          end_of_trick_value_only=end_only) == 0
        args.extend((f"--{name}-sha256", _hash(out / "selected.pt")))

    assert not (scratch / "baseline/selected.pt").samefile(checkpoint)

    held = tmp_path / "leg09"
    store = write_store(held / "store", [synthetic_cluster(seed) for seed in range(901, 905)])
    labels = extract_dir(store, held / "rt4-extract", calib=.25, test=.25)
    args += ["--holdout", str(held), _hash(labels / "manifest.json"),
             _hash(labels / "hist/manifest.json"), _hash(store / "manifest.json")]
    capsys.readouterr()
    assert readout.main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["selected_epochs"] == epochs
    assert report["checkpoint_sha256"] == {name: _hash(scratch / name / "selected.pt") for name in epochs}
    assert report["reply_leaves"] > 0
    wide_stats = report["candidates"]["wide"]["trick_end_value"]
    assert wide_stats["candidate_nll"] == pytest.approx(wide_stats["baseline_nll"], abs=1e-6)
    end_stats = report["candidates"]["end-only"]["trick_end_value"]
    assert end_stats["candidate_nll"] != end_stats["baseline_nll"]
    for candidate in report["candidates"].values():
        assert candidate["trick_end_value"]["deals"] == 4
        assert candidate["candidate_recall_at_4"] <= 1

    def payload_opened(*_, **__):
        pytest.fail("blocked trial opened held-out payload")

    monkeypatch.setattr(readout.us, "load_unified_part", payload_opened)
    wrong_digest = args.copy()
    wrong_digest[args.index("--wide-sha256") + 1] = fit_sha
    with pytest.raises(ValueError, match="reserved checkpoint is not the terminal selection"):
        readout.main(wrong_digest)
    wrong_pin = args[:-2] + ["0" * 64, args[-1]]
    with pytest.raises(ValueError, match="held-out manifests differ"):
        readout.main(wrong_pin)

    progress = scratch / "wide" / ur.POLISH_CHECKPOINT
    original_progress = progress.read_bytes()
    wrong_cache = torch.load(progress, weights_only=True)
    wrong_cache["identity"]["cache"]["metadata"][ur.CACHE_ENCODE] = "0" * 64
    torch.save(wrong_cache, progress)
    with pytest.raises(ValueError, match="disagree on the shared cache"):
        readout.main(args)
    progress.write_bytes(original_progress)

    wrong_objective = scratch / "end-only" / "best.pt"
    wrong_state = torch.load(wrong_objective, weights_only=True)
    del wrong_state["run"]["polish"]["end_of_trick_value_only"]
    torch.save(wrong_state, wrong_objective)
    status = scratch / "end-only" / "status.log"
    lines = status.read_text().splitlines()
    wrong_digest = _hash(wrong_objective)
    lines[-1] = lines[-1].split(" sha256=")[0] + f" sha256={wrong_digest}"
    status.write_text("\n".join(lines) + "\n")
    args[args.index("--end-only-sha256") + 1] = wrong_digest
    with pytest.raises(ValueError, match="polish settings or width"):
        readout.main(args)
