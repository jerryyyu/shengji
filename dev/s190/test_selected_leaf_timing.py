import hashlib
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest

root = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(root), str(root / "dev" / "s175")]

from dev.s175 import leaf_timing as timing
from dev.s190 import leaf_timing, scratch_polish, selected_readout
from test_post_fit import extract, run_fit
from tests.test_unified_readout import _readout_ckpt


def _hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@pytest.mark.parametrize("candidate", ["wide", "combo"])
def test_scratch_selections_feed_the_existing_leaf_timer(tmp_path, capsys, monkeypatch, candidate):
    fit_root, scratch = tmp_path / "fit", tmp_path / "scratch"
    fit_root.mkdir()
    scratch.mkdir()
    train = extract(tmp_path, "training", 501)
    calib = extract(tmp_path, "calibration", 511)
    init = _readout_ckpt(fit_root)
    fit_b, fit_argv = run_fit(fit_root, "A", init, train, calib)
    post_fit, ur = selected_readout.post_fit, selected_readout.ur
    for worker in range(post_fit.WORKERS):
        assert post_fit.main([*fit_argv, "--cache-worker", str(worker)]) == 0
    cache = fit_b / "cache"
    shard = cache / "train-0000.npz"
    pin = _hash(shard)
    common = ["--fit", str(fit_b), "--fit-sha256", _hash(fit_b / "best.pt"),
              "--fit-settings-sha256", post_fit.settings_digest(json.loads((fit_b / "run.json").read_text())),
              "--init-sha256", _hash(init), "--scratch", str(scratch)]
    producer = [*common, "--cache-encode-sha256", _hash(cache / ur.CACHE_ENCODE),
                "--device", "cpu", "--threads", "1"]
    original_eval = ur.polish_eval

    for arm in ("baseline", candidate):
        scores = iter(range(post_fit.POLISH_EPOCHS + 1))

        def keep_initial(*args, **kwargs):
            return {**original_eval(*args, **kwargs), "leaf_value_end": float(next(scores))}

        monkeypatch.setattr(ur, "polish_eval", keep_initial)
        assert scratch_polish.main([*producer, "--variant", arm]) == 0
    capsys.readouterr()

    # Time only the fixture's measured work using the normal timing CLI's
    # fresh interpreter and deterministic clock.
    (tmp_path / "sitecustomize.py").write_text("""
from itertools import count
import os
import time

os.getloadavg = lambda: (0., 0., 0.)
time.perf_counter_ns = count(0, 100).__next__
""")
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(map(str, (tmp_path, root / "server", root))))
    baseline_sha = _hash(scratch / "baseline/selected.pt")
    wide_sha = _hash(scratch / candidate / "selected.pt")
    args = [*common, "--variant", candidate, "--baseline-sha256", baseline_sha,
            "--candidate-sha256", wide_sha, "--cache-shard", str(shard), pin,
            "--temperature", "1", "--batch-size", "1", "--batch-size", "4",
            "--frames", "2", "--repeats", "2", "--threads", "1", "--max-load5", "1"]
    subprocess_run = leaf_timing.subprocess.run
    timed = []

    def inspect_exports(command, **kwargs):
        from shengji.ai.unified_readout_numpy import load_unified_readout_numpy

        assert command[1:3] == ["-m", "dev.s175.leaf_timing"]
        baseline, wide = [load_unified_readout_numpy(*command[command.index(flag) + 1:][:2])
                          for flag in ("--baseline", "--candidate")]
        assert baseline.metadata["source_checkpoint_sha256"] == baseline_sha
        assert wide.metadata["source_checkpoint_sha256"] == wide_sha
        arch = baseline.config["readout"]
        assert wide.config["readout"]["width"] == 2 * arch["width"]
        rows = timing._cache_rows(shard, pin, 2, dp=arch["dp"], dc=arch["dc"])
        for context, planes, scalars in rows:
            values = [model.leaf_value_probs_fused(model.fused_stem(context), planes[None], scalars[None])
                      for model in (baseline, wide)]
            np.testing.assert_allclose(*values, atol=1e-6, rtol=0)
        timed.append((baseline.package_sha256, wide.package_sha256))
        return subprocess_run(command, **kwargs)

    # Leave the producer's subprocess helpers alone.
    monkeypatch.setattr(leaf_timing, "subprocess", SimpleNamespace(run=inspect_exports))
    assert leaf_timing.main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "DIAGNOSTIC"
    assert report["selected_sha256"] == {"baseline": baseline_sha, candidate: wide_sha}
    assert report["selected_epochs"] == {"baseline": 0, candidate: 0}
    assert timed == [(report["baseline_sha256"], report["candidate_sha256"])]
    for arm, package in zip(("baseline", candidate), timed[0]):
        proof = report["leaf_parity"][arm]
        assert proof["parity"] == "OK" and proof["rows"] == 2 and proof["package"] == package
        assert set(proof["max_abs_diff"]) == {"value_probs", "reply_logits"}
        assert all(0 <= diff < proof["tolerance"] for diff in proof["max_abs_diff"].values())
    assert report["cache_sha256"] == pin
    assert report["thread_env"] == dict.fromkeys(timing.THREAD_ENV, "1")
    for size in ("1", "4"):
        samples = report["timings_by_batch_size"][size]
        assert samples["paired_ns"] == [[100, 100], [100, 100]]
        assert samples["candidate_p90_ns"] == 100

    wrong = args.copy()
    wrong[wrong.index("--candidate-sha256") + 1] = baseline_sha
    assert leaf_timing.main(wrong) == 2
    assert "reserved checkpoint is not the terminal selection" in capsys.readouterr().err
    off_cache = tmp_path / shard.name
    off_cache.write_bytes(shard.read_bytes())
    wrong = args.copy()
    wrong[wrong.index("--cache-shard") + 1] = str(off_cache)
    assert leaf_timing.main(wrong) == 2
    assert "timed shard is outside the matched RT5 cache" in capsys.readouterr().err

    from shengji.ai import unified_readout_numpy as rn

    export = leaf_timing._package

    def corrupt_wide_export(*args):
        package, digest = export(*args)
        if args[3] != candidate:
            return package, digest
        model = rn.load_unified_readout_numpy(package, digest)
        weights = dict(model.r)
        bias = weights[f"{head}.bias"].copy()
        bias[0] += 10
        weights[f"{head}.bias"] = bias
        altered = package.with_name("altered.npz")
        return altered, rn.save_package(altered, model.config, model.trunk.w, model.h,
                                        weights, model.metadata)

    monkeypatch.setattr(leaf_timing, "_package", corrupt_wide_export)
    for head, metric in (("value", "value_probs"), ("reply", "reply_logits")):
        assert leaf_timing.main(args) == 2
        captured = capsys.readouterr()
        assert not captured.out and f"leaf parity exceeds tolerance for {metric}" in captured.err
    assert len(timed) == 1
    assert _hash(shard) == pin
    assert {path.name for path in scratch.iterdir()} == {"baseline", candidate}
