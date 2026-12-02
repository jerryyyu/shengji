import json
import subprocess
import threading

import pytest

import capacity_timing
from test_post_fit import _readout_ckpt, inputs, run_fit, us


def frozen_capacity(tmp_path, inputs):
    _, (train, calibration, _) = inputs
    fit_root = tmp_path / "canonical"
    fit_root.mkdir()
    initializer = _readout_ckpt(fit_root, seed=23)
    fit, _ = run_fit(fit_root, "A", initializer, train, calibration)
    recipe = json.loads((fit / "run.json").read_text())
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(dict(
        fit_settings=dict.fromkeys(("A", "B"), recipe),
        init_sha256=dict.fromkeys(("A", "B"), us.sha256_file(initializer)),
    )))
    external_root = tmp_path / "external"
    external = external_root / "A"
    external.mkdir(parents=True)
    output = tmp_path / "internal"
    output.mkdir()
    full = tmp_path / "full-external"
    full.mkdir()
    split = (str(external_root), "2F94AE89-D930-3DA1-AD63-FFD2B87B8D9F", "2", "1")
    args = plan_path, us.sha256_file(plan_path), fit_root
    kwargs = dict(arm="A", capacity_out=output, full_external_root=full, cache_sample_rows=4000,
                  split_cache=split, compress_cache=True, calibration_only_internal=True)
    return args, kwargs, fit, output, external


# Run the actual worker entry point against a fixture on one physical device.
WORKER_FIXTURE = """
from pathlib import Path
import sys

script = sys.argv[1]
sys.path.insert(0, str(Path(script).parent))
sys.argv = sys.argv[1:]
import post_fit
import sz2_cache_arm
import sz2_polish_arm
from shengji.train import unified_readout

post_fit.check_cache_storage = lambda *args: None
unified_readout._require_separate_cache_device = lambda *args: None
sz2_cache_arm.GROUP_CHUNKS = 1
sz2_polish_arm.GROUP_CHUNKS = 1
raise SystemExit(post_fit.main())
"""


@pytest.mark.parametrize("mode", ["normal", "recover", "invalid"])
def test_real_capacity_commands_produce_timings(inputs, tmp_path, monkeypatch, capfd, mode):
    args, kwargs, fit, output, external = frozen_capacity(tmp_path, inputs)
    prior = {p.name: p.read_bytes() for p in fit.iterdir() if p.is_file()}
    real_run = subprocess.run
    concurrent = threading.Barrier(3)
    commands = []

    def fixture_call(argv, **options):
        assert argv[2] == str(capacity_timing.POST_FIT)
        commands.append(argv[-2:])
        if argv[-2] == "--cache-worker":
            concurrent.wait(timeout=5)
        completed = real_run([*argv[:2], "-c", WORKER_FIXTURE, *argv[2:]], **options)
        if argv[-1] == "--polish":
            if mode == "recover":
                (output / "polish/selected.pt").unlink()
            elif mode == "invalid":
                (output / "cache/DONE.0").unlink()
        return completed

    monkeypatch.setattr(capacity_timing.subprocess, "run", fixture_call)
    monkeypatch.setattr(capacity_timing.capacity_report.ur, "_require_separate_cache_device", lambda *args: None)
    monkeypatch.setattr(capacity_timing.capacity_report.sz2_cache_arm, "GROUP_CHUNKS", 1)
    argv = [
        "--fit-plan", str(args[0]), "--fit-plan-sha256", args[1], "--fit-root", str(args[2]),
        "--capacity-arm", kwargs["arm"], "--capacity-out", str(output),
        "--full-external-root", str(kwargs["full_external_root"]),
        "--cache-sample-rows", str(kwargs["cache_sample_rows"]), "--split-cache", *kwargs["split_cache"],
        "--compress-cache", "--cache-calibration-only-internal",
    ]
    capfd.readouterr()
    if mode == "invalid":
        with pytest.raises(ValueError, match="all worker receipts"):
            capacity_timing.main(argv)
        assert capfd.readouterr().out == ""
        assert (output / "polish/selected.pt").is_file()
        return
    assert capacity_timing.main(argv) == 0
    timing = json.loads(capfd.readouterr().out)
    assert timing["fit_plan_sha256"] == args[1]
    assert timing["fit_sha256"] == us.sha256_file(fit / "best.pt")
    assert timing["arm"] == "A" and timing["sample"]["cap_rows"] == 4000
    assert timing["capacity_out"] == str(output) and timing["placement"]["external"] == str(external)
    assert timing["cache_wall_seconds"] > 0 and timing["polish"]["wall_seconds"] > 0
    assert timing["external"]["train_rows"] == timing["sample"]["rows"] > 0
    assert timing["external"]["train_bytes"] == sum(p.stat().st_size for p in external.glob("train-*.npz"))
    assert timing["internal"]["train_rows"] == 0 and timing["calibration"]["rows"] > 0
    if mode == "recover":
        assert timing["selection_recovery_seconds"] > 0
    else:
        assert timing["selection_recovery_seconds"] is None
    assert sorted(commands[:3]) == [["--cache-worker", str(i)] for i in range(3)]
    expected_stages = ["--polish", "--finish-selection"] if mode == "recover" else ["--polish"]
    assert [command[-1] for command in commands[3:]] == expected_stages
    assert sorted(p.name for p in (output / "cache").glob("DONE.*")) == [f"DONE.{i}" for i in range(3)]
    assert list(external.glob("train-*.npz"))
    assert not list((output / "cache").glob("train-*.npz"))
    assert "POLISH EPOCH 8 " in (output / "polish/status.log").read_text()
    assert (output / "polish/selected.pt").is_file()
    assert {p.name: p.read_bytes() for p in fit.iterdir() if p.is_file()} == prior

    with pytest.raises(ValueError, match="two empty scratch directories"):
        capacity_timing.measure(*args, **kwargs)
    assert len(commands) == 3 + len(expected_stages)


def test_failed_worker_preserves_partial_scratch_and_skips_polish(inputs, tmp_path, monkeypatch):
    args, kwargs, _, output, external = frozen_capacity(tmp_path, inputs)
    calls = []

    def interrupted_worker(argv):
        assert argv[-2] == "--cache-worker"
        calls.append(argv[-1])
        if argv[-1] == "1":
            raise subprocess.CalledProcessError(3, argv)
        (external / f"partial-{argv[-1]}").touch()

    monkeypatch.setattr(capacity_timing, "_run_stage", interrupted_worker)
    with pytest.raises(subprocess.CalledProcessError) as failed:
        capacity_timing.measure(*args, **kwargs)
    assert failed.value.returncode == 3
    assert sorted(calls) == ["0", "1", "2"]
    assert sorted(p.name for p in external.iterdir()) == ["partial-0", "partial-2"]
    assert not (output / "polish").exists()
