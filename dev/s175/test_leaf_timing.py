import hashlib
from itertools import count
import json
import os
from pathlib import Path
import platform
import socket
import subprocess
import sys

import numpy as np
import pytest
import torch

from shengji.ai.unified_readout_numpy import UnifiedReadoutNumpy, load_unified_readout_numpy
from shengji.train import unified_readout as ur

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server" / "tests"))
from tests.test_unified_readout import _readout_ckpt
from tests.test_unified_seq import _loaded, world

import leaf_timing


@pytest.fixture
def pinned_inputs(world, tmp_path, capsys):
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
    return arm_args, cache, pin


def test_pinned_export_and_polish_cache_reach_served_fused_value(pinned_inputs, capsys, monkeypatch):
    arm_args, cache, pin = pinned_inputs
    baseline = load_unified_readout_numpy(*arm_args[1:3])
    candidate = load_unified_readout_numpy(*arm_args[4:6])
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
    options = {"frames": 2, "repeats": 2, "batch_sizes": [1, 4]}
    report = leaf_timing.compare(baseline, candidate, cache, pin, **options)
    assert report["cache_sha256"] == pin
    assert report["baseline_sha256"] == arm_args[2]
    assert report["candidate_sha256"] == arm_args[5]
    assert report["stem_setup_timings"]["paired_ns"] == [[100, 100], [100, 100]]
    expected_order = [arm_args[2], arm_args[5], arm_args[2], arm_args[5], arm_args[5], arm_args[2]]
    assert calls == [(digest, batch) for batch in (1, 4) for digest in expected_order for _ in range(2)]
    for size in (1, 4):
        block = report["timings_by_batch_size"][size]
        assert block["paired_ns"] == [[100, 100], [100, 100]]
        assert block["candidate_over_baseline_median"] == 1

    with pytest.raises(ValueError, match="cache shard digest differs"):
        leaf_timing.compare(baseline, candidate, cache, "0" * 64, **options)

    args = [*arm_args, "--cache-shard", str(cache), pin, "--max-load5", "2", "--batch-size", "1"]
    assert leaf_timing.main(args) == 2
    error = capsys.readouterr()
    assert not error.out and "before NumPy is imported" in error.err


def test_paired_tail_and_ratio_statistics(monkeypatch):
    # A/B in the first repeat takes 10/20 ns. B/A in the second takes 30/40 ns.
    times = iter([0, 10, 10, 30, 30, 60, 60, 100])
    monkeypatch.setattr(leaf_timing, "perf_counter_ns", lambda: next(times))
    report = leaf_timing._paired_timings(lambda _: None, 2)
    assert report["paired_ns"] == [[10, 20], [40, 30]]
    assert report["baseline_p99_ns"] == pytest.approx(39.7)
    assert report["candidate_p99_ns"] == pytest.approx(29.9)
    assert report["candidate_over_baseline_median"] == 1
    assert report["median_paired_candidate_over_baseline"] == pytest.approx(1.375)


def test_fresh_cli_fixes_threads_before_numpy_and_refuses_load(pinned_inputs, tmp_path):
    arm_args, cache, pin = pinned_inputs
    (tmp_path / "sitecustomize.py").write_text("""
import importlib.abc
from itertools import count
import os
import sys
import time

loads = iter(map(float, os.environ["TEST_LOAD5"].split(",")))
os.getloadavg = lambda: (0., next(loads), 0.)
time.perf_counter_ns = count(0, 100).__next__

class BeforeNumpy(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname == "numpy":
            for name in os.environ["TEST_THREAD_VARS"].split(","):
                assert os.environ[name] == "2", (name, os.environ[name])
        return None

sys.meta_path.insert(0, BeforeNumpy())
""")
    root = Path(__file__).resolve().parents[2]
    cli = [sys.executable, "-m", "dev.s175.leaf_timing", *arm_args, "--cache-shard", str(cache), pin,
           "--frames", "2", "--batch-size", "1", "--threads", "2", "--max-load5", "2"]
    env = {**os.environ, **dict.fromkeys(leaf_timing.THREAD_ENV, "79"),
           "TEST_THREAD_VARS": ",".join(leaf_timing.THREAD_ENV),
           "PYTHONPATH": os.pathsep.join(map(str, (tmp_path, root / "server", root)))}

    def run(loads):
        return subprocess.run(cli, cwd=root, env={**env, "TEST_LOAD5": loads},
                              capture_output=True, text=True, timeout=20)

    result = run("1,2")
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert (report["host"], report["python_version"], report["threads"]) == (
        socket.gethostname(), platform.python_version(), 2,
    )
    assert report["thread_env"] == dict.fromkeys(leaf_timing.THREAD_ENV, "2")
    assert report["load5"] == [1, 2] and report["max_load5"] == 2
    assert report["repeats"] == len(report["timings_by_batch_size"]["1"]["paired_ns"]) == 100
    assert report["sample_unit"] == "total over all frames per arm and repeat"

    for values, phase in (("3,1", "starting"), ("1,3", "ending")):
        result = run(values)
        assert result.returncode == 2 and not result.stdout
        assert f"{phase} load5 3 exceeds ceiling 2" in result.stderr
