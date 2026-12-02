import hashlib
from itertools import count
import json
from pathlib import Path
import sys

import numpy as np
import torch

from shengji.ai.unified_readout_numpy import UnifiedReadoutNumpy
from shengji.train import unified_readout as ur

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server" / "tests"))
from tests.test_unified_readout import _readout_ckpt
from tests.test_unified_seq import _loaded, world

import leaf_timing


def test_pinned_export_and_polish_cache_reach_served_fused_value(world, tmp_path, capsys, monkeypatch):
    baseline = _readout_ckpt(tmp_path)
    model, saved = ur.load_checkpoint(baseline)
    candidate = tmp_path / "wide.pt"
    wide = ur._double_readout_width(model)
    torch.save({**saved, "config": wide.config, "model": wide.state_dict()}, candidate)
    arm_args = []
    for name, checkpoint in (("--baseline", baseline), ("--candidate", candidate)):
        path = checkpoint.with_suffix(".npz")
        assert ur.main(["export", "--ckpt", str(checkpoint), "--out", str(path), "--temperature", "1"]) == 0
        arm_args += [name, str(path), json.loads(capsys.readouterr().out)["sha256"]]

    parts, _ = _loaded(world)
    cache = tmp_path / "cache.npz"
    np.savez(cache, **ur.cache_arrays(model, parts, rounds_per_batch=2))
    pin = hashlib.sha256(cache.read_bytes()).hexdigest()
    values = {}
    calls = []
    original = UnifiedReadoutNumpy.leaf_value_probs_fused

    def scored(self, fused, planes, scalars):
        result = original(self, fused, planes, scalars)
        key = (planes.tobytes(), scalars.tobytes())
        calls.append((self.package_sha256, len(planes)))
        assert np.all(scalars[:, 2] == 1)
        assert np.all(np.any(planes[:, :4 * 54], axis=1))
        np.testing.assert_allclose(values.setdefault(key, result), result, atol=1e-6, rtol=0)
        return result

    monkeypatch.setattr(UnifiedReadoutNumpy, "leaf_value_probs_fused", scored)
    monkeypatch.setattr(leaf_timing, "perf_counter_ns", count(0, 100).__next__)
    args = [*arm_args, "--cache-shard", str(cache), pin, "--frames", "2",
            "--repeats", "2", "--batch-size", "1", "--batch-size", "4"]
    assert leaf_timing.main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["cache_sha256"] == pin
    assert report["baseline_sha256"] == arm_args[2]
    assert report["candidate_sha256"] == arm_args[5]
    assert report["stem_setup_timings"]["paired_ns"] == [[100, 100], [100, 100]]
    expected_order = [arm_args[2], arm_args[5], arm_args[2], arm_args[5], arm_args[5], arm_args[2]]
    assert calls == [(digest, batch) for batch in (1, 4) for digest in expected_order for _ in range(2)]
    for size in ("1", "4"):
        block = report["timings_by_batch_size"][size]
        assert block["paired_ns"] == [[100, 100], [100, 100]]
        assert block["candidate_over_baseline_median"] == 1

    args[8] = "0" * 64
    assert leaf_timing.main(args) == 2
    error = capsys.readouterr()
    assert not error.out and "cache shard digest differs" in error.err
