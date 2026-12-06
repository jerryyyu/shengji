import hashlib
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import weakref

import pytest
import torch

root = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(root), str(root / "dev" / "s175")]

from dev.s190 import price_polish, scratch_polish, selected_readout as readout
from test_post_fit import emulate_external_volume, extract, run_fit
from tests.test_unified_readout import _readout_ckpt
from tests.test_unified_seq import extract_dir, synthetic_cluster, write_store


def _hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def test_bounded_memory_probe_flushes_unreferenced_batch_and_stops_before_next_shard(tmp_path, monkeypatch):
    ur = scratch_polish.ur
    events, refs = [], []
    monkeypatch.setattr(scratch_polish, "_memory_sampler",
                        lambda device, status: lambda phase, count: events.append((phase, count)))
    monkeypatch.setattr(torch.mps, "synchronize", lambda: events.append("sync"))

    def trim():
        assert all(ref() is None for ref in refs)
        events.append("trim")

    monkeypatch.setattr(torch.mps, "empty_cache", trim)
    monkeypatch.setattr(ur, "_polish_step", lambda *args: None)

    def produce():
        yield "shard", None
        t, weights, teacher = torch.ones(1), torch.ones(1), torch.ones(1)
        refs.extend(weakref.ref(value) for value in (t, weights, teacher))
        yield "batch", ((t,), weights, False, teacher)
        del t, weights, teacher
        yield "end", None
        pytest.fail("the bounded diagnostic read beyond its final shard")

    status = tmp_path / "status.log"
    observer = scratch_polish._shard_observer("mps", status, diagnose=True, trim=True, limit=1)
    observer("start", 7)
    opt = SimpleNamespace(param_groups=[{}])
    stats = SimpleNamespace(flush=lambda: events.append("flush"))
    args = SimpleNamespace(lr=.001)
    assert ur._polish_epoch(produce(), None, None, opt, stats, args, torch.device("cpu"), False,
                            7, 10, tmp_path / "STOP", shard_observer=observer) == (8, True)
    assert events == [("start", 7), "flush", "sync", "trim", ("shard-end", 8)]
    assert "POLISH MEMORY LIMIT completed_shards=8" in status.read_text()


@pytest.mark.parametrize(("fit_arm", "striped"), [("B", False), ("B", True), ("A", True)])
def test_cache_polish_selections_reach_the_heldout_metrics(tmp_path, capsys, monkeypatch, fit_arm, striped):
    fit_root, scratch = tmp_path / "fit", tmp_path / "scratch"
    fit_root.mkdir()
    scratch.mkdir()
    train = extract(tmp_path, "training", 501)
    calib = extract(tmp_path, "calibration", 511)
    init = _readout_ckpt(fit_root)
    fit, fit_argv = run_fit(fit_root, fit_arm, init, train, calib)
    post_fit, ur = readout.post_fit, readout.ur
    if striped:
        mount = tmp_path / "mount"
        volume_uuid = emulate_external_volume(monkeypatch, mount)
        fit_argv += ["--split-cache", str(mount), volume_uuid, "1", "1", "--compress-cache"]
        if fit_arm == "A":
            fit_argv.append("--cache-calibration-only-internal")
    for worker in range(post_fit.WORKERS):
        assert post_fit.main([*fit_argv, "--cache-worker", str(worker)]) == 0
    checkpoint = fit / "best.pt"
    fit_files = {path: _hash(path) for path in (checkpoint, fit / "status.log", fit / "run.json")}
    fit_sha, settings_sha = _hash(checkpoint), post_fit.settings_digest(json.loads((fit / "run.json").read_text()))
    cache = fit / "cache"
    cache_files = {file: _hash(file) for file in cache.iterdir() if file.is_file()}
    if striped:
        cache_files.update({file: _hash(file) for file in (mount / fit_arm).iterdir() if file.is_file()})
    cache_encode_sha = cache_files[cache / ur.CACHE_ENCODE]

    epochs = {"baseline": 0, "wide": 0, "end-only": 1}
    common = ["--fit" if fit_arm == "A" else "--fit-b", str(fit), "--fit-sha256", fit_sha, "--fit-settings-sha256", settings_sha,
              "--init-sha256", _hash(init)]
    args = [*common, "--scratch", str(scratch), "--max-rows", "2000", "--reply-cap", "16"]
    producer = [*common, "--cache-encode-sha256", cache_encode_sha, "--device", "cpu", "--threads", "1"]
    produce_args = [*producer, "--scratch", str(scratch)]
    with pytest.raises(ValueError, match="separate S190 scratch root"):
        scratch_polish.main([*producer, "--scratch", str(fit / "cache"), "--variant", "baseline"])
    with pytest.raises(ValueError, match="overlaps a fit or calibration input"):
        scratch_polish.main([*producer, "--scratch", train, "--variant", "baseline"])
    if striped:
        with pytest.raises(ValueError, match="overlaps the external RT5 cache"):
            scratch_polish.main([*producer, "--scratch", str(mount / fit_arm), "--variant", "baseline"])
    wrong_cache = produce_args.copy()
    wrong_cache[wrong_cache.index("--cache-encode-sha256") + 1] = "0" * 64
    with pytest.raises(ValueError, match="differs from its reserved digest"):
        scratch_polish.main([*wrong_cache, "--variant", "baseline"])
    assert not any(scratch.iterdir())

    if fit_arm == "A":
        capsys.readouterr()
        assert not list(cache.glob("train-*.npz"))
        prices = {}
        for variant in readout.VARIANTS:
            assert price_polish.main([*producer, "--variant", variant, "--shards", "1"]) == 0
            prices[variant] = json.loads(capsys.readouterr().out)
        baseline = prices["baseline"]
        assert prices["wide"]["body_params"] > baseline["body_params"] == prices["end-only"]["body_params"]
        for variant, price in prices.items():
            sample, = price["samples"]
            assert price["variant"] == variant and price["cache_encode_sha256"] == cache_encode_sha
            assert sample["leaves"] == baseline["samples"][0]["leaves"] > 0
            assert sample["shard"] == baseline["samples"][0]["shard"]
            assert sample["seconds"] > 0 and price["calibration_s"] > 0
        assert not any(scratch.iterdir())

    original_eval = ur.polish_eval
    memory_events = []
    monkeypatch.setattr(scratch_polish, "_memory_sampler",
                        lambda device, status: lambda phase, completed: memory_events.append((phase, completed)))
    for name in readout.VARIANTS:
        # Force the selection branches while leaving the trainer and saved weights real.
        scores = iter(float(abs(i - epochs[name])) for i in range(post_fit.POLISH_EPOCHS + 1))

        def select_epoch(*eval_args, **kwargs):
            return {**original_eval(*eval_args, **kwargs), "leaf_value_end": next(scores)}

        monkeypatch.setattr(ur, "polish_eval", select_epoch)
        out = scratch / name
        if name == "wide":
            link = os.link

            def fail_selected(source, target, *link_args, **kwargs):
                if Path(target) == out / "selected.pt":
                    raise OSError("interrupted selection fixture")
                return link(source, target, *link_args, **kwargs)

            with monkeypatch.context() as interrupted:
                interrupted.setattr(os, "link", fail_selected)
                with pytest.raises(OSError, match="interrupted selection"):
                    scratch_polish.main([*produce_args, "--variant", name])
            assert not (out / "selected.pt").exists()
            assert scratch_polish.main([*produce_args, "--variant", name, "--finish-selection"]) == 0
        else:
            diagnostic = ["--diagnose-shard-memory"] if fit_arm == "A" and name == "end-only" else []
            assert scratch_polish.main([*produce_args, "--variant", name, *diagnostic]) == 0
        selection = json.loads(capsys.readouterr().out.splitlines()[-1])
        assert selection == dict(variant=name, fit_sha256=fit_sha, cache_encode_sha256=cache_encode_sha,
                                 selected_sha256=_hash(out / "selected.pt"), selected_epoch=epochs[name])
        args.extend((f"--{name}-sha256", selection["selected_sha256"]))
    if fit_arm == "A":
        groups = json.loads((cache / "DONE.0").read_text())["groups"]
        assert memory_events == [("start", 0), *[("shard-end", i)
                                                for i in range(1, groups * post_fit.POLISH_EPOCHS + 1)]]
        _, best = ur.load_checkpoint(scratch / "end-only" / "best.pt")
        assert "diagnose_shard_memory" not in best["run"]["polish"]

    if fit_arm == "A":
        scores = iter(float(i) for i in range(post_fit.POLISH_EPOCHS + 1))
        monkeypatch.setattr(ur, "polish_eval", select_epoch)
        assert scratch_polish.main([
            *produce_args, "--variant", "combo", "--prefetch", "2", "--defer-stats", "--resident-shard",
        ]) == 0
        selected = scratch / "combo" / "selected.pt"
        selection = json.loads(capsys.readouterr().out.splitlines()[-1])
        assert selection["selected_epoch"] == 0
        assert selection["selected_sha256"] == _hash(selected) != fit_sha
        _, saved = ur.load_checkpoint(selected)
        settings = saved["run"]["polish"]
        assert settings["double_readout_width"] and settings["end_of_trick_value_only"]
        assert all(option not in settings for option in ur.POLISH_SPEED_OPTIONS)

    assert {path: _hash(path) for path in fit_files} == fit_files
    assert {path: _hash(path) for path in cache_files} == cache_files
    assert not (scratch / "baseline/selected.pt").samefile(checkpoint)

    held = tmp_path / "leg09"
    store = write_store(held / "store", [synthetic_cluster(seed) for seed in range(901, 905)])
    labels = extract_dir(store, held / "rt4-extract", calib=.25, test=.25)
    args += ["--holdout", str(held), _hash(labels / "manifest.json"),
             _hash(labels / "hist/manifest.json"), _hash(store / "manifest.json")]
    trajectories = list((store / "shards").glob("*.jsonl"))
    assert trajectories
    for path in trajectories:
        path.unlink()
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

    manifest = json.loads((store / "manifest.json").read_text())
    sidecar = store / manifest["shards"][0]["sidecar"]
    original_sidecar = sidecar.read_bytes()
    sidecar.write_bytes(original_sidecar + b" ")
    with pytest.raises(readout.us.UnifiedSeqError, match="sidecar sha256 differs"):
        readout.main(args)
    sidecar.write_bytes(original_sidecar)

    if fit_arm == "A":
        baseline_sha = _hash(scratch / "baseline/selected.pt")
        monkeypatch.setattr(readout, "SEALED_BASELINE", baseline_sha)
        lane = tmp_path / "combo-lane"
        lane.mkdir()
        launcher = lane / "arms.r5.sh"
        launcher.write_text("# synthetic supervisor\n")
        supervisor_sha = _hash(launcher)
        child_receipt = scratch / "combo.child.json"
        with child_receipt.open("w") as stream:
            stream.write(("POLISH MEMORY " + "x" * 220 + "\n") * 28_000)
            stream.write(json.dumps(selection) + "\n")
        status = lane / "arms.r5.status"
        events = [
            f"ARMS START self={supervisor_sha} pid=1",
            f"sealed baseline selected={baseline_sha}",
            f"ARM DONE-WITNESS variant=combo selected={selection['selected_sha256']}",
            "ARMS DONE-WITNESS all=combo",
            "Darkbloom RESUMED: fixture",
            "ARMS EXIT rc=0",
        ]
        combo_args = [
            *common, "--scratch", str(scratch), "--max-rows", "2000", "--reply-cap", "16",
            *args[-5:], "--combo-lane", str(lane.resolve()), "--combo-supervisor-sha256", supervisor_sha,
        ]

        def write_status(rows):
            status.write_text("".join(f"2026-01-01T00:00:00Z {event}\n" for event in rows))

        refused = [
            events[0], "ARMS ABORT census safety at dispatch", "Darkbloom RESUMED: fixture", "ARMS EXIT rc=3",
        ]
        write_status(refused + events)
        assert readout.main(combo_args) == 0
        combo = json.loads(capsys.readouterr().out)
        assert set(combo["candidates"]) == {"combo"}
        assert combo["candidates"]["combo"]["trick_end_value"]["deals"] == 4
        assert combo["candidates"]["combo"]["delta"] <= 1
        write_status(refused[:1] + ["ARM START combo", "child combo pid=42"] + refused[1:] + events)
        with pytest.raises(ValueError, match="pre-dispatch refusal"):
            readout.main(combo_args)
        write_status(events[:-2] + events[-1:])
        with pytest.raises(ValueError, match="restoration"):
            readout.main(combo_args)
        write_status(events)
        child_receipt.write_text(json.dumps(dict(selection, selected_sha256=fit_sha)))
        with pytest.raises(ValueError, match="child receipt"):
            readout.main(combo_args)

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
