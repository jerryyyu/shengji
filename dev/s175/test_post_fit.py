import errno
import json
import os
import plistlib
import subprocess
from pathlib import Path
import sys
from types import SimpleNamespace
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import numpy as np
import pytest
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server" / "tests"))

from shengji.ai.belief_numpy import load_belief_numpy
from shengji.ai.heuristic import HeuristicBot
from shengji.ai.unified_readout_numpy import load_unified_readout_numpy
from shengji.train import belief_seq as bs, unified_readout as ur, unified_seq as us
from tests.test_unified_readout import _readout_ckpt
from tests.test_unified_seq import _declare_leg_fixture, extract_dir, synthetic_cluster, write_store

import capacity_report
import declare_play_control as play_control
import heldout_loss
import post_fit
import post_fit_plan
import r55_fit_inputs
import screen_duel
import screen_export
import rt4m_cache
import sz2_cache_arm
import sz2_polish_arm
from sz2_export_arm import PARITY_REQUEST


def extract(root, name, start, deals=6):
    store = write_store(root / f"{name}-store", [synthetic_cluster(seed) for seed in range(start, start + deals)])
    return str(extract_dir(store, root / name, calib=.33 if name == "fit" else .5, test=0, task_clusters=1))


@pytest.fixture(scope="module")
def inputs(tmp_path_factory):
    root = tmp_path_factory.mktemp("post-fit")
    return root, [extract(root, "fit", 500, deals=12), extract(root, "calib", 512), extract(root, "holdout", 518)]


def run_fit(root, arm, init, train, calibration):
    fit = root / arm
    argv = ["train", "--data", train, "--calib-data", calibration, "--init-readout-ckpt", str(init),
            "--out", str(fit), "--epochs", "1", "--threads", "1", "--loader-threads", "1",
            "--rounds-per-batch", "2", "--buffer-chunks", "1", "--calib-rows", "32",
            "--corpus-weight", f"{train}=value:0.5,reply:2"]
    assert ur.main(argv) == 0
    return fit, ["--fit", str(fit), "--arm", arm, "--fit-settings-sha256",
                 post_fit.settings_digest(ur._run_identity(ur.build_parser().parse_args(argv))),
                 "--init-sha256", ur.us.sha256_file(init), "--cache-sample-rows", "2000", "--device", "cpu"]


def test_declare_off_play_control_uses_same_sealed_deals_and_refuses_label_overlap(tmp_path, capsys):
    def seeded_extract(root, start, count, calib):
        store = write_store(root / "store", [synthetic_cluster(seed) for seed in range(start, start + count)],
                            seed0=start, seeded=True)
        return extract_dir(store, root / "rt4-extract", calib=calib, task_clusters=1)

    train = seeded_extract(tmp_path / "train", 500, 9, .4)
    calib = seeded_extract(tmp_path / "calib", 520, 6, .5)
    reserve = tmp_path / "reserved"
    holdout = seeded_extract(reserve, 540, 4, .25)
    initializer = _readout_ckpt(tmp_path)
    digest = us.sha256_file(initializer)
    label_args, _ = _declare_leg_fixture(tmp_path, train)
    argv = ["train", "--data", str(train), "--calib-data", str(calib), "--init-readout-ckpt", str(initializer),
            "--init-sha256", digest, "--threads", "1", "--loader-threads", "1", "--epochs", "1",
            "--rounds-per-batch", "2", "--buffer-chunks", "1", "--report-buffer", "1"]
    preview = tmp_path / "preview"
    assert ur.main([*argv, "--out", str(preview), "--preview-epoch-updates", "--preview-repeat-seed", "9"]) == 0
    planned = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert planned["repeat_seed"] == 9 and planned["control_seed"] != 9
    assert planned["calibration_chunks"] == len(us.entries_for([str(calib)], "calib"))
    updates, = planned["expected_epoch_updates"]
    assert updates == len(us.entries_for([str(train)], "train"))
    assert not preview.exists()
    argv.extend(("--expected-epoch-updates", str(updates)))
    control, joint = tmp_path / "control", tmp_path / "joint"
    short = tmp_path / "short"
    assert ur.main([*argv, "--out", str(short), "--max-steps", "1"]) == 1
    assert "executed 1 optimizer updates" in (short / "status.log").read_text()
    assert not (short / "best.pt").exists()
    assert ur.main([*argv, "--out", str(control), "--pause-at-report"]) == 7
    assert ur.main([*argv, "--out", str(control)]) == 0
    assert ur.main([*argv, "--out", str(joint), *label_args]) == 0
    control_run, joint_run = [json.loads((root / "run.json").read_text()) for root in (control, joint)]
    report = tmp_path / "play-control.json"
    hold = tmp_path / "HOLD"
    compare = ["--control", str(control), post_fit.settings_digest(control_run),
               "--joint", str(joint), post_fit.settings_digest(joint_run), "--init-sha256", digest,
               "--expected-epoch-updates", str(updates),
               "--holdout", str(reserve), us.sha256_file(holdout / "manifest.json"),
               us.sha256_file(holdout / "hist/manifest.json"), us.sha256_file(reserve / "store/manifest.json"),
               "--max-rows", "4000", "--hold", str(hold), "--report", str(report)]
    with pytest.raises(SystemExit, match="2"):
        play_control.main([*compare, "--max-loss-increase", "belief", "0"])
    assert not report.exists()

    def loss_bounds(bound):
        return [arg for head in heldout_loss.LOSSES for arg in ("--max-loss-increase", head, bound)]

    with pytest.raises(SystemExit, match="2"):
        play_control.main([*compare, *loss_bounds("nan")])
    assert not report.exists()
    bounded = [*compare, *loss_bounds("10")]
    hold.touch()
    with pytest.raises(ValueError, match="HOLD"):
        play_control.main(bounded)
    hold.unlink()
    wrong = bounded.copy()
    wrong[wrong.index("--expected-epoch-updates") + 1] = str(updates + 1)
    with pytest.raises(ValueError, match="predeclared optimizer update schedule"):
        play_control.main(wrong)
    for path in (reserve / "store/shards").glob("*.jsonl"):
        path.unlink()
    assert play_control.main(bounded) == 0
    result = json.loads(report.read_text())
    assert result["optimizer_updates_per_epoch"] == [updates]
    assert result["control_selected_updates"] == result["joint_selected_updates"] == updates
    assert result["deals"] == 4 and result["losses"].keys() == heldout_loss.LOSSES.keys()
    assert result["joint_sha256"] == us.sha256_file(joint / "best.pt")
    assert result["play_loss_gate"] == {
        "status": "PASS", "max_loss_increase": dict.fromkeys(heldout_loss.LOSSES, 10.0),
        "passed_by_head": dict.fromkeys(heldout_loss.LOSSES, True),
    }
    failed_report = report.with_name("play-control-fail.json")
    assert play_control.main([*compare[:-1], str(failed_report), *loss_bounds("0")]) == 0
    strict_result = json.loads(failed_report.read_text())
    assert strict_result["play_loss_gate"]["status"] == "FAIL"
    assert strict_result["play_loss_gate"]["passed_by_head"] == {
        head: loss["delta_ci95"][1] <= 0 for head, loss in result["losses"].items()
    }
    repeat = tmp_path / "control-repeat"
    assert ur.main([*argv, "--out", str(repeat), "--seed", "9"]) == 0
    repeat_run = json.loads((repeat / "run.json").read_text())
    repeat_report = report.with_name("noise.json")
    noise_args = compare.copy()
    slot = noise_args.index("--joint")
    noise_args[slot:slot + 3] = ["--control-repeat", str(repeat), post_fit.settings_digest(repeat_run)]
    noise_args[-1] = str(repeat_report)
    assert play_control.main(noise_args) == 0
    noise = json.loads(repeat_report.read_text())
    assert noise["schema"] == "shengji-rt6-control-seed-repeat-v1"
    assert noise["repeat_seed"] == 9 and noise["control_seed"] != 9
    assert noise["control_sha256"] == result["control_sha256"]
    assert noise["holdout_pins"] == result["holdout_pins"]
    assert noise["margins"].keys() == noise["losses"].keys() == result["losses"].keys()
    for head, margin in noise["margins"].items():
        lower, upper = margin["bootstrap_ci95"]
        assert margin["max_loss_increase"] == max(2 * abs(noise["losses"][head]["delta"]), (upper - lower) / 2)

    qualified = report.with_name("play-control-from-repeat.json")
    noise_sha = us.sha256_file(repeat_report)
    qualification_args = [*compare[:-1], str(qualified), "--noise-report", str(repeat_report), noise_sha]
    assert play_control.main(qualification_args) == 0
    gate = json.loads(qualified.read_text())["play_loss_gate"]
    assert gate["noise_report_sha256"] == noise_sha
    assert gate["max_loss_increase"] == {
        head: margin["max_loss_increase"] for head, margin in noise["margins"].items()
    }
    assert gate["passed_by_head"] == {
        head: result["losses"][head]["delta_ci95"][1] <= bound
        for head, bound in gate["max_loss_increase"].items()
    }

    unused_joint = qualification_args.copy()
    unused_joint[unused_joint.index("--joint") + 1] = str(tmp_path / "unused-joint")
    unused_report = report.with_name("must-not-publish.json")
    unused_joint[unused_joint.index("--report") + 1] = str(unused_report)
    with pytest.raises(ValueError, match="input seal differs"):
        play_control.main([*unused_joint[:-1], "0" * 64])
    foreign = report.with_name("foreign-noise.json")
    foreign.write_text(json.dumps(dict(noise, holdout_pins={})))
    with pytest.raises(ValueError, match="differs from the frozen control or holdout"):
        play_control.main([*unused_joint[:-2], str(foreign), us.sha256_file(foreign)])
    inconsistent = report.with_name("inconsistent-noise.json")
    changed = dict(noise["margins"])
    changed["belief"] = dict(changed["belief"], max_loss_increase=changed["belief"]["max_loss_increase"] + 1)
    inconsistent.write_text(json.dumps(dict(noise, margins=changed)))
    with pytest.raises(ValueError, match="invalid seed-repeat bound"):
        play_control.main([*unused_joint[:-2], str(inconsistent), us.sha256_file(inconsistent)])
    assert not unused_report.exists()

    capped = dict(control_run, calib_rows=1)
    first = us.calibration_entries([str(calib)], max_rows=1, seed=capped["seed"])
    other_seed = next(seed for seed in range(20)
                      if us.calibration_entries([str(calib)], max_rows=1, seed=seed) != first)
    with pytest.raises(ValueError, match="changed selected training or calibration chunks"):
        play_control._check_seed_repeat(capped, dict(capped, seed=other_seed))
    with pytest.raises(ValueError, match="changed selected training or calibration chunks"):
        ur.main([*argv, "--out", str(preview), "--calib-rows", "1", "--preview-epoch-updates",
                 "--preview-repeat-seed", str(other_seed)])
    assert not preview.exists()

    historical = tmp_path / "r55-checkpoint.json"
    historical.write_text(json.dumps(dict(legs=[dict(start=539, stop=541)])))
    declare = dict(joint_run["declare"], r55_prefix=["root", str(historical), us.sha256_file(historical)])
    with pytest.raises(ValueError, match="overlaps"):
        play_control._check_exposure(control_run, declare, [(540, 544)], lambda: None)


def emulate_external_volume(monkeypatch, mount):
    uuid = "2F94AE89-D930-3DA1-AD63-FFD2B87B8D9F"
    mount.mkdir()
    stat = Path.stat
    is_mount = Path.is_mount

    def external_stat(path, **kwargs):
        st = stat(path, **kwargs)
        if path == mount or path.is_relative_to(mount):
            data = {key: getattr(st, key) for key in dir(st) if key.startswith("st_")}
            return SimpleNamespace(**dict(data, st_dev=st.st_dev + 1))
        return st

    def diskutil(command, **kwargs):
        assert command == ["/usr/sbin/diskutil", "info", "-plist", uuid]
        return SimpleNamespace(returncode=0, stdout=plistlib.dumps(dict(VolumeUUID=uuid, MountPoint=str(mount))))

    monkeypatch.setattr(Path, "stat", external_stat)
    monkeypatch.setattr(Path, "is_mount", lambda path: path == mount or is_mount(path))
    monkeypatch.setattr(rt4m_cache, "subprocess", SimpleNamespace(run=diskutil))
    return uuid


@pytest.mark.parametrize("paired", (False, True), ids=("export", "paired"))
def test_real_fit_cache_selection_and_consumers(inputs, capsys, monkeypatch, paired):
    root, (train, calibration, heldout) = inputs
    if paired:
        directories = os.environ.get("S175_SCREEN_PACKAGE_DIRS")
        if not directories:
            pytest.skip("set S175_SCREEN_PACKAGE_DIRS to the release 55 package directories")
        root = root / "paired"
        root.mkdir()
    mount = root / "test-volume"
    uuid = emulate_external_volume(monkeypatch, mount)
    monkeypatch.setattr(sz2_cache_arm, "GROUP_CHUNKS", 1)
    monkeypatch.setattr(sz2_polish_arm, "GROUP_CHUNKS", 1)
    checkpoints = []
    input_pin = "d" * 64
    r55_fit_inputs.bind_fit(root, input_pin)
    calibration_entry = us.entries_for([calibration], "calib")[0]
    part = us.load_unified_part(calibration_entry, bs._Verified(), us.OutcomeIndex())
    _, rows = next(bs.round_batches(part, 8, None))
    monkeypatch.setattr(screen_export, "PARITY_DATA", Path(calibration))
    monkeypatch.setattr(screen_export, "PARITY_ROWS", min(PARITY_REQUEST, len(rows)))
    commands, selections = {}, {}
    internal_stride = 3 if paired else 6
    fits = {}
    frozen = {"init_sha256": {}, "fit_settings": {}}
    for seed, arm in enumerate(("A", "B")):
        initializer = _readout_ckpt(root, seed=seed)
        saved = torch.load(initializer, weights_only=True)
        saved["initialization"] = {"belief_temperature": screen_export.TEMPERATURE}
        torch.save(saved, initializer)
        fit, expected_argv = run_fit(root, arm, initializer, train, calibration)
        fits[arm] = initializer, fit, expected_argv
        frozen["init_sha256"][arm] = us.sha256_file(initializer)
        frozen["fit_settings"][arm] = json.loads((fit / "run.json").read_text())
    frozen["fit_commands"] = {arm: ["--out-root", str(root / "original-fit-path")] for arm in fits}
    fit_plan = root / "fit-plan.json"
    fit_plan.write_text(json.dumps(frozen))
    plan_sha = us.sha256_file(fit_plan)
    for arm, (initializer, fit, expected_argv) in fits.items():
        plan_args = ["--fit-plan", str(fit_plan), "--fit-plan-sha256", plan_sha,
                     "--fit-root", str(root), "--cache-sample-rows", "2000"]
        if arm == "A" and paired:
            split_args = ["--compress-cache", "--split-cache", str(mount / "cache"), uuid, "2", "1",
                          "--cache-calibration-only-internal"]
            plan_args.extend(split_args)
            expected_argv.extend(split_args)
        if arm == "B":
            split_args = ["--compress-cache", "--split-cache", str(mount / "cache"), uuid, "2", "1"]
            if internal_stride != 3:
                split_args.extend(["--cache-internal-stride", str(internal_stride)])
            plan_args.extend(split_args)
            expected_argv.extend(split_args)
        result = subprocess.run([sys.executable, "-BP", post_fit_plan.__file__, *plan_args],
                                capture_output=True, text=True, check=True)
        rendered = json.loads(result.stdout)
        assert rendered["fit_plan_sha256"] == plan_sha == us.sha256_file(fit_plan)
        assert rendered["cache_partitions"][arm] == [
            ["dev/s175/post_fit.py", *expected_argv, "--cache-worker", str(worker)]
            for worker in range(post_fit.WORKERS)
        ]
        polish = rendered["polish"][arm][1:]
        assert polish == expected_argv + ["--polish"]
        finish_selection = rendered["finish_polish_selection"][arm][1:]
        assert finish_selection == expected_argv + ["--finish-selection"]
        argv = polish[:-1]
        for worker in range(post_fit.WORKERS):
            cmd = rendered["cache_partitions"][arm][worker][1:]
            if arm == "B" and worker in (0, 2):
                destination = fit / "cache" if worker == 0 else mount / "cache" / arm
                previous = destination / ("calib-0000.npz" if worker == 0 else "train-0001.npz")
                floor = 1 if worker == 0 else 2

                def available(path):
                    assert path == destination
                    free = floor * 2**30 - int(previous.exists())
                    return SimpleNamespace(free=free)

                with monkeypatch.context() as patch:
                    patch.setattr(ur, "shutil", SimpleNamespace(disk_usage=available))
                    with pytest.raises(ur.UnifiedReadoutError, match=f"required {floor} GiB free"):
                        post_fit.main(cmd)
                assert previous.exists() and not (destination / f"train-{worker:04d}.npz").exists()
                assert not list(destination.glob(".*.tmp.npz"))
                assert not (fit / "cache" / f"DONE.{worker}").exists()
                stamp = previous.stat().st_mtime_ns
                assert post_fit.main(cmd) == 0
                assert previous.stat().st_mtime_ns == stamp
            else:
                assert post_fit.main(cmd) == 0
        encode_path = fit / "cache" / ur.CACHE_ENCODE
        encode = json.loads(encode_path.read_text())
        assert encode["rounds_per_batch"] == (ur.CACHE_DEFAULT_ENCODE_ROUNDS if arm == "A" else post_fit.MEDIUM_ENCODE_ROUNDS)
        assert encode["sample"]["receipt"]["cap_rows"] == 2000
        assert len(encode["calibration"]) == 64
        if arm == "A" and paired:
            assert encode["placement"]["layout"] == "calibration-only-internal"
            assert sorted(path.name for path in encode_path.parent.glob("*.npz")) == ["calib-0000.npz"]
            assert (mount / "cache" / arm / "train-0000.npz").is_file()
        if arm == "B":
            checkpoint, recipe, _ = post_fit.fit_inputs(fit, argv[argv.index("--fit-settings-sha256") + 1],
                                                        us.sha256_file(initializer))
            reference = root / "raw-reference"
            for worker in range(post_fit.WORKERS):
                assert post_fit.write_partition(checkpoint, reference, recipe, worker, sample_rows=2000,
                                                use_recipe_calibration=True,
                                                encode_rounds=post_fit.MEDIUM_ENCODE_ROUNDS) == 0
            shards = sorted(path.name for path in reference.glob("*.npz"))
            local, external = encode_path.parent, mount / "cache" / arm
            assert "train-0006.npz" in shards
            local_shards = {path.name for path in local.glob("*.npz")}
            assert {"calib-0000.npz", "train-0000.npz", "train-0006.npz"} <= local_shards
            assert ("train-0003.npz" in local_shards) is (internal_stride == 3)
            assert {"train-0001.npz", "train-0002.npz"} <= {path.name for path in external.glob("*.npz")}
            assert shards == sorted(path.name for directory in (local, external) for path in directory.glob("*.npz"))
            assert json.loads((external / ur.CACHE_ENCODE).read_text()) == encode
            assert encode["placement"]["volume_uuid"] == uuid
            if internal_stride == 3:
                assert encode["placement"] == dict(layout="two-of-three-external", local=str(local),
                                                   external=str(external), volume_uuid=uuid)
            else:
                assert encode["placement"]["internal_stride"] == 6
            for name in shards:
                parent = local if (local / name).is_file() else external
                with ZipFile(reference / name) as raw, ZipFile(parent / name) as packed:
                    assert raw.namelist() == packed.namelist()
                    for member in raw.namelist():
                        assert raw.getinfo(member).compress_type == ZIP_STORED
                        assert packed.getinfo(member).compress_type == ZIP_DEFLATED
                        assert raw.read(member) == packed.read(member)
            cache_command = argv + ["--cache-worker", "1"]
            no_codec = [word for word in argv if word != "--compress-cache"]
            with pytest.raises(ur.UnifiedReadoutError, match="compression differs"):
                post_fit.main(no_codec + ["--cache-worker", "0"])
            with pytest.raises(ur.UnifiedReadoutError, match="shard placement differs"):
                post_fit.main(argv[:argv.index("--split-cache")] + ["--cache-worker", "1"])
            changed_stride = argv.copy()
            if internal_stride == 3:
                changed_stride.extend(["--cache-internal-stride", "6"])
            else:
                changed_stride[changed_stride.index("--cache-internal-stride") + 1] = "3"
            for stage in (["--cache-worker", "1"], ["--polish"]):
                with pytest.raises(ur.UnifiedReadoutError, match="shard placement differs"):
                    post_fit.main(changed_stride + stage)
            foreign = argv.copy()
            foreign[foreign.index("--split-cache") + 1] = str(mount / "other-cache")
            with pytest.raises(ur.UnifiedReadoutError, match="shard placement differs"):
                post_fit.main(foreign + ["--cache-worker", "1"])
            with monkeypatch.context() as patch:
                def refuse_reencode(*args, **kwargs):
                    pytest.fail("a completed cache worker re-encoded a shard")

                patch.setattr(ur, "cache_arrays", refuse_reencode)
                assert post_fit.main(cache_command) == 0
                if internal_stride == 3:
                    assert post_fit.main(cache_command + ["--cache-internal-stride", "3"]) == 0

            source = external / "train-0001.npz"
            moved = local / source.name
            os.link(source, moved)
            with pytest.raises(ur.UnifiedReadoutError, match="invalid striped cache shard placement"):
                post_fit.main(argv + ["--polish"])
            moved.unlink()
            source.rename(moved)
            with pytest.raises(ur.UnifiedReadoutError, match="invalid striped cache shard placement"):
                post_fit.main(cache_command)
            unavailable = external / "unavailable.npz"
            moved.rename(unavailable)
            with pytest.raises(ValueError, match="incomplete dense cache"):
                post_fit.main(argv + ["--polish"])
            unavailable.rename(source)
            without_stripes = post_fit.polish_argv(checkpoint, local, root / "direct-polish",
                                                  epochs=post_fit.POLISH_EPOCHS, lr=post_fit.POLISH_LR,
                                                  device="cpu", epoch_checkpoint=True)
            with pytest.raises(ur.UnifiedReadoutError, match="shard placement differs"):
                ur.main(without_stripes)
        selected = fit / "polish" / "selected.pt"
        if arm == "B":
            original_save = ur._save_polish_checkpoint

            def interrupted_epoch(path, payload):
                original_save(path, payload)
                if payload["epoch"] == 1:
                    assert payload["identity"]["cache"]["files"]["train-0001.npz"][0] == external.stat().st_dev
                    raise InterruptedError("after first polish epoch")

            with monkeypatch.context() as patch:
                patch.setattr(ur, "_save_polish_checkpoint", interrupted_epoch)
                with pytest.raises(InterruptedError, match="after first polish epoch"):
                    post_fit.main(argv + ["--polish"])

            original_link = os.link

            def interrupted_link(source, target, *args, **kwargs):
                if target == selected:
                    raise OSError(errno.EINTR, "interrupted selection")
                return original_link(source, target, *args, **kwargs)

            with monkeypatch.context() as patch:
                patch.setattr(os, "link", interrupted_link)
                with pytest.raises(OSError, match="interrupted selection"):
                    post_fit.main(polish)
            assert not selected.exists()
            status = selected.parent / "status.log"
            before = status.read_bytes()
            assert b"POLISH RESUME completed_epochs=1" in before
            assert post_fit.main(finish_selection) == 0
            assert status.read_bytes() == before
        else:
            assert post_fit.main(polish) == 0
        polish_path = fit / "polish" / "best.pt"
        polished = torch.load(polish_path, weights_only=True)
        assert polished["run"]["polish"]["epochs"] == 8 and polished["run"]["polish"]["lr"] == 1e-3
        if arm == "B":
            reference_polish = root / "raw-reference-polish"
            assert sz2_polish_arm.polish_checkpoint(checkpoint, reference, recipe, reference_polish,
                                                   epochs=post_fit.POLISH_EPOCHS, lr=post_fit.POLISH_LR,
                                                   epoch_checkpoint=True) == 0
            reference_model = torch.load(reference_polish / "best.pt", weights_only=True)
            assert reference_model["calib"] == polished["calib"]
            for key, tensor in reference_model["model"].items():
                assert torch.equal(tensor, polished["model"][key])
        winner = polish_path if polished["calib"]["polish_epoch"] else fit / "best.pt"
        assert selected.samefile(winner)
        consumed, payload, digest, epoch = heldout_loss.load_matched_candidate(
            selected, argv[argv.index("--fit-settings-sha256") + 1], argv[argv.index("--init-sha256") + 1],
        )
        assert payload["run"] == torch.load(winner, weights_only=True)["run"]
        assert consumed.config == polished["config"]
        checkpoints += ["--candidate", str(selected)]

        export_args = ["--out-root", str(root), "--arm", arm, "--r55-inputs-sha256", input_pin,
                       "--fit-settings-sha256", argv[argv.index("--fit-settings-sha256") + 1],
                       "--init-sha256", us.sha256_file(initializer)]
        fit_pin = argv[argv.index("--fit-settings-sha256") + 1]
        selections[arm] = heldout_loss.selection_identity(selected, digest, epoch, fit_pin, us.sha256_file(initializer))
        duel_args = [*export_args, "--duel-words", "--baseline-sha256", selections["A"]["init_sha256"]]
        commands[arm] = duel_args
        with pytest.raises(ValueError, match=heldout_loss.REPORT_NAME):
            screen_export.main(duel_args)
        with monkeypatch.context() as patch:
            patch.setattr(screen_export, "TEMPERATURE", 1.0)
            with pytest.raises(ValueError, match="export temperature differs"):
                screen_export.main(export_args)
        assert screen_export.main(export_args) == 0

    baseline_sums = np.array([3., 3.])
    counts = np.array([1, 1])
    caps = {head: heldout_loss._head_result(baseline_sums, baseline_sums, counts, head)
            for head in heldout_loss.LOSSES}
    caps["belief"] = heldout_loss._head_result(baseline_sums, np.array([1., 2.]), counts, "belief")
    failed = dict(caps, policy=heldout_loss._head_result(baseline_sums, np.array([1., 3.]), counts, "policy"))
    offline = dict(
        schema=heldout_loss.REPORT_SCHEMA, cluster_unit="deal", r55_inputs_sha256=input_pin,
        baseline_sha256=selections["A"]["init_sha256"], arms=selections,
        offline_pass={"A": False, "B": True},
        candidates={selections["A"]["selected"]: failed, selections["B"]["selected"]: caps},
    )
    report_file = root / heldout_loss.REPORT_NAME
    heldout_loss._publish(report_file, json.dumps(offline))
    with pytest.raises(ValueError, match="A: held-out comparison did not clear"):
        screen_export.main(commands["A"])

    capsys.readouterr()
    assert screen_export.main(commands["B"]) == 0
    env = dict(word.split("=", 1) for word in json.loads(capsys.readouterr().out))
    unified = load_unified_readout_numpy(env["SHENGJI_PV_UNIFIED_CKPT"], env["SHENGJI_PV_UNIFIED_SHA256"])
    belief = load_belief_numpy(env["SHENGJI_PV_BELIEF_CKPT"], env["SHENGJI_PV_BELIEF_SHA256"])
    assert unified.metadata["source_checkpoint_sha256"] == selections["B"]["selected_sha256"]
    assert belief.metadata["source_unified_package"] == unified.package_sha256
    assert belief.temperature == screen_export.TEMPERATURE
    if paired:
        check_paired_consumer(commands, directories.split(os.pathsep), env, monkeypatch, capsys)

    parity_file = root / "B/export/parity.json"
    original = parity_file.read_text()
    receipt = json.loads(original)
    assert receipt["rows"] == screen_export.PARITY_ROWS
    assert set(receipt["max_abs_diff"]) == {"belief", "outcome", "policy", "value", "reply"}
    del receipt["max_abs_diff"]["policy"]
    parity_file.write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match="parity errors exceed"):
        screen_export.main(commands["B"])
    parity_file.write_text(original)

    command = commands["A"].copy()
    command[command.index("--arm") + 1] = "B"
    with pytest.raises(ValueError, match="pinned initializer"):
        screen_export.main(command)
    with pytest.raises(ValueError, match="pins differ from the matched fits"):
        screen_export.main([*commands["A"], "--r55-inputs-sha256", "e" * 64])

    original = report_file.read_text()
    command = commands["B"]

    def reject_report(mutator, error):
        payload = json.loads(original)
        mutator(payload)
        report_file.write_text(json.dumps(payload))
        with pytest.raises(ValueError, match=error):
            screen_export.main(command)
        report_file.write_text(original)

    reject_report(lambda payload: payload.update(r55_inputs_sha256="e" * 64), "matched corpus or baseline")
    reject_report(lambda payload: payload.update(baseline_sha256="e" * 64), "matched corpus or baseline")
    reject_report(lambda payload: payload["arms"]["B"].update(selected_sha256="e" * 64), "selected fit")
    reject_report(lambda payload: payload["arms"].update(B=payload["arms"]["A"]), "selected fit")
    reject_report(lambda payload: payload["arms"]["B"].update(fit_settings_sha256="e" * 64), "selected fit")
    selected_b = selections["B"]["selected"]
    reject_report(lambda payload: payload["candidates"][selected_b].pop("q"), "complete loss heads")
    reject_report(lambda payload: payload["candidates"][selected_b]["q"].update(delta_ci95=None), "malformed paired")
    reject_report(
        lambda payload: payload["candidates"][selected_b]["q"].update(delta_ci95=[-2, float("nan")]),
        "malformed paired",
    )
    reject_report(lambda payload: payload["candidates"][selected_b]["q"].update(delta_se=0.1), "standard error")
    reject_report(lambda payload: payload["candidates"][selected_b]["q"].update(delta_se=-0.1), "standard error")
    reject_report(lambda payload: payload["candidates"][selected_b]["q"].pop("delta_se"), "standard error")
    reject_report(lambda payload: payload["offline_pass"].update(B=False), "verdict differs")

    baseline = torch.load(root / "init0.pt", weights_only=True)
    baseline["run"] = {"data": [train], "calib_data": [calibration]}
    baseline_path = root / "baseline.pt"
    torch.save(baseline, baseline_path)
    capsys.readouterr()
    heldout_loss.main(["--baseline", str(baseline_path), *checkpoints, "--data", heldout])
    report = json.loads(capsys.readouterr().out)
    assert list(report["candidates"]) == checkpoints[1::2]
    for candidate in report["candidates"].values():
        assert all(head["deals"] >= 2 for head in candidate.values())
    assert screen_export.main(commands["B"]) == 0


@pytest.mark.parametrize("scrub_after_import", [False, True], ids=["ambient", "installed"])
def test_paired_cli_rejects_non_r55_rules(tmp_path, scrub_after_import):
    script = screen_duel.__file__
    command = [sys.executable, "-BP"]
    if scrub_after_import:
        command.extend(["-c", """
import os
import runpy
import sys
from shengji.engine import rules_profile

assert rules_profile.active() == rules_profile.SHENGJIORG
os.environ.pop(rules_profile.ENV)
sys.argv.pop(0)
runpy.run_path(sys.argv[0], run_name="__main__")
"""])
    digest = "0" * 64
    command.extend([script, "--out-root", str(tmp_path), "--arm", "A", "--r55-inputs-sha256", digest,
                    "--fit-settings-sha256", digest, "--init-sha256", digest, "--baseline-sha256", digest,
                    "--package-dir", str(tmp_path), "--seed0", "10", "--deals", "1"])
    result = subprocess.run(command, env=dict(os.environ, SHENGJI_RULES_PROFILE="shengjiorg"),
                            capture_output=True, text=True)
    assert result.returncode == 2, result.stderr
    assert "RT5 screen requires the default R55 rules" in result.stderr
    assert result.stdout == ""


def test_screen_scores_committed_engine_tricks(monkeypatch, capsys, tmp_path):
    class FixtureBot(HeuristicBot):
        value_declare_worlds = 64
        last_decision_record = dict(worlds=64, belief_fallback=False)
        last_bury_record = dict(candidate_count=1, model_worlds=64, model_positions=64,
                                model_ids={"value": "f4f4127e"}, fallback_reason=None)
        last_declare_record = None

        def __init__(self, name):
            self.policy_name = name

        def declare_gate(self, rnd, seat, final=False):
            return None, final

        def decide_declare(self, rnd, seat, final=False):
            self.last_declare_record = (dict(evaluated=True, worlds=64, worlds_completed=64,
                                             outcome_means=[0], model_ids={"value": "f4f4127e"},
                                             fallback_reason=None) if final else None)
            return super().decide_declare(rnd, seat, final=final)

    control = {"SHENGJI_BOT": "fixture-control"}
    challenger = {"SHENGJI_BOT": "fixture-challenger"}
    monkeypatch.setattr(screen_duel, "side_envs", lambda *args: (control, challenger))
    monkeypatch.setattr(screen_duel, "verified_duel_env", lambda *args: {})
    monkeypatch.setattr(screen_duel.fast, "is_active", lambda: True)

    def side(env):
        name = env["SHENGJI_BOT"]
        return SimpleNamespace(name=name, env=env, make=lambda seed: FixtureBot(name))

    monkeypatch.setattr(screen_duel.duel, "Side", side)
    digest = "0" * 64
    argv = ["--out-root", str(tmp_path), "--arm", "A", "--r55-inputs-sha256", digest,
            "--fit-settings-sha256", digest, "--init-sha256", digest, "--baseline-sha256", digest,
            "--package-dir", str(tmp_path), "--seed0", "10", "--deals", "2"]
    assert screen_duel.main(argv) == 0
    slots = {slot["seed"]: slot for slot in map(json.loads, capsys.readouterr().out.splitlines())}
    result = screen_duel.analyze(slots, arm="A", seed0=10, deals=2, package_dirs=[], package_env={}, rehearsal=True)
    assert result["verdict"] == "REHEARSAL_VALID", result["validity"]
    assert result["outcome"]["levels"]["n"] == 2

    legacy = screen_duel.duel.play_deal(10, 10, side(control), side(challenger))
    assert all("committed_tricks" not in mirror for mirror in legacy)


def fixture_tricks(banker, mirror, attackers_last):
    attacker = (banker + 1) % 4
    trick_winners = [attacker] * 2 + [banker] * 21 + [attacker if attackers_last else banker]
    trick_points = [40, 40, 40, 40, 30] if attackers_last else [40, 10, 40, 40, 40, 20]
    tricks = [[1, winner, points] for winner, points in zip(trick_winners, trick_points + [0] * 24)]
    tricks[-1][0] = 2
    plays = []
    for leader in [banker, *trick_winners[:-1]]:
        sides = ("ex", "def") if leader % 2 == mirror else ("def", "ex")
        plays.extend([side, "search", 64, 0, .01] for side in sides * 2)
    return dict(committed_tricks=tricks, plays=plays, last_trick_winner=trick_winners[-1])


def check_paired_consumer(commands, directories, export_env, monkeypatch, capsys):
    manifest = screen_duel.releases.load(55)
    calls = []

    def play_mirror(seed, seed0, mirror, defender, challenger, play_cap, **kwargs):
        assert (seed0, play_cap) == (10, screen_duel.PLAY_CAP_SECONDS)
        assert kwargs["record_tricks"]
        calls.append((seed, mirror))
        kind, rank, fixed = screen_duel.duel.round_plan(seed - seed0)
        for seat in range(4):
            treated = seat % 2 == mirror
            side = challenger if treated else defender
            bot = side.make(screen_duel.duel.seat_seed(seed, seat))
            expected = export_env if treated else manifest["env"]
            assert bot.unified_sha256 == expected["SHENGJI_PV_UNIFIED_SHA256"]
            assert bot.belief_model.package_sha256 == expected["SHENGJI_PV_BELIEF_SHA256"]
            assert bot.serving_budget_seconds == bot.bury_serving_budget_seconds == 3
        assert defender.name == manifest["bot_name"]
        assert set(screen_duel.served_config.env_diff(defender.env, challenger.env)) == {
            *screen_duel.PAIR_KEYS, "SHENGJI_BOT",
        }
        banker = 0 if fixed is None else fixed
        banking_side = "ex" if banker % 2 == mirror else "def"
        receipt = dict(model="f4f4127e", expected_rows=64, fallback=None, value=None)
        points = 120 if seed == 10 and banking_side == "def" else 50
        winner = (1 - banker % 2) if points == 120 else banker % 2
        attackers_last = points == 120
        return dict(mirror=mirror, ex_team=mirror, round_kind=kind, trump_rank=rank, planned_banker=fixed,
                    banker=banker, kitty_points=10, attacker_points=points, kitty_bonus=40 if attackers_last else 0,
                    winner_team=winner, level_change=1,
                    ex_role="banker" if banking_side == "ex" else "attacker",
                    ex_levels=1 if winner == mirror else -1,
                    ex_attacker_points_signed=-points if banking_side == "ex" else points,
                    play_cap=play_cap, play_wall=1.0, declaration={"seat": banker},
                    declare_calls=[[i, i % 4, i >= 100, i == banker] for i in range(104)],
                    declares=[dict(call=banker, seat=banker, side=banking_side, final=False, seconds=.1,
                                   evaluated=True, worlds=64, completed=64, fallback_reason=None,
                                   receipt=dict(receipt, stage="declare"))],
                    bury=dict(seat=banker, side=banking_side, seconds=.1, fallback_reason=None,
                              buried=["SK", "D2", "D2", "D3", "D4", "D6", "D7", "D8"],
                              receipt=dict(receipt, stage="bury")),
                    declare_worlds={"ex": 64, "def": 64}, names={"ex": challenger.name, "def": defender.name},
                    **fixture_tricks(banker, mirror, attackers_last))

    monkeypatch.setattr(screen_duel.fast, "is_active", lambda: True)
    monkeypatch.setattr(screen_duel.duel, "play_mirror", play_mirror)
    batch = ["--seed0", "10"]
    for directory in directories:
        batch.extend(["--package-dir", directory])
    run = {arm: [word for word in command if word != "--duel-words"] + batch for arm, command in commands.items()}
    with pytest.raises(ValueError, match="A: held-out comparison did not clear"):
        screen_duel.main(run["A"] + ["--deals", "2"])
    with pytest.raises(SystemExit):
        screen_duel.main(run["B"] + ["--start-seed", "3929", "--deals", "2"])
    assert calls == []
    assert screen_duel.main(run["B"] + ["--deals", "2"]) == 0
    slots = {slot["seed"]: slot for slot in map(json.loads, capsys.readouterr().out.splitlines())}
    assert calls == [(10, 0), (10, 1), (11, 0), (11, 1)]
    assert all(slot["status"] == "complete" for slot in slots.values()), slots
    kwargs = dict(arm="B", seed0=10, deals=2, package_dirs=directories, package_env=export_env)
    rehearsal = screen_duel.analyze(slots, rehearsal=True, **kwargs)
    assert rehearsal["verdict"] == "REHEARSAL_VALID", rehearsal["validity"]["reasons"]
    assert rehearsal["names"] == slots[10]["names"]
    assert rehearsal["outcome"]["levels"]["n"] == rehearsal["outcome"]["points"]["n"] == 2
    assert rehearsal["outcome"]["levels"]["mean"] == 0.5
    assert rehearsal["outcome"]["points"]["mean"] == 17.5
    assert "bar" not in rehearsal
    bad_bonus = json.loads(json.dumps(slots[10]))
    attack = next(m for m in bad_bonus["mirrors"] if m["ex_role"] == "attacker")
    # Keeping 80 trick points but awarding a single-card bonus drops the level gain from one to zero.
    attack.update(kitty_bonus=20, attacker_points=100, ex_attacker_points_signed=100, level_change=0, ex_levels=0)
    with pytest.raises(ValueError, match="kitty bonus disagrees"):
        screen_duel.analyze({**slots, 10: bad_bonus}, rehearsal=True, **kwargs)

    bad_score = json.loads(json.dumps(slots[10]))
    attack = next(m for m in bad_score["mirrors"] if m["ex_role"] == "attacker")
    attack.update(attacker_points=100, ex_attacker_points_signed=100, level_change=0, ex_levels=0)
    with pytest.raises(ValueError, match="attacker points disagree"):
        screen_duel.analyze({**slots, 10: bad_score}, rehearsal=True, **kwargs)

    with monkeypatch.context() as patch:
        patch.setitem(attack, "last_trick_winner", (attack["last_trick_winner"] + 2) % 4)
        with pytest.raises(ValueError, match="last winner disagrees"):
            screen_duel.analyze({**slots, 10: bad_score}, rehearsal=True, **kwargs)

    banking_mirror = slots[11]["mirrors"][0]
    buried = banking_mirror["bury"]["buried"]
    for bad_cards in (buried[:-1], ["x", *buried[1:]], [*buried[:3], "D2", *buried[4:]]):
        with monkeypatch.context() as patch:
            patch.setitem(banking_mirror["bury"], "buried", bad_cards)
            with pytest.raises(ValueError, match="invalid buried cards"):
                screen_duel.analyze(slots, rehearsal=True, **kwargs)
    with monkeypatch.context() as patch:
        patch.setitem(banking_mirror, "kitty_points", 15)
        with pytest.raises(ValueError, match="kitty points disagree"):
            screen_duel.analyze(slots, rehearsal=True, **kwargs)

    with pytest.raises(ValueError, match="requires all 3920"):
        screen_duel.analyze(slots, rehearsal=False, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(screen_duel, "SCREEN_DEALS", 2)
        with pytest.raises(ValueError, match="cannot be scored as a rehearsal"):
            screen_duel.analyze(slots, rehearsal=True, **kwargs)
        below = screen_duel.analyze(slots, rehearsal=False, **kwargs)
        assert below["bar"] == {"mean": 0.005, "lb80": 0.0}
        assert below["outcome"]["levels"]["lb80"] == 0.0
        assert below["verdict"] == "FAIL"
        qualifying = json.loads(json.dumps(slots[11]))
        attack = next(m for m in qualifying["mirrors"] if m["ex_role"] == "attacker")
        attack.update(ex_levels=1, attacker_points=120, ex_attacker_points_signed=120, kitty_bonus=40,
                      winner_team=attack["ex_team"],
                      **fixture_tricks(attack["banker"], attack["mirror"], True))
        above = screen_duel.analyze({**slots, 11: qualifying}, rehearsal=False, **kwargs)
        assert above["outcome"]["levels"]["mean"] == above["outcome"]["levels"]["lb80"] == 1.0
        assert above["verdict"] == "PASS"

    def no_bootstrap(*args, **kwargs):
        pytest.fail("invalid slots must fail before paired inference")

    monkeypatch.setattr(screen_duel.readout, "boot", no_bootstrap)

    def expect_invalid(candidate, reason):
        result = screen_duel.analyze(candidate, rehearsal=True, **kwargs)
        assert result["verdict"] == "DEV_INVALID"
        assert "outcome" not in result
        assert any(reason in text for text in result["validity"]["reasons"]), result["validity"]

    expect_invalid({10: slots[10]}, "not the 2 reserved seeds")
    expect_invalid({**slots, 11: dict(slots[11], mirrors=slots[11]["mirrors"][:1])}, "mirrors are not 0 and 1")
    stale = json.loads(json.dumps(slots[11]))
    stale["names"]["ex"] = "stale-challenger"
    for mirror in stale["mirrors"]:
        mirror["names"]["ex"] = "stale-challenger"
    expect_invalid({**slots, 11: stale}, "side names differ")
    for decision in slots[11]["mirrors"][1]["plays"][:2]:
        decision[3] = 1
        expect_invalid(slots, f"arm '{decision[0]}' belief_fallback")
        decision[3] = 0

    mirror = slots[11]["mirrors"][0]
    with monkeypatch.context() as patch:
        patch.setitem(mirror["declares"][0], "completed", 63)
        expect_invalid(slots, "evaluated with 63 of 64 worlds")
    with monkeypatch.context() as patch:
        patch.setitem(mirror, "ex_levels", True)
        expect_invalid(slots, "ex_levels")
    ex_bury = next(m["bury"] for m in slots[11]["mirrors"] if m["bury"]["side"] == "ex")
    with monkeypatch.context() as patch:
        patch.setitem(ex_bury["receipt"], "value", {"error": "fixture fault"})
        expect_invalid(slots, "unified_error")
    for plays, error in (
        ([], "incomplete play timing"),
        (mirror["plays"][:-1], "malformed or incomplete play records"),
        ([["ex", "search", 64]] * 4, "incomplete play timing"),
    ):
        with monkeypatch.context() as patch:
            patch.setitem(mirror, "plays", plays)
            with pytest.raises(ValueError, match=error):
                screen_duel.analyze(slots, rehearsal=True, **kwargs)
    with monkeypatch.context() as patch:
        patch.setitem(mirror, "plays", mirror["plays"][:-4])
        with pytest.raises(ValueError, match="play coverage"):
            screen_duel.analyze(slots, rehearsal=True, **kwargs)
        patch.setitem(mirror, "committed_tricks", mirror["committed_tricks"][:-1])
        with pytest.raises(ValueError, match="play coverage"):
            screen_duel.analyze(slots, rehearsal=True, **kwargs)
    with monkeypatch.context() as patch:
        patch.setitem(mirror, "plays", [mirror["plays"][0]] * len(mirror["plays"]))
        with pytest.raises(ValueError, match="play sides disagree"):
            screen_duel.analyze(slots, rehearsal=True, **kwargs)
    with monkeypatch.context() as patch:
        patch.setitem(mirror["declares"][0], "fallback_reason", "budget")
        with pytest.raises(ValueError, match="declaration fallback"):
            screen_duel.analyze(slots, rehearsal=True, **kwargs)
    with monkeypatch.context() as patch:
        patch.setitem(mirror, "trump_rank", "2")
        with pytest.raises(ValueError, match="round differs from the paired seed plan"):
            screen_duel.analyze(slots, rehearsal=True, **kwargs)

    def capped(seed, seed0, mirror, *args, **kwargs):
        assert (seed, seed0, mirror) == (11, 10, 0)
        raise screen_duel.duel.PlayCapExceeded("fixture cap")

    monkeypatch.setattr(screen_duel.duel, "play_mirror", capped)
    assert screen_duel.main(run["B"] + ["--start-seed", "11", "--deals", "1"]) == 1
    slots[11] = json.loads(capsys.readouterr().out)
    assert slots[11]["status"] == "fault" and slots[11]["error"] == "PlayCapExceeded"
    expect_invalid(slots, "seed 11: not a complete")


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


@pytest.mark.parametrize("stride", (None, 9), ids=("calibration-only", "stride-9"))
def test_post_fit_capacity_storage_isolated_from_canonical_fit(inputs, tmp_path, monkeypatch, capsys, stride):
    _, (train, calibration, _) = inputs
    root = tmp_path / "canonical"
    root.mkdir()
    initializer = _readout_ckpt(root, seed=23)
    arm = "A" if stride is None else "B"
    if stride is not None:
        train = extract(tmp_path, "fit", 540, deals=20)
    fit, command = run_fit(root, arm, initializer, train, calibration)
    sibling = root / ("B" if arm == "A" else "A")
    sibling.mkdir()
    volume = tmp_path / "external-device"
    uuid = emulate_external_volume(monkeypatch, volume)
    remote = volume / "capacity" / arm
    remote.mkdir(parents=True)
    full = volume / "full"
    full.mkdir()
    owner_file = full / "owner"
    owner_file.write_text("full run")
    scratch = tmp_path / "capacity"
    scratch.mkdir()
    layout = ["--cache-calibration-only-internal"] if stride is None else ["--cache-internal-stride", str(stride)]
    split_args = [str(remote.parent), uuid, "2", "1"]
    split = ["--split-cache", *split_args, "--compress-cache", *layout]
    original = {p: p.read_bytes() for p in fit.iterdir() if p.is_file()}

    wrong = [*command, "--capacity-out", str(sibling), "--cache-worker", "0"]
    with pytest.raises(ValueError, match="disjoint from the canonical fit root"):
        post_fit.main(wrong)
    alias = tmp_path / "alias"
    alias.symlink_to(scratch, target_is_directory=True)
    with pytest.raises(ValueError, match="unlinked directories"):
        post_fit.main([*command, "--capacity-out", str(alias), "--cache-worker", "0"])
    nested = remote.parent / "nested"
    nested.mkdir()
    with pytest.raises(ValueError, match="internal and external roots must be disjoint"):
        post_fit.main([*command, *split, "--capacity-out", str(nested), "--cache-worker", "0"])
    unexpected = remote / "unrelated"
    unexpected.write_text("owner data")
    capacity = [*command, *split, "--capacity-out", str(scratch)]
    with pytest.raises(ValueError, match="unbound contents"):
        post_fit.main([*capacity, "--cache-worker", "0"])
    assert unexpected.read_text() == "owner data"
    assert list(scratch.iterdir()) == []
    unexpected.unlink()
    foreign_binding = remote / "capacity-input.json"
    foreign_binding.write_text("{}")
    with pytest.raises(ValueError, match="different fit or placement"):
        post_fit.main([*capacity, "--cache-worker", "0"])
    assert list(scratch.iterdir()) == []
    assert foreign_binding.read_text() == "{}"
    foreign_binding.unlink()
    child = scratch / "cache"
    child.symlink_to(sibling, target_is_directory=True)
    with pytest.raises(ValueError, match="directories must be unlinked"):
        post_fit.main([*capacity, "--cache-worker", "0"])
    child.unlink()

    # The frozen plan also has scientific stages which capacity rendering must omit.
    recipe = json.loads((fit / "run.json").read_text())
    frozen = dict(init_sha256=dict.fromkeys(("A", "B"), us.sha256_file(initializer)),
                  fit_settings=dict.fromkeys(("A", "B"), recipe),
                  heldout_comparison=["would run heldout"], screen_exports=["would export"],
                  screen_duel_words=["would render duel"], screen_duels=["would run duel"])
    plan = tmp_path / "fit-plan.json"
    plan.write_text(json.dumps(frozen))
    plan_sha = us.sha256_file(plan)
    sample_cap = 4_000
    capacity_args = ["--fit-plan", str(plan), "--fit-plan-sha256", plan_sha, "--fit-root", str(root),
                     "--cache-sample-rows", str(sample_cap), "--capacity-arm", arm,
                     "--capacity-out", str(scratch), "--full-external-root", str(full), *split]
    out = subprocess.run([sys.executable, "-BP", post_fit_plan.__file__, *capacity_args],
                         capture_output=True, text=True, check=True)
    rendered = json.loads(out.stdout)
    expected_stages = {"cache_partitions", "polish", "finish_polish_selection"}
    assert rendered.pop("fit_plan_sha256") == plan_sha
    assert set(rendered) == expected_stages
    assert all(set(rendered[stage]) == {arm} for stage in expected_stages)
    invalid = dict(cache_sample_rows=sample_cap, capacity_arm=arm, capacity_out=scratch, split_cache=split_args,
                   full_external_root=remote.parent / "nested")
    with pytest.raises(ValueError, match="full external root must be disjoint"):
        post_fit_plan.build_plan(plan, plan_sha, root, **invalid)
    invalid["full_external_root"] = full
    with pytest.raises(ValueError, match="fit plan differs from the pinned source"):
        post_fit_plan.build_plan(plan, "0" * 64, root, **invalid)
    assert list(scratch.iterdir()) == []

    monkeypatch.setattr(sz2_cache_arm, "GROUP_CHUNKS", 1)
    monkeypatch.setattr(sz2_polish_arm, "GROUP_CHUNKS", 1)
    assert len(rendered["cache_partitions"][arm]) == post_fit.WORKERS
    for worker in rendered["cache_partitions"][arm]:
        assert worker[0] == "dev/s175/post_fit.py"
        assert post_fit.main(worker[1:]) == 0
    local = scratch / "cache"
    assert (local / "calib-0000.npz").is_file()
    if stride is None:
        assert not list(local.glob("train-*.npz"))
        assert (remote / "train-0000.npz").is_file()
    else:
        assert {path.name for path in local.glob("train-*.npz")} == {"train-0000.npz", "train-0009.npz"}
    assert (remote / "train-0001.npz").is_file()
    assert list(full.iterdir()) == [owner_file]
    assert owner_file.read_text() == "full run"

    # Run the optimizer with a deterministic epoch-zero or epoch-one selection.
    best_epoch = 0 if stride is None else 1
    losses = iter([2.0] * best_epoch + [1.0] * (post_fit.POLISH_EPOCHS + 1 - best_epoch))
    monkeypatch.setattr(ur, "polish_eval", lambda *args, **kwargs: dict(leaf_value_end=next(losses)))
    assert post_fit.main(rendered["polish"][arm][1:]) == 0
    polish = scratch / "polish"
    status = polish / "status.log"
    assert b"POLISH EPOCH 8 " in status.read_bytes()
    assert f"POLISH DONE best_epoch={best_epoch} ".encode() in status.read_bytes()
    selected = polish / "selected.pt"
    best = polish / "best.pt"
    report_args = ["--fit", str(fit), "--fit-sha256", us.sha256_file(fit / "best.pt"),
                   "--capacity-out", str(scratch), "--cache-sample-rows", str(sample_cap),
                   "--split-cache", *split_args, *layout, "--compress-cache"]
    if best_epoch:
        assert selected.samefile(best)
    else:
        assert selected.read_bytes() == original[fit / "best.pt"]
        assert not selected.samefile(fit / "best.pt")
    selected.unlink()
    with pytest.raises(ValueError, match="selected.pt: expected a nonempty regular file"):
        capacity_report.main(report_args)
    if best_epoch:
        selected.write_bytes(best.read_bytes())
        reason = "must hardlink the best checkpoint"
    else:
        selected.write_bytes(original[fit / "best.pt"][:-1])
        reason = "must be a complete private copy"
    with pytest.raises(ValueError, match=reason):
        capacity_report.main(report_args)
    selected.unlink()
    assert post_fit.main(rendered["finish_polish_selection"][arm][1:]) == 0
    assert selected.samefile(best) == bool(best_epoch)
    if not best_epoch:
        assert selected.read_bytes() == original[fit / "best.pt"]
        assert not selected.samefile(fit / "best.pt")
    capsys.readouterr()

    original_open = Path.open
    with monkeypatch.context() as patch:
        def scratch_only(path, *args, **kwargs):
            assert path.is_relative_to(scratch) or path.is_relative_to(remote)
            return original_open(path, *args, **kwargs)

        patch.setattr(Path, "open", scratch_only)
        assert capacity_report.main(report_args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["arm"] == arm and report["sample"]["cap_rows"] == sample_cap
    assert report["compression"] == "deflate"
    assert report["polish"]["completed_epochs"] == 8 and report["polish"]["best_epoch"] == best_epoch
    assert report["polish"]["device"] == "cpu" and report["polish"]["cpu_fallback_enabled"] is False
    assert report["polish"]["epoch_loop_seconds"] >= 0
    assert report["polish"]["wall_seconds"] is None and report["cache_wall_seconds"] is None
    files = (polish / ur.POLISH_CHECKPOINT, best, selected, status)
    sizes = {file.name: file.stat().st_size for file in files}
    unique_sizes = {file.stat().st_ino: file.stat().st_size for file in files}
    storage = report["polish"]["storage"]
    assert storage["file_bytes"] == sizes
    assert storage["selected_shares_best"] == bool(best_epoch)
    assert storage["retained_bytes"] == sum(unique_sizes.values())
    checkpoint_bytes = sizes[ur.POLISH_CHECKPOINT]
    best_bytes = sizes["best.pt"]
    assert storage["replacement_temp_bytes"] == {ur.POLISH_CHECKPOINT: checkpoint_bytes, "best.pt": best_bytes}
    assert storage["estimated_peak_bytes"] == max(
        checkpoint_bytes * 2 + sizes["status.log"],
        checkpoint_bytes + best_bytes * 2 + sizes["status.log"],
        sum(unique_sizes.values()),
    )
    calib = local / "calib-0000.npz"
    with np.load(calib) as data:
        assert report["calibration"] == {"rows": len(data["c"]), "bytes": calib.stat().st_size}
    for name, directory in (("internal", local), ("external", remote)):
        shards = list(directory.glob("train-*.npz"))
        rows = 0
        for shard in shards:
            with np.load(shard) as data:
                rows += len(data["c"])
        assert report[name]["train_rows"] == rows
        assert report[name]["train_shards"] == len(shards)
        assert report[name]["train_bytes"] == sum(path.stat().st_size for path in shards)
    emitted = report["internal"]["train_rows"] + report["external"]["train_rows"]
    assert report["training_rows"] == {"nominal": emitted, "emitted": emitted, "not_emitted": 0}
    assert report["internal"]["sampled_writer_reserve_bytes"] == max(
        calib.stat().st_size, *(path.stat().st_size for path in local.glob("train-*.npz")), 0
    )
    assert set(report["external"]["max_shard_bytes_by_worker"]) == {"0", "1", "2"}

    with pytest.raises(ValueError, match="cache compression differs"):
        capacity_report.main(report_args[:-1])
    training = remote / "train-0001.npz"
    original_shard = training.read_bytes()
    with ZipFile(training) as archive:
        members = {member.filename: archive.read(member) for member in archive.infolist()}
    with ZipFile(training, "w", compression=ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data, compress_type=ZIP_STORED if name == "c.npy" else ZIP_DEFLATED)
    with pytest.raises(ValueError, match="shard compression differs"):
        capacity_report.main(report_args)
    training.write_bytes(original_shard)

    lines = status.read_text().splitlines(keepends=True)
    epoch_four = next(i for i, line in enumerate(lines) if " POLISH EPOCH 4 " in line)
    resume = "2026-01-01T00:00:00Z POLISH RESUME completed_epochs=4\n"
    # The checkpoint can be saved before the epoch status reaches disk.
    status.write_text("".join([*lines[:epoch_four], resume, *lines[epoch_four + 1:]]))
    assert capacity_report.main(report_args) == 0
    resumed = json.loads(capsys.readouterr().out)
    assert resumed["polish"]["resumed"] and resumed["polish"]["epoch_loop_seconds"] is None
    status.write_text("".join(line for line in lines if " POLISH EPOCH 8 " not in line))
    with pytest.raises(ValueError, match="did not finish all epochs"):
        capacity_report.main(report_args)
    status.write_text("".join(lines))

    if stride is None:
        fallback = ("2026-01-01T00:00:00Z DEVICE mps with PYTORCH_ENABLE_MPS_FALLBACK=1: "
                    "ops the MPS backend lacks run on the CPU\n")
        status.write_text(fallback + "".join(line.removesuffix("\n") + " device=mps\n"
                                              if " POLISH START " in line else line for line in lines))
        assert capacity_report.main(report_args) == 0
        result = json.loads(capsys.readouterr().out)["polish"]
        assert result["device"] == "mps" and result["cpu_fallback_enabled"] is True
        status.write_text("".join(lines))

    receipt = local / "DONE.2"
    record = json.loads(receipt.read_text())
    receipt.write_text(json.dumps(dict(record, chunks=record["chunks"] + 1)))
    with pytest.raises(ValueError, match="worker receipts differ"):
        capacity_report.main(report_args)
    receipt.write_text(json.dumps(record))
    assert {p: p.read_bytes() for p in fit.iterdir()} == original
    assert list(sibling.iterdir()) == []
