"""`train.unified_readout --device`: the CPU path is the one it always was, an MPS run tracks it, and an MPS
checkpoint loads on the CPU.

The trainer runs its production path (`train`, `cache`, `polish` through `main`) on the synthetic store of
``test_unified_seq`` with a small scratch trunk.  ``CPU_REFERENCE`` holds the losses the CPU path gives on
this fixture; a change to the CPU path's arithmetic moves them past ``CPU_REL_TOL``.
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import weakref
from pathlib import Path

import numpy as np
import pytest

torch = pytest.importorskip("torch")

from test_belief_labels import synthetic_cluster  # noqa: E402
from test_unified_seq import extract_dir, nt_cluster, write_store  # noqa: E402

from shengji.train import unified_readout as ur  # noqa: E402

SCRATCH = "d=32,heads=4,enc_layers=1,xattn_layers=1,x_hidden=32"
#: an MPS float32 kernel sums in another order than the CPU's.  The joint trainer's few steps stay within
#: 1e-6 of the CPU's; the polish trains on a float16 cache whose rounding can differ, and drifts to ~6e-4
MPS_REL_TOL = {"train": 1e-4, "polish": 5e-3}
#: the CPU reference is float32 arithmetic through the platform's BLAS; this covers BLAS differences and
#: no change of the computation.  The joint trainer's losses agree across platforms within 1e-4; the polish
#: trains on a float16 cache, where a last-bit difference in the trunk flips some roundings, and a Linux x86
#: BLAS lands ~3e-3 from the macOS arm64 reference
CPU_REL_TOL = {"train": 1e-4, "polish": 1e-2}
CPU_REFERENCE = {
    "train": {
        "e1_train_belief": 1.368365627979476,
        "e1_train_q": 5.290364642475927,
        "e1_train_policy": 2.1168209342069404,
        "e1_train_leaf_value": 5.133941437477289,
        "e1_train_leaf_value_k0": 5.107103746990825,
        "e1_train_leaf_value_end": 5.101646378982899,
        "e1_train_reply": 2.2885687184888264,
        "e1_calib_belief": 1.357741,
        "e1_calib_q": 5.218449,
        "e1_calib_policy": 2.063665,
        "e1_calib_leaf_value": 2.258221,
        "e1_calib_leaf_value_k0": 2.271666,
        "e1_calib_leaf_value_end": 2.277499,
        "e1_calib_reply": 2.211394,
        "e1_calib_belief_ll": 1.3577414470965254,
        "e2_train_belief": 1.3438183711360898,
        "e2_train_q": 5.2106170654296875,
        "e2_train_policy": 2.1061856913012127,
        "e2_train_leaf_value": 2.3683650526889535,
        "e2_train_leaf_value_k0": 2.3980783196382744,
        "e2_train_leaf_value_end": 2.399019729259402,
        "e2_train_reply": 2.0973687578541362,
        "e2_calib_belief": 1.345586,
        "e2_calib_q": 5.18795,
        "e2_calib_policy": 2.058353,
        "e2_calib_leaf_value": 1.918716,
        "e2_calib_leaf_value_k0": 1.915047,
        "e2_calib_leaf_value_end": 1.910155,
        "e2_calib_reply": 2.177113,
        "e2_calib_belief_ll": 1.345585859482681,
        "init_calib_belief": 1.39019,
        "init_calib_q": 5.310835,
        "init_calib_policy": 2.081864,
        "init_calib_leaf_value": 5.756709,
        "init_calib_leaf_value_k0": 5.730947,
        "init_calib_leaf_value_end": 5.723396,
        "init_calib_reply": 2.264755,
        "init_calib_belief_ll": 1.3901898101139492,
    },
    "polish": {
        "polish_leaf_value": 1.658689710828993,
        "polish_leaf_value_end": 1.696860631306966,
        "polish_reply": 2.1991779186107494,
        "e1_train_leaf_value": 1.34262,
        "e1_train_leaf_value_end": 1.40496,
        "e1_train_reply": 2.07279,
        "e1_calib_leaf_value": 2.79542,
        "e1_calib_leaf_value_end": 2.8169,
        "e1_calib_reply": 2.26107,
        "e2_train_leaf_value": 0.7064,
        "e2_train_leaf_value_end": 0.73996,
        "e2_train_reply": 2.03298,
        "e2_calib_leaf_value": 1.65869,
        "e2_calib_leaf_value_end": 1.69686,
        "e2_calib_reply": 2.19918,
    },
}


def make_data(root: Path) -> Path:
    # The loss reference compares trainer arithmetic on fixed actions, including refused throws.
    path = Path(__file__).parent / "data/readout_reference_actions.jsonl"
    plays = {(row["seed"], row["banker"]): row["plays"] for row in map(json.loads, path.read_text().splitlines())}
    clusters = [(nt_cluster if seed == 1003 else synthetic_cluster)(
        seed, plays=[plays[seed, banker] for banker in (0, 1)]) for seed in range(1000, 1004)]
    store = write_store(root / "stores" / "corpus", clusters)
    return extract_dir(store, root / "x", calib=0.5, task_clusters=1)


def run_fixture(data: Path, root: Path, device: str | None = None, weighted: bool = False,
                cache_device: str | None = "same") -> dict:
    """``train`` (2 epochs), ``cache`` and ``polish`` (2 epochs) on ``data``; returns the losses and a digest
    of every checkpoint tensor.  ``device=None`` passes no ``--device`` flag; ``weighted`` passes a
    ``--corpus-weight`` on the data dir to train and cache, so the cache carries leaf weights;
    ``cache_device`` runs the cache on another device than train and polish (the lanes cache on the CPU)."""
    dflag = [] if device is None else ["--device", device]
    wflag = ["--corpus-weight", f"{data}=policy:2,reply:2"] if weighted else []
    flag = dflag + wflag
    cflag = flag if cache_device == "same" else ([] if cache_device is None else ["--device", cache_device]) + wflag
    out, cache, pout = root / "train", root / "cache", root / "polish"
    rc = ur.main(["train", "--data", str(data), "--out", str(out), "--scratch-arch", SCRATCH, "--epochs", "2",
                  "--threads", "1", "--loader-threads", "1", "--rounds-per-batch", "1", "--buffer-chunks", "1",
                  "--save-every", "0", "--calib-rows", "100000"] + flag)
    assert rc == 0, (out / "status.log").read_text()
    assert ur.main(["cache", "--ckpt", str(out / "best.pt"), "--data", str(data), "--out", str(cache),
                    "--threads", "1", "--group-chunks", "1", "--calib-rows", "100000"] + cflag) == 0
    assert ur.main(["polish", "--ckpt", str(out / "best.pt"), "--cache", str(cache), "--out", str(pout),
                    "--epochs", "2", "--batch", "32", "--lr", "3e-4", "--threads", "1"] + dflag) == 0
    ck = torch.load(out / "checkpoint.pt", weights_only=False, map_location="cpu")
    pol = torch.load(pout / "best.pt", weights_only=False, map_location="cpu")
    hist = ck["state"]["history"]
    train = {f"e{h['epoch']}_{split}_{k}": float(v) for h in hist for split in ("train", "calib")
             for k, v in h[split].items()}
    train.update({f"init_calib_{k}": float(v) for k, v in ck["state"]["init_calib"].items()})
    polish = {f"polish_{k}": float(v) for k, v in pol["calib"]["polish"].items()}
    for line in (pout / "status.log").read_text().splitlines():
        if " POLISH EPOCH " in line:
            epoch, rest = line.split(" POLISH EPOCH ")[1].split(" train ", 1)
            train_part, calib_part = rest.split(" calib ")
            for split, text in (("train", train_part), ("calib", calib_part.rsplit(" (", 1)[0])):
                polish.update({f"e{epoch}_{split}_{k}": float(v) for k, v in json.loads(text).items()})
    return {"train": train, "polish": polish, "polish_epoch": pol["calib"]["polish_epoch"],
            "digest": {name: _digest(path) for name, path in
                       (("checkpoint", out / "checkpoint.pt"), ("best", out / "best.pt"), ("polish", pout / "best.pt"))},
            "caches": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(cache.glob("*.npz"))}}


def _digest(path: Path) -> str:
    """sha256 of every tensor (model and optimizer state) of a checkpoint, in key order."""
    saved = torch.load(path, weights_only=False, map_location="cpu")
    h = hashlib.sha256()

    def walk(prefix, obj):
        if isinstance(obj, torch.Tensor):
            h.update(prefix.encode())
            h.update(obj.detach().cpu().contiguous().numpy().tobytes())
        elif isinstance(obj, dict):
            for k in sorted(obj, key=str):
                walk(f"{prefix}/{k}", obj[k])
        elif isinstance(obj, (list, tuple)):
            for i, v in enumerate(obj):
                walk(f"{prefix}/{i}", v)
    walk("model", saved["model"])
    walk("opt", saved.get("opt"))
    return h.hexdigest()


def _tensors_on_cpu(obj) -> bool:
    if isinstance(obj, torch.Tensor):
        return obj.device.type == "cpu"
    if isinstance(obj, dict):
        return all(_tensors_on_cpu(v) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return all(_tensors_on_cpu(v) for v in obj)
    return True


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    return make_data(tmp_path_factory.mktemp("utr-device"))


@pytest.fixture(scope="module")
def cpu_root(data, tmp_path_factory):
    root = tmp_path_factory.mktemp("cpu-default")
    return root, run_fixture(data, root)


@pytest.fixture(scope="module")
def cpu_default(cpu_root):
    return cpu_root[1]


def _close(got, want, rel):
    assert got.keys() == want.keys()
    bad = {k: (got[k], want[k]) for k in want if abs(got[k] - want[k]) > rel * max(1.0, abs(want[k]))}
    assert not bad, bad


def test_device_cpu_is_the_default_path_bit_for_bit(data, cpu_default, tmp_path):
    cpu = run_fixture(data, tmp_path, "cpu")
    assert cpu == cpu_default
    run = json.loads((tmp_path / "train" / "run.json").read_text())
    assert "device" not in run                     # a CPU run's identity is the one existing runs resume under


def test_the_cpu_path_gives_the_reference_losses(cpu_default):
    _close(cpu_default["train"], CPU_REFERENCE["train"], CPU_REL_TOL["train"])
    _close(cpu_default["polish"], CPU_REFERENCE["polish"], CPU_REL_TOL["polish"])


mps = pytest.mark.skipif(not torch.backends.mps.is_available(), reason="MPS is not available")


@mps
@pytest.mark.parametrize("resume_fused", [True, False])
def test_mps_adamw_resumes_with_the_selected_mode(tmp_path, resume_fused):
    device = torch.device("mps")

    def optimizer(values, fused):
        params = [torch.nn.Parameter(v.to(device)) for v in values]
        groups = [{"params": [p], "lr": lr} for p, lr in zip(params, (1e-3, 3e-3))]
        if fused is None:
            return params, torch.optim.AdamW(groups, weight_decay=0.03)
        return params, ur._train_optimizer(groups, device=device, weight_decay=0.03, fused_adamw=fused)

    def step(params, opt, i):
        opt.zero_grad()
        params[0].grad = torch.tensor([0.1 * i, -0.25], device=device)
        if i % 2 == 0:
            params[1].grad = torch.tensor([0.7, 0.2 - 0.1 * i], device=device)
        opt.step()

    values = [torch.tensor([0.3, -0.7]), torch.tensor([0.4, -0.5])]
    reference, unfused = optimizer(values, None)
    source, source_opt = optimizer(values, None if resume_fused else True)
    for i in range(3):
        step(reference, unfused, i)
        step(source, source_opt, i)

    path = tmp_path / "checkpoint.pt"
    torch.save(ur._on_cpu({"model": [p.detach() for p in source], "opt": source_opt.state_dict()}), path)
    saved = torch.load(path, weights_only=False, map_location="cpu")
    resumed, resumed_opt = optimizer(saved["model"], resume_fused)
    resumed_opt.load_state_dict(saved["opt"])
    assert [g["fused"] for g in resumed_opt.param_groups] == [True if resume_fused else None] * 2
    assert [s["step"].device.type for s in resumed_opt.state.values()] == ["mps" if resume_fused else "cpu"] * 2

    for i in range(3, 7):
        step(reference, unfused, i)
        step(resumed, resumed_opt, i)
        for want, got in zip(reference, resumed):
            torch.testing.assert_close(got.cpu(), want.cpu(), rtol=1e-6, atol=1e-7)
            for key in ("step", "exp_avg", "exp_avg_sq"):
                torch.testing.assert_close(resumed_opt.state[got][key].cpu(), unfused.state[want][key].cpu(),
                                           rtol=1e-6, atol=1e-7)


@mps
def test_mps_train_can_opt_in_to_fused_adamw_on_resume(data, tmp_path):
    args = ["train", "--data", str(data), "--out", str(tmp_path), "--device", "mps",
            "--scratch-arch", SCRATCH, "--threads", "1", "--loader-threads", "1",
            "--rounds-per-batch", "1", "--epochs", "1", "--buffer-chunks", "1", "--report-buffer", "1"]
    path = tmp_path / "checkpoint.pt"
    assert ur.main([*args, "--pause-at-report"]) == 7
    original = torch.load(path, weights_only=False)
    assert all(g["fused"] is None for g in original["opt"]["param_groups"])

    assert ur.main([*args, "--expect-resume-buffer", "1", "--fused-adamw"]) == 0
    resumed = torch.load(path, weights_only=False)
    assert resumed["run"] == original["run"]
    assert _tensors_on_cpu(resumed)
    assert all(g["fused"] is True for g in resumed["opt"]["param_groups"])


@pytest.mark.parametrize("device", ["cpu", pytest.param("mps", marks=mps)])
def test_capacity_sample_counts_actual_training_work(data, tmp_path, device):
    args = ["train", "--data", str(data), "--out", str(tmp_path), "--device", device,
            "--scratch-arch", SCRATCH, "--threads", "1", "--loader-threads", "1",
            "--rounds-per-batch", "1", "--epochs", "1", "--capacity-stats"]
    assert ur.main(args) == 0
    status = (tmp_path / "status.log").read_text().splitlines()
    sample, = [json.loads(line.split(" CAPACITY ")[1]) for line in status if " CAPACITY " in line]
    assert sample["steps"] > 1 and sample["rows"] > 0 and sample["train_seconds"] > 0
    assert sample["rows_per_second"] == pytest.approx(sample["rows"] / sample["train_seconds"])
    assert " UTR DONE " in status[-1]
    assert "capacity_stats" not in json.loads((tmp_path / "run.json").read_text())
    if device == "mps":
        assert sample["post_step_max_driver_bytes"] >= sample["post_step_max_tensor_bytes"] > 0
    else:
        assert "post_step_max_driver_bytes" not in sample


@pytest.mark.parametrize("device", ["cpu", pytest.param("mps", marks=mps)])
def test_split_capacity_reads_real_pause_and_resume(data, tmp_path, device, monkeypatch):
    args = ["train", "--data", str(data), "--device", device, "--scratch-arch", SCRATCH,
            "--threads", "1", "--loader-threads", "1", "--rounds-per-batch", "1",
            "--epochs", "1", "--buffer-chunks", "1", "--report-buffer", "1", "--capacity-stats"]
    out = tmp_path / "smoke"
    assert ur.main([*args, "--out", str(out), "--pause-at-report"]) == 7
    prefix = json.loads((out / "epoch-1-buffer-1.json").read_text())

    wrong = tmp_path / "wrong"
    assert ur.main([*args, "--out", str(wrong), "--expect-resume-buffer", "1"]) == 1
    status = (wrong / "status.log").read_text()
    assert "existing checkpoint" in status and " UTR START " not in status
    shutil.copyfile(out / "checkpoint.pt", wrong / "checkpoint.pt")
    assert ur.main([*args, "--out", str(wrong), "--expect-resume-buffer", "0"]) == 1
    status = (wrong / "status.log").read_text()
    assert "expected epoch 0 buffer 0, found epoch 0 buffer 1" in status
    assert " UTR START " not in status and " CAPACITY " not in status and " RESUME " not in status

    assert ur.main([*args, "--out", str(out), "--expect-resume-buffer", "1"]) == 0
    status_path = out / "status.log"
    status = status_path.read_text()
    first, second = (json.loads(line.split(" CAPACITY ", 1)[1])
                     for line in status.splitlines() if " CAPACITY " in line)
    assert prefix["completed_buffers"] == 1 and prefix["epoch"] == 1
    assert prefix["rows"] == first["rows"] > 0 and prefix["steps"] == first["steps"] > 0
    assert second["rows"] > 0 and second["steps"] > 0
    identity = json.loads((out / "run.json").read_text())
    assert "capacity_stats" not in identity and "expect_resume_buffer" not in identity
    if device == "cpu":
        assert "post_step_max_driver_bytes" not in first and "post_step_max_driver_bytes" not in second
        return

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from sz3_joint_recipe import smoke_result
    result = smoke_result(out)
    with pytest.raises(ValueError, match="full training batch"):
        smoke_result(out, required_batch_rounds=16)
    capacity = result["capacity"]
    assert capacity["steps"] == first["steps"] + second["steps"]
    assert capacity["rows"] == first["rows"] + second["rows"]
    assert capacity["train_seconds"] == first["train_seconds"] + second["train_seconds"]
    assert capacity["rows_per_second"] == pytest.approx(capacity["rows"] / capacity["train_seconds"])
    for field in ("post_step_max_tensor_bytes", "post_step_max_driver_bytes"):
        assert capacity[field] == max(first[field], second[field]) > 0
    assert result["calibration"]["policy"] >= 0

    status_path.write_text(status.replace("RESUME epoch 0 buffer 1", "RESUME epoch 0 buffer 0"))
    with pytest.raises(ValueError, match="wrong buffer"):
        smoke_result(out)
    status_path.write_text("\n".join(status.splitlines()[:-1]))
    with pytest.raises(ValueError, match="successful trainer terminal"):
        smoke_result(out)
    status_path.write_text(status.replace(f" steps={second['steps']} ", f" steps={second['steps'] + 1} "))
    with pytest.raises(ValueError, match="optimizer progress"):
        smoke_result(out)
    status_path.write_text(status)
    prefix["steps"] += 1
    (out / "epoch-1-buffer-1.json").write_text(json.dumps(prefix))
    with pytest.raises(ValueError, match="prefix report"):
        smoke_result(out)


@mps
def test_an_mps_run_tracks_the_cpu_run_and_its_checkpoints_load_on_the_cpu(data, cpu_default, tmp_path):
    got = run_fixture(data, tmp_path, "mps")
    _close(got["train"], cpu_default["train"], MPS_REL_TOL["train"])
    _close(got["polish"], cpu_default["polish"], MPS_REL_TOL["polish"])
    run = json.loads((tmp_path / "train" / "run.json").read_text())
    assert run["device"] == "mps"
    for path in (tmp_path / "train" / "checkpoint.pt", tmp_path / "train" / "best.pt", tmp_path / "polish" / "best.pt"):
        assert _tensors_on_cpu(torch.load(path, weights_only=False, map_location=None)), path
    model, _ = ur.load_checkpoint(str(tmp_path / "polish" / "best.pt"))
    assert all(p.device.type == "cpu" for p in model.parameters())


@mps
@pytest.mark.parametrize("first,then", [("mps", "cpu"), ("cpu", "mps")])
def test_a_resume_refuses_another_device(data, tmp_path, first, then):
    out = tmp_path / "run"
    common = ["train", "--data", str(data), "--out", str(out), "--scratch-arch", SCRATCH, "--threads", "1",
              "--loader-threads", "1", "--rounds-per-batch", "1", "--buffer-chunks", "1", "--save-every", "0",
              "--calib-rows", "100000"]
    out.mkdir()
    (out / "STOP").touch()
    assert ur.main(common + ["--device", first]) == 3
    (out / "STOP").unlink()
    assert ur.main(common + ["--device", then]) == 1
    assert f"--device {first}" in (out / "status.log").read_text()
    assert ur.main(common + ["--device", first]) == 0


def test_mps_on_a_host_without_it_refuses(data, tmp_path, monkeypatch):
    monkeypatch.setattr(torch.backends.mps, "is_available", lambda: False)
    out = tmp_path / "run"
    assert ur.main(["train", "--data", str(data), "--out", str(out), "--scratch-arch", SCRATCH, "--device", "mps"]) == 1
    assert "MPS is not available" in (out / "status.log").read_text()


@pytest.fixture(scope="module")
def cpu_weighted(data, tmp_path_factory):
    return run_fixture(data, tmp_path_factory.mktemp("cpu-weighted"), weighted=True)


def test_a_weighted_cpu_run_is_bit_identical_with_and_without_the_cpu_flag(data, cpu_weighted, tmp_path):
    assert run_fixture(data, tmp_path, "cpu", weighted=True) == cpu_weighted
    assert all("leaf_w" in np.load(p).files for p in sorted((tmp_path / "cache").glob("train-*.npz")))


@mps
def test_an_mps_corpus_weighted_run_tracks_the_cpu_run(data, cpu_weighted, tmp_path):
    """The lanes' device plan: train and polish on MPS with --corpus-weight (the batch's row weights and the
    cache's leaf weights reach the device), the cache on the CPU."""
    got = run_fixture(data, tmp_path, "mps", weighted=True, cache_device="cpu")
    _close(got["train"], cpu_weighted["train"], MPS_REL_TOL["train"])
    _close(got["polish"], cpu_weighted["polish"], MPS_REL_TOL["polish"])


def _cache_copy(cpu_root, tmp_path) -> Path:
    cache = tmp_path / "cache"
    shutil.copytree(cpu_root[0] / "cache", cache)
    return cache


def _shard_bytes(cache: Path) -> dict:
    return {p.name: (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest()) for p in sorted(cache.glob("*.npz"))}


def _cache_argv(data, cpu_root, cache, *extra):
    return ["cache", "--ckpt", str(cpu_root[0] / "train" / "best.pt"), "--data", str(data), "--out", str(cache),
            "--threads", "1", "--group-chunks", "1", "--calib-rows", "100000", *extra]



def test_joint_fit_and_cache_use_pinned_outcomes_without_raw_shards(data, tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from sz2_cache_arm import partition_args
    recorded, = json.loads((data / "manifest.json").read_bytes())["stores"]
    local = tmp_path / "outcomes"
    (local / "shards").mkdir(parents=True)
    manifest = Path(recorded) / "manifest.json"
    shutil.copyfile(manifest, local / manifest.name)
    for sidecar in (Path(recorded) / "shards").glob("*.json"):
        shutil.copyfile(sidecar, local / "shards" / sidecar.name)
    digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    pin = ["--store-map", f"{recorded}={local}", "--outcome-manifest-pin", f"{local}={digest}"]
    assert not list(local.rglob("*.jsonl"))
    train_dir = tmp_path / "fit"
    train = ["train", "--data", str(data), "--calib-data", str(data), "--out", str(train_dir), "--device", "cpu",
             "--scratch-arch", SCRATCH, "--threads", "1", "--loader-threads", "1",
             "--rounds-per-batch", "1", "--epochs", "1", "--buffer-chunks", "1"]
    assert ur.main([*train, *pin]) == 0
    recipe = json.loads((train_dir / "run.json").read_text())
    assert recipe["outcome_manifest_pin"] == [pin[-1]]
    cache_dir = tmp_path / "cache"
    cache = partition_args(train_dir / "best.pt", cache_dir, recipe, 0, threads=1, use_recipe_calibration=True)
    assert ur.main(cache) == 0
    assert (cache_dir / "calib-0000.npz").is_file()
    assert list(cache_dir.glob("train-*.npz"))
    cache[cache.index("--outcome-manifest-pin") + 1] = f"{local}={'0' * 64}"
    with pytest.raises(ur.UnifiedReadoutError, match="outcome manifest pins differ"):
        ur.main(cache)
    with pytest.raises(ur.us.UnifiedSeqError, match="outcome manifest differs"):
        ur.main([*cache, "--out", str(tmp_path / "wrong")])

    index = ur.us.OutcomeIndex(pinned_manifests={str(local): digest})
    with pytest.raises(ur.us.UnifiedSeqError, match="cluster index is outside the store"):
        index.rounds(str(local), -1)

    malformed = json.loads((local / manifest.name).read_bytes())
    first = min(malformed["shards"], key=lambda shard: Path(shard["path"]).name)
    first["cluster"] = len(malformed["shards"])
    (local / first["sidecar"]).unlink()
    raw = json.dumps(malformed).encode()
    (local / manifest.name).write_bytes(raw)
    index = ur.us.OutcomeIndex(pinned_manifests={str(local): hashlib.sha256(raw).hexdigest()})
    with pytest.raises(ur.us.UnifiedSeqError, match="manifest cluster order differs"):
        index.rounds(str(local), 0)


@pytest.mark.parametrize("wrong_scope", ["unused", "missing"])
def test_outcome_pins_cover_resolved_stores_even_with_raw_shards(data, cpu_root, tmp_path, wrong_scope):
    recorded, = json.loads((data / "manifest.json").read_bytes())["stores"]
    store = Path(recorded)
    assert list((store / "shards").glob("*.jsonl"))
    pin = f"{store}={hashlib.sha256((store / 'manifest.json').read_bytes()).hexdigest()}"
    inputs = ["--outcome-manifest-pin", pin]
    if wrong_scope == "unused":
        inputs.extend(("--outcome-manifest-pin", f"{tmp_path / 'elsewhere'}={'0' * 64}"))
    else:
        other_store = tmp_path / "other-store"
        shutil.copytree(store, other_store)
        calib = tmp_path / "calib"
        (calib / "hist").mkdir(parents=True)
        manifest = json.loads((data / "manifest.json").read_bytes())
        manifest["stores"] = [str(other_store)]
        raw = json.dumps(manifest).encode()
        (calib / "manifest.json").write_bytes(raw)
        history = json.loads((data / "hist/manifest.json").read_bytes())
        history["source_extract_manifest_sha256"] = hashlib.sha256(raw).hexdigest()
        (calib / "hist/manifest.json").write_text(json.dumps(history))
        inputs.extend(("--calib-data", str(calib)))

    fit = tmp_path / "fit"
    train = ["train", "--data", str(data), "--out", str(fit), "--device", "cpu",
             "--scratch-arch", SCRATCH, "--threads", "1", *inputs]
    assert ur.main(train) == 1
    failure = (fit / "status.log").read_text()
    assert "must cover exactly the resolved stores" in failure and f"{wrong_scope}=['" in failure
    assert not (fit / "run.json").exists()

    cache = tmp_path / "cache"
    with pytest.raises(ur.UnifiedReadoutError, match=rf"must cover exactly the resolved stores: .*{wrong_scope}=\['"):
        ur.main(_cache_argv(data, cpu_root, cache, *inputs))
    assert not cache.exists()


def test_a_cpu_cache_records_its_device(cpu_root):
    cache = cpu_root[0] / "cache"
    assert json.loads((cache / ur.CACHE_DEVICE).read_text()) == {"device": "cpu"}


@pytest.mark.parametrize("record", [True, False], ids=["recorded-cpu", "metadata-free"])
def test_a_cpu_cache_refuses_an_mps_producer_and_keeps_its_shards(data, cpu_root, tmp_path, monkeypatch, record):
    cache = _cache_copy(cpu_root, tmp_path)
    if not record:
        (cache / ur.CACHE_DEVICE).unlink()          # a cache written before producers recorded a device
    (cache / "train-0000.npz").unlink()             # a shard still to make: the run would write before the fix
    before = _shard_bytes(cache)
    monkeypatch.setattr(torch.backends.mps, "is_available", lambda: True)
    with pytest.raises(ur.UnifiedReadoutError, match="cpu"):
        ur.main(_cache_argv(data, cpu_root, cache, "--device", "mps"))
    assert _shard_bytes(cache) == before
    assert (cache / ur.CACHE_DEVICE).exists() == record


@pytest.mark.parametrize("record", [True, False], ids=["recorded-cpu", "metadata-free"])
def test_a_cpu_cache_continues_on_the_cpu(data, cpu_root, tmp_path, record):
    cache = _cache_copy(cpu_root, tmp_path)
    if not record:
        (cache / ur.CACHE_DEVICE).unlink()
    want = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(cache.glob("*.npz"))}
    (cache / "train-0000.npz").unlink()
    kept = _shard_bytes(cache)
    assert ur.main(_cache_argv(data, cpu_root, cache, "--device", "cpu")) == 0
    after = _shard_bytes(cache)
    assert {k: after[k] for k in kept} == kept         # kept shards are not rewritten
    assert {k: v[1] for k, v in after.items()} == want  # the remade shard is the one the first run made
    assert json.loads((cache / ur.CACHE_DEVICE).read_text()) == {"device": "cpu"}


def test_the_first_producer_binds_a_cache_for_every_worker(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    ur.bind_cache_device(cache, "mps")
    ur.bind_cache_device(cache, "mps")               # another mps worker, or an mps resume, continues
    with pytest.raises(ur.UnifiedReadoutError, match="--device mps, not --device cpu"):
        ur.bind_cache_device(cache, "cpu")
    assert sorted(p.name for p in cache.iterdir()) == [ur.CACHE_DEVICE]


def test_an_mps_cache_refuses_a_cpu_worker_through_main(data, cpu_root, tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    ur.bind_cache_device(cache, "mps")
    with pytest.raises(ur.UnifiedReadoutError, match="--device mps"):
        ur.main(_cache_argv(data, cpu_root, cache, "--worker", "1", "--workers", "2"))
    assert sorted(p.name for p in cache.iterdir()) == [ur.CACHE_DEVICE]


@pytest.mark.parametrize("rounds", ["0", "-1"])
def test_cache_refuses_nonpositive_encode_batches(data, cpu_root, tmp_path, rounds):
    cache = tmp_path / "cache"
    with pytest.raises(ur.UnifiedReadoutError, match="--encode-rounds-per-batch must be positive"):
        ur.main(_cache_argv(data, cpu_root, cache, "--encode-rounds-per-batch", rounds))
    assert not cache.exists()


def test_cache_refuses_mixed_encode_batches(data, cpu_root, tmp_path):
    cache = _cache_copy(cpu_root, tmp_path)
    before = _shard_bytes(cache)
    custom = ["--encode-rounds-per-batch", "4"]
    with pytest.raises(ur.UnifiedReadoutError, match="use --encode-rounds-per-batch 32"):
        ur.main(_cache_argv(data, cpu_root, cache, *custom))
    (cache / ur.CACHE_ENCODE).unlink()
    with pytest.raises(ur.UnifiedReadoutError, match="existing shards have the default encode batch size"):
        ur.main(_cache_argv(data, cpu_root, cache, *custom))
    assert _shard_bytes(cache) == before
    assert not (cache / ur.CACHE_ENCODE).exists()


@pytest.mark.parametrize("sample", [[], ["--sample-train-rows", "100000"]])
def test_cache_uses_trainer_calibration_for_polish(data, cpu_root, tmp_path, sample):
    other = extract_dir(write_store(tmp_path / "other-store", [synthetic_cluster(seed) for seed in range(1100, 1108)]),
                        tmp_path / "other", calib=0.5, task_clusters=1)
    cache = tmp_path / "cache"
    command = _cache_argv(data, cpu_root, cache, *sample)
    assert ur.main([*command, "--calib-data", str(other)]) == 0
    baseline = tmp_path / "baseline"
    assert ur.main(_cache_argv(data, cpu_root, baseline, *sample)) == 0
    selected = tmp_path / "selected"
    assert ur.main(_cache_argv(other, cpu_root, selected, *sample)) == 0

    def arrays(path):
        with np.load(path) as shard:
            return {k: shard[k] for k in shard.files}

    actual = arrays(cache / "calib-0000.npz")
    expected = arrays(selected / "calib-0000.npz")
    assert actual.keys() == expected.keys()
    for key in actual:
        np.testing.assert_array_equal(actual[key], expected[key])
    original = arrays(baseline / "calib-0000.npz")
    assert any(not np.array_equal(actual[k], original[k]) for k in actual)
    for shard in baseline.glob("train-*.npz"):
        cached = arrays(cache / shard.name)
        for key, value in arrays(shard).items():
            np.testing.assert_array_equal(cached[key], value)
    for rejected in (command, [*command, "--calib-data", str(data)],
                     _cache_argv(data, cpu_root, baseline, *sample, "--calib-data", str(other))):
        with pytest.raises(ur.UnifiedReadoutError, match="calibration"):
            ur.main(rejected)
    checkpoint = cpu_root[0] / "train/best.pt"
    polish = tmp_path / "polish"
    assert ur.main(["polish", "--ckpt", str(checkpoint), "--cache", str(cache), "--out", str(polish),
                    "--epochs", "1", "--threads", "1", "--batch", "32"]) == 0
    assert " POLISH DONE " in (polish / "status.log").read_text().splitlines()[-1]
    (cache / ur.CACHE_ENCODE).unlink()
    with pytest.raises(ur.UnifiedReadoutError, match="calibration"):
        ur.main(_cache_argv(data, cpu_root, cache))


def test_cache_releases_source_arrays_before_encoding_the_next_group(data, cpu_root, tmp_path, monkeypatch):
    calibration = []
    chunks = []
    encoded = []
    observations = []
    load_calib = ur.us.load_calib
    load_part = ur.us.load_unified_part
    encode = ur.cache_arrays

    def observed_calib(*args, **kwargs):
        part = load_calib(*args, **kwargs)
        calibration.append(weakref.ref(part["X"]))
        return part

    def observed_part(*args, **kwargs):
        part = load_part(*args, **kwargs)
        chunks.append(weakref.ref(part["X"]))
        return part

    def observed_encode(model, part, **kwargs):
        if encoded:
            observations.append(tuple(sum(ref() is not None for ref in refs)
                                      for refs in (calibration, chunks, encoded)))
        encoded.append(weakref.ref(part["X"]))
        return encode(model, part, **kwargs)

    monkeypatch.setattr(ur.us, "load_calib", observed_calib)
    monkeypatch.setattr(ur.us, "load_unified_part", observed_part)
    monkeypatch.setattr(ur, "cache_arrays", observed_encode)
    output = tmp_path / "cache"
    assert ur.main(_cache_argv(data, cpu_root, output)) == 0
    assert observations and all(counts == (0, 0, 0) for counts in observations), observations
    assert (output / "DONE.0").is_file()


def test_sampled_cache_keeps_historical_chunk_selection():
    entries = [{"index": index, "rows": rows} for index, rows in enumerate([3, 9, 1, 8, 4, 3])]
    chosen = ur.sample_entries(entries, 7, 7)
    assert [entry["index"] for entry in chosen] == [0, 2, 5]
    assert ur.sample_entries(entries, None, 7) is entries
    assert ur.sample_entries(entries, 28, 7) is entries


def test_sampled_cache_workers_resume_and_feed_the_real_polisher(cpu_root, tmp_path):
    clusters = [synthetic_cluster(seed) for seed in range(1000, 1008)]
    data = extract_dir(write_store(tmp_path / "store", clusters), tmp_path / "data",
                       calib=0.25, task_clusters=1)
    entries = ur.us.entries_for([str(data)], "train")
    chosen = sorted(np.random.default_rng([7, 0x5A3C]).permutation(len(entries))[:3])
    cap = sum(entries[index]["rows"] for index in chosen)
    full, sampled, polish = (tmp_path / name for name in ("full", "sampled", "polish"))
    weights = ["--corpus-weight", f"{data}=policy:2,reply:2"]
    base = ["--seed", "7", *weights]
    assert ur.main(_cache_argv(data, cpu_root, full, *base)) == 0
    assert json.loads((full / ur.CACHE_ENCODE).read_text()) == {"rounds_per_batch": ur.CACHE_DEFAULT_ENCODE_ROUNDS}
    assert "sample" not in json.loads((full / "DONE.0").read_text())
    full_shards = _shard_bytes(full)
    sample = ["--sample-train-rows", str(cap)]
    with pytest.raises(ur.UnifiedReadoutError, match="sampled selection"):
        ur.main(_cache_argv(data, cpu_root, full, *base, *sample))
    (full / ur.CACHE_ENCODE).unlink()
    with pytest.raises(ur.UnifiedReadoutError, match="no sampled selection binding"):
        ur.main(_cache_argv(data, cpu_root, full, *base, *sample))
    assert _shard_bytes(full) == full_shards
    assert not (full / ur.CACHE_ENCODE).exists()
    with pytest.raises(ur.UnifiedReadoutError, match="fits no training chunks"):
        ur.main(_cache_argv(data, cpu_root, sampled, *base, "--sample-train-rows", "1"))
    assert not sampled.exists()

    def work(worker, *extra):
        return ur.main(_cache_argv(data, cpu_root, sampled, *base, "--workers", "2", "--worker", str(worker), *extra))

    assert work(1, *sample) == 0
    partial = _shard_bytes(sampled)
    assert set(partial) == {"train-0001.npz"}
    for options in ([], ["--sample-train-rows", str(cap + 1)],
                    [*sample, "--seed", "8"], [*sample, "--group-chunks", "2"], [*sample, "--workers", "3"]):
        with pytest.raises(ur.UnifiedReadoutError, match="sampled selection or worker layout differs"):
            work(0, *options)
        assert _shard_bytes(sampled) == partial

    assert work(0, *sample) == 0
    assert work(1, *sample) == 0
    finished = _shard_bytes(sampled)
    assert finished["train-0001.npz"] == partial["train-0001.npz"]
    assert finished["calib-0000.npz"][1] == full_shards["calib-0000.npz"][1]
    for group, original in enumerate(chosen):
        assert finished[f"train-{group:04d}.npz"][1] == full_shards[f"train-{original:04d}.npz"][1]
    witness = dict(cap_rows=cap, seed=7, chunks=3, rows=cap, of_chunks=len(entries),
                   of_rows=sum(entry["rows"] for entry in entries))
    first, second = (json.loads((sampled / f"DONE.{worker}").read_text()) for worker in range(2))
    assert first == second == {"groups": 3, "chunks": 3, "sample": witness, "corpus_weight": weights[1:]}

    ckpt = cpu_root[0] / "train/best.pt"
    assert ur.main(["polish", "--ckpt", str(ckpt), "--cache", str(sampled), "--out", str(polish),
                    "--epochs", "1", "--threads", "1", "--batch", "32"]) == 0
    assert " POLISH DONE " in (polish / "status.log").read_text().splitlines()[-1]


def test_calibration_only_internal_cache_resumes_and_feeds_polish(data, cpu_root, tmp_path, monkeypatch):
    local, external, polished = (tmp_path / name for name in ("local", "external", "polished"))
    uuid = "test-volume"
    with pytest.raises(ur.UnifiedReadoutError, match="mutually exclusive"):
        ur.cache_placement(local, external, uuid, internal_stride=9, calibration_only_internal=True)
    placement = ur.cache_placement(local, external, uuid, calibration_only_internal=True)
    legacy = ur.cache_placement(local, external, uuid)

    def separate_devices(cache, remote):
        assert (cache, remote) == (local, external)

    monkeypatch.setattr(ur, "_require_separate_cache_device", separate_devices)
    parser = ur.build_parser()
    args = parser.parse_args(_cache_argv(data, cpu_root, local, "--sample-train-rows", "100000",
                                        "--compress-cache", "--workers", "2", "--worker", "1"))
    floors = {local: 0, external: 0}
    assert ur.cache(args, placement=placement, write_floors=floors) == 0
    partial = _shard_bytes(external)
    assert set(partial) == {"train-0001.npz"}
    assert not _shard_bytes(local)

    args.worker = 0
    with pytest.raises(ur.UnifiedReadoutError, match="shard placement differs"):
        ur.cache(args, placement=legacy, write_floors=floors)
    assert ur.cache(args, placement=placement, write_floors=floors) == 0
    args.worker = 1
    assert ur.cache(args, placement=placement, write_floors=floors) == 0
    assert set(_shard_bytes(local)) == {"calib-0000.npz"}
    assert set(_shard_bytes(external)) == {"train-0000.npz", "train-0001.npz"}
    assert _shard_bytes(external)["train-0001.npz"] == partial["train-0001.npz"]
    binding = json.loads((external / ur.CACHE_ENCODE).read_text())
    assert binding == json.loads((local / ur.CACHE_ENCODE).read_text())
    assert binding["placement"]["layout"] == "calibration-only-internal"

    polish = parser.parse_args(["polish", "--ckpt", args.ckpt, "--cache", str(local), "--out", str(polished),
                                "--epochs", "2", "--batch", "32", "--lr", "3e-4", "--threads", "1"])
    with pytest.raises(ur.UnifiedReadoutError, match="shard placement differs"):
        ur.polish(polish, placement=legacy)
    misplaced = local / "train-0000.npz"
    os.link(external / misplaced.name, misplaced)
    with pytest.raises(ur.UnifiedReadoutError, match="invalid striped cache shard placement"):
        ur.polish(polish, placement=placement)
    misplaced.unlink()
    assert ur.polish(polish, placement=placement) == 0
    assert _digest(polished / "best.pt") == cpu_root[1]["digest"]["polish"]


@pytest.mark.parametrize("arm", ["M", "RT4-M-A"])
def test_medium_cache_bounds_encode_rounds_for_calibration_and_training(cpu_root, tmp_path, monkeypatch, arm):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from sz2_cache_arm import cache_partition

    clusters = [synthetic_cluster(s) for s in range(1000, 1012)]
    data = extract_dir(write_store(tmp_path / "store", clusters), tmp_path / "data",
                       calib=0.5, task_clusters=1)
    joint = tmp_path / "joint"
    train = joint / "M" / "train"
    train.mkdir(parents=True)
    checkpoint = train / "best.pt"
    shutil.copyfile(cpu_root[0] / "train" / "best.pt", checkpoint)
    sha = hashlib.sha256(checkpoint.read_bytes()).hexdigest()
    (joint / "launcher.status").write_text("LANE DONE sz2-joint-v1 t joint arms complete rc=0\n")
    (train / "status.log").write_text(f"t UTR DONE best={checkpoint} sha256={sha}\n")
    weights = [f"{data}=policy:2,reply:2"]
    recipe = tmp_path / "recipe.json"
    recipe.write_text(json.dumps({"seed": 1, "data": [str(data)], "store_map": [],
                                  "exclude_seed_window": [], "corpus_weight": weights}))
    recipe_sha = hashlib.sha256(recipe.read_bytes()).hexdigest()
    output = tmp_path / "cache"
    if arm == "RT4-M-A":
        import rt4m_cache
        monkeypatch.setattr(rt4m_cache.rt4m_joint, "RECIPE_SHA256", recipe_sha)
        monkeypatch.setattr(rt4m_cache.rt4m_joint, "completed_inputs",
                            lambda root, source: (checkpoint, sha, json.loads(source.read_text())))

        def produce():
            return rt4m_cache.partition(joint, output, 0, recipe, encode_rounds=4)
    else:
        def produce():
            return cache_partition(joint, "M", 0, output, recipe, recipe_sha)

    legacy = output / ("A" if arm == "RT4-M-A" else "M") / f"{sha}-{recipe_sha}"
    baseline_args = _cache_argv(data, cpu_root, legacy, "--group-chunks", "24", "--corpus-weight", weights[0])

    batches = []
    forward = ur.us.trunk_forward

    def count_rounds(model, batch):
        batches.append(len(batch["tok_int"]))
        return forward(model, batch)

    monkeypatch.setattr(ur.us, "trunk_forward", count_rounds)
    assert ur.main(baseline_args) == 0
    assert len(batches) == 2 and min(batches) > 4
    full = batches.copy()
    before = _shard_bytes(legacy)
    batches.clear()

    assert produce() == 0
    cache = legacy.with_name(f"{legacy.name}-encode4")
    expected = [min(4, total - start) for total in full for start in range(0, total, 4)]
    assert batches == expected
    assert _shard_bytes(legacy) == before
    assert set(_shard_bytes(cache)) == set(before)
    for name in before:
        with np.load(legacy / name) as want, np.load(cache / name) as got:
            assert got.files == want.files
            for key in want.files:
                if key in ("S", "c"):
                    np.testing.assert_allclose(got[key], want[key], rtol=1e-3, atol=5e-4)
                else:
                    np.testing.assert_array_equal(got[key], want[key])

    batches.clear()
    assert produce() == 0
    assert not batches
    with pytest.raises(ur.UnifiedReadoutError, match="use --encode-rounds-per-batch 4"):
        ur.main(_cache_argv(data, cpu_root, cache))


BENCH = Path(__file__).resolve().parents[1] / "scripts" / "bench_unified_readout_device.py"


def _bench(*argv, timeout=120):
    return subprocess.run([sys.executable, str(BENCH), *argv], capture_output=True, text=True, timeout=timeout)


def _empty_shard(path: Path) -> None:
    z = {"S": np.zeros((0, 1), np.float16), "c": np.zeros((0, 1), np.float16), "leaf_row": np.zeros(0, np.int32)}
    np.savez(path, **z)


@pytest.mark.parametrize("shards", ["none", "empty"])
def test_the_polish_bench_fails_on_a_cache_with_no_batch(cpu_root, tmp_path, shards):
    cache = tmp_path / "cache"
    cache.mkdir()
    if shards == "empty":
        _empty_shard(cache / "train-0000.npz")
        _empty_shard(cache / "train-0001.npz")
    try:
        res = _bench("polish", "--ckpt", str(cpu_root[0] / "train" / "best.pt"), "--cache", str(cache), "--steps", "2",
                     "--warmup", "0", timeout=60)
    except subprocess.TimeoutExpired:
        pytest.fail("the bench spun without a batch")
    assert res.returncode != 0
    assert ("no train-*.npz shards" if shards == "none" else "yielded no batch") in res.stderr, res.stderr


@pytest.mark.parametrize("flag", [("--steps", "0"), ("--warmup", "-1"), ("--batch", "0")])
def test_the_polish_bench_refuses_bad_counts(cpu_root, tmp_path, flag):
    res = _bench("polish", "--ckpt", str(cpu_root[0] / "train" / "best.pt"), "--cache", str(cpu_root[0] / "cache"), *flag)
    assert res.returncode == 2 and flag[0] in res.stderr, res.stderr


def test_the_polish_bench_wall_interval_covers_the_load_it_reports(cpu_root, monkeypatch):
    import importlib.util
    spec = importlib.util.spec_from_file_location("bench_unified_readout_device", BENCH)
    bench = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bench)
    real_load = np.load

    def slow_load(path, *a, **k):
        if Path(path).name.startswith("train-"):
            time.sleep(0.3)
        return real_load(path, *a, **k)
    monkeypatch.setattr(np, "load", slow_load)
    args = bench.build_parser().parse_args(["polish", "--ckpt", str(cpu_root[0] / "train" / "best.pt"),
                                            "--cache", str(cpu_root[0] / "cache"), "--batch", "1000000",
                                            "--warmup", "0", "--steps", "1", "--threads", "1"])
    out = bench.bench_polish(args)
    assert out["steps"] == 1 and out["share"]["shard_load"] > 0
    assert out["wall_s"] >= out["step_s_median"] >= 0.3       # the one timed step, its shard load included
    assert out["recipe"] == bench.POLISH_RECIPE


@pytest.mark.parametrize("device", ["cpu", pytest.param("mps", marks=mps)])
def test_buffer_report_matches_the_full_prefix_after_resume(tmp_path, device):
    clusters = [synthetic_cluster(s) for s in range(1000, 1012)]
    data = extract_dir(write_store(tmp_path / "store", clusters), tmp_path / "data",
                       calib=0.25, task_clusters=1)
    common = ["train", "--data", str(data), "--scratch-arch", SCRATCH, "--threads", "1",
              "--loader-threads", "1", "--rounds-per-batch", "1", "--buffer-chunks", "1",
              "--epochs", "2", "--save-every", "999999", "--device", device]
    baseline, split = tmp_path / "baseline", tmp_path / "split"
    invalid = tmp_path / "invalid"
    assert ur.main(common + ["--out", str(invalid), "--pause-at-report"]) == 1
    assert "--pause-at-report requires --report-buffer" in (invalid / "status.log").read_text()
    common.extend(["--report-buffer", "2"])
    assert ur.main(common + ["--out", str(baseline)]) == 0
    split.mkdir()
    stop = split / "STOP"
    stop.touch()
    assert ur.main(common + ["--out", str(split)]) == 3
    report = "epoch-1-buffer-2.json"
    assert not (split / report).exists()
    stop.unlink()
    resume = common + ["--out", str(split)]
    pause = resume + ["--pause-at-report"]
    assert ur.main(pause) == 7
    actual = json.loads((split / report).read_text())
    assert actual["epoch"] == 1 and actual["completed_buffers"] == 2
    assert actual["rows"] > 0 and actual["leaves"] > 0
    assert actual["train"]["leaf_value"] > 0 and actual["train"]["policy"] > 0
    checkpoint = split / "checkpoint.pt"
    saved = torch.load(checkpoint, weights_only=False)
    assert (saved["state"]["epoch"], saved["state"]["buffer"]) == (0, 2)
    assert not (split / "epoch-2-buffer-2.json").exists()
    assert not (split / "best.pt").exists()
    assert "UTR PAUSED at epoch 1 buffer 2/" in (split / "status.log").read_text()

    checkpoint_bytes = checkpoint.read_bytes()
    (split / report).unlink()
    stop.touch()
    assert ur.main(pause) == 3
    stop.unlink()
    assert ur.main(pause) == 7
    assert checkpoint.read_bytes() == checkpoint_bytes
    assert json.loads((split / report).read_text()) == actual
    assert ur.main(resume) == 0

    # MPS reductions vary in their last bits between runs with the same recipe.
    loss_tol = 0 if device == "cpu" else MPS_REL_TOL["train"]
    for name in ("epoch-1-buffer-2.json", "epoch-2-buffer-2.json"):
        got = json.loads((split / name).read_text())
        want = json.loads((baseline / name).read_text())
        _close(got.pop("train"), want.pop("train"), loss_tol)
        assert got == want
    expected = torch.load(baseline / "checkpoint.pt", weights_only=False)
    finished = torch.load(checkpoint, weights_only=False)
    assert finished["run"] == expected["run"]
    assert finished["state"]["epoch"] == expected["state"]["epoch"] == 2
    assert finished["opt"]["param_groups"] == expected["opt"]["param_groups"]
    steps = {key: row["step"].item() for key, row in finished["opt"]["state"].items()}
    assert steps == {key: row["step"].item() for key, row in expected["opt"]["state"].items()}
    if device == "cpu":
        for key in ("model", "opt"):
            torch.testing.assert_close(finished[key], expected[key], rtol=0, atol=0)


def test_timed_resume_preserves_epoch_training_metrics_without_a_report(data, tmp_path):
    args = ["train", "--data", str(data), "--scratch-arch", SCRATCH, "--threads", "1",
            "--loader-threads", "1", "--rounds-per-batch", "1", "--buffer-chunks", "1", "--epochs", "1"]
    full, split, legacy = (tmp_path / name for name in ("full", "split", "legacy"))
    assert ur.main(args + ["--out", str(full)]) == 0
    assert ur.main(args + ["--out", str(split), "--max-seconds", "0.0001"]) == 3
    saved = torch.load(split / "checkpoint.pt", weights_only=False)
    assert saved["state"]["buffer"] == 1
    saved["state"].pop("epoch_sums", None)
    legacy.mkdir()
    torch.save(saved, legacy / "checkpoint.pt")
    recover = args + ["--out", str(split), "--recover-checkpoint-sha256"]
    assert ur.main(recover + ["0" * 64]) == 1
    assert "checkpoint SHA256 mismatch" in (split / "status.log").read_text().splitlines()[-1]
    digest = hashlib.sha256((split / "checkpoint.pt").read_bytes()).hexdigest()
    assert ur.main(recover + [digest]) == 0
    baseline = torch.load(full / "checkpoint.pt", weights_only=False)
    resumed = torch.load(split / "checkpoint.pt", weights_only=False)
    assert resumed["state"]["history"][0]["train"] == baseline["state"]["history"][0]["train"]
    torch.testing.assert_close(resumed["opt"], baseline["opt"], rtol=0, atol=0)
    torch.testing.assert_close(resumed["model"], baseline["model"], rtol=0, atol=0)
    assert ur.main(args + ["--out", str(legacy)]) == 0
    old = torch.load(legacy / "checkpoint.pt", weights_only=False)
    assert old["state"]["history"][0]["train_start_buffer"] == 1
    torch.testing.assert_close(old["model"], baseline["model"], rtol=0, atol=0)


@pytest.mark.parametrize("medium_device", ["cpu", "mps"])
def test_size_stop_rule_consumes_warm_trainer_reports(cpu_root, data, tmp_path, medium_device):
    if medium_device == "mps" and not torch.backends.mps.is_available():
        pytest.skip("MPS unavailable")
    # The same weights in distinct checkpoints isolate device and reporting differences.
    original = cpu_root[0] / "train" / "best.pt"
    saved = torch.load(original, weights_only=False, map_location="cpu")
    saved["fixture_arm"] = "medium"
    other = tmp_path / "medium-init.pt"
    torch.save(saved, other)
    gate = [sys.executable, str(Path(__file__).resolve().parents[1] / "scripts" / "sz2_offline_gate.py"),
            "--buffer", "1"]
    for arm, init in (("small", original), ("medium", other)):
        out = tmp_path / arm
        assert ur.main(["train", "--data", str(data), "--out", str(out), "--init-readout-ckpt", str(init),
                        "--threads", "1", "--loader-threads", "1", "--rounds-per-batch", "1",
                        "--buffer-chunks", "1", "--report-buffer", "1",
                        "--device", "cpu" if arm == "small" else medium_device,
                        "--corpus-weight", f"{data}=policy:2,reply:2"]) == 0
        gate.extend([f"--{arm}", str(out), f"--{arm}-init-sha", hashlib.sha256(init.read_bytes()).hexdigest()])

    def decision(expected_rc, expected_text):
        result = subprocess.run(gate, capture_output=True, text=True)
        assert result.returncode == expected_rc, (result.stdout, result.stderr)
        assert expected_text in result.stdout + result.stderr

    decision(3, "FAIL-OFFLINE")
    for name, threshold in (("leaf_value", 0.002), ("policy", 0.015)):
        for arm, loss in (("small", threshold), ("medium", 0)):
            path = tmp_path / arm / "epoch-1-buffer-1.json"
            report = json.loads(path.read_text())
            report["train"].update(leaf_value=0, policy=0)
            report["train"][name] = loss
            path.write_text(json.dumps(report))
        decision(0, "CONTINUE")
    settings = tmp_path / "medium" / "run.json"
    original_settings = settings.read_text()
    recipe = json.loads(original_settings)
    assert recipe["corpus_weight"] == [f"{data}=policy:2,reply:2"]
    settings.write_text(json.dumps({**recipe, "corpus_weight": [f"{data}=policy:1,reply:2"]}))
    decision(2, "training settings")
    settings.write_text(original_settings)
    report["rows"] += 1
    path.write_text(json.dumps(report))
    decision(2, "prefix counts differ")
    path.unlink()
    decision(2, "INVALID")
    gate[-1] = "0" * 64
    decision(2, "expected warm start")


@pytest.mark.skipif(os.name == "nt", reason="POSIX volume without hard links")
def test_cache_marker_resume_after_interrupted_publication(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    def no_links(*args):
        raise OSError(errno.ENOTSUP, "volume without hard links")

    def interrupt(*args):
        raise InterruptedError("fixture interruption before rename")

    monkeypatch.setattr(os, "link", no_links)
    with monkeypatch.context() as fault:
        fault.setattr(os, "replace", interrupt)
        with pytest.raises(InterruptedError):
            ur.bind_cache_device(tmp_path, "cpu")
    assert not (tmp_path / ur.CACHE_DEVICE).exists()

    barrier = Barrier(2, timeout=10)

    def simultaneous(*args):
        barrier.wait()
        no_links()

    monkeypatch.setattr(os, "link", simultaneous)
    with ThreadPoolExecutor(2) as pool:
        winners = list(pool.map(lambda device: ur._cache_marker(tmp_path, ur.CACHE_DEVICE, {"device": device}),
                                ("cpu", "mps")))
    assert winners[0] == winners[1] == json.loads((tmp_path / ur.CACHE_DEVICE).read_text())
    other = "cpu" if winners[0]["device"] == "mps" else "mps"
    with pytest.raises(ur.UnifiedReadoutError, match="shards were made with"):
        ur.bind_cache_device(tmp_path, other)


def test_polish_exports_input_weights_when_pass_zero_wins(cpu_root, tmp_path):
    root, _ = cpu_root
    source = root / "train" / "best.pt"
    polished = tmp_path / "polished"
    assert ur.main(["polish", "--ckpt", str(source), "--cache", str(root / "cache"),
                    "--out", str(polished), "--epochs", "1", "--batch", "32", "--lr", "3e-4", "--threads", "1"]) == 0
    _, saved = ur.load_checkpoint(polished / "best.pt")
    assert saved["calib"]["polish_epoch"] == 0
    for checkpoint, package in ((source, "input.npz"), (polished / "best.pt", "selected.npz")):
        assert ur.main(["export", "--ckpt", str(checkpoint), "--out", str(tmp_path / package), "--temperature", "1"]) == 0
    with np.load(tmp_path / "input.npz") as expected, np.load(tmp_path / "selected.npz") as selected:
        assert expected.files == selected.files
        for key in expected.files:
            if key != "metadata":
                np.testing.assert_array_equal(selected[key], expected[key], err_msg=key)


def test_polish_end_trick_value_only_masks_cached_labels_and_binds_resume(cpu_root, tmp_path):
    source = cpu_root[0] / "train" / "best.pt"
    cached = cpu_root[0] / "cache"
    with np.load(next(cached.glob("train-*.npz"))) as saved:
        z = dict(saved)
    end = z["leaf_scalars"][:, 2] > 0
    partial, = np.flatnonzero(~end & z["leaf_has_reply"])[:1]
    complete, = np.flatnonzero(end & ~z["leaf_has_reply"])[:1]
    selected = [partial, complete]
    z = {key: value[selected] if key.startswith("leaf_") else value for key, value in z.items()}
    z["leaf_w"] = np.asarray([[2.0, 0.5], [0.75, 1.0]], np.float32)
    cache = tmp_path / "cache"
    cache.mkdir()
    train = cache / "train-0000.npz"
    np.savez(train, **z)
    shutil.copyfile(cached / "calib-0000.npz", cache / "calib-0000.npz")
    (cache / "DONE.0").write_text("{}")
    opts = ["polish", "--ckpt", str(source), "--cache", str(cache), "--epochs", "2",
            "--batch", "1", "--threads", "1", "--epoch-checkpoint"]
    flag = "--end-of-trick-value-only"

    def argv(label, end_only):
        return [*opts, "--out", str(tmp_path / label), *([flag] if end_only else [])]

    for label, end_only in (("default", False), ("end", True)):
        out = tmp_path / label
        out.mkdir()
        stop = out / "STOP"
        stop.touch()
        assert ur.main(argv(label, end_only)) == 3
        state = torch.load(out / ur.POLISH_CHECKPOINT, weights_only=True)
        settings = state["identity"]["settings"]
        assert set(settings) - {"end_of_trick_value_only"} == {
            "cmd", "ckpt", "cache", "out", "epochs", "lr", "weight_decay",
            "reply_weight", "batch", "threads", "seed", "epoch_checkpoint",
        }
        assert ("end_of_trick_value_only" in settings) is end_only
        before = (out / ur.POLISH_CHECKPOINT).read_bytes()
        stop.unlink()
        with pytest.raises(ur.UnifiedReadoutError, match="settings differ"):
            ur.main(argv(label, not end_only))
        assert (out / ur.POLISH_CHECKPOINT).read_bytes() == before
        assert ur.main(argv(label, end_only)) == 0

    end_state = torch.load(tmp_path / "end" / ur.POLISH_CHECKPOINT, weights_only=True)
    assert end_state["epoch"] == 2
    assert all(torch.isfinite(t).all() for t in end_state["model"].values())
    model, initial = ur.load_checkpoint(source)
    body_names = [n for n, _ in model.readout.named_parameters() if n.startswith(ur.BODY_PREFIXES)]
    for from_head, steps in (("value.weight", 2), ("reply.weight", 4)):
        observed = end_state["optimizer"]["state"][body_names.index(from_head)]
        assert observed["step"].item() == steps
        key = f"readout.{from_head}"
        assert not torch.equal(end_state["model"][key], initial["model"][key])

    z["leaf_target"][0] = (int(z["leaf_target"][0]) + 1) % ur.OUTCOME_CLASSES
    np.savez(train, **z)
    assert ur.main(argv("relabelled", True)) == 0
    relabelled = torch.load(tmp_path / "relabelled" / ur.POLISH_CHECKPOINT, weights_only=True)
    for key in ("model", "selected", "optimizer"):
        torch.testing.assert_close(relabelled[key], end_state[key], rtol=0, atol=0)
    _, winner = ur.load_checkpoint(tmp_path / "end" / "best.pt")
    assert winner["run"]["polish"]["end_of_trick_value_only"] is True


@pytest.mark.parametrize("device", ["mps", "cpu"])
def test_a_marker_published_after_the_first_look_is_read_before_the_output_is_classified(tmp_path, monkeypatch,
                                                                                        device):
    cache = tmp_path / "cache"
    cache.mkdir()
    real = ur._cache_has_output

    def worker_b_publishes(out):                     # B binds mps and finishes between A's two looks
        (out / ur.CACHE_DEVICE).write_text(json.dumps({"device": "mps"}))
        (out / "DONE.1").write_text("{}")
        return real(out)
    monkeypatch.setattr(ur, "_cache_has_output", worker_b_publishes)
    if device == "mps":
        ur.bind_cache_device(cache, "mps")
    else:
        with pytest.raises(ur.UnifiedReadoutError, match="--device mps, not --device cpu"):
            ur.bind_cache_device(cache, "cpu")
    assert json.loads((cache / ur.CACHE_DEVICE).read_text()) == {"device": "mps"}


@pytest.mark.parametrize("text", ["", "{\"dev", "[]"], ids=["empty", "torn", "not-an-object"])
def test_an_unreadable_marker_refuses_clearly_after_a_bounded_wait(tmp_path, monkeypatch, text):
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / ur.CACHE_DEVICE).write_text(text)       # what an interrupted non-atomic publisher left behind
    monkeypatch.setattr(ur, "MARKER_WAIT_S", 0.2)
    t0 = time.monotonic()
    with pytest.raises(ur.UnifiedReadoutError, match="unreadable"):
        ur.bind_cache_device(cache, "mps")
    assert time.monotonic() - t0 < 2.0
    assert (cache / ur.CACHE_DEVICE).read_text() == text


def test_a_publisher_killed_before_its_link_leaves_a_cache_that_resumes(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / f"{ur.CACHE_DEVICE}.99999.tmp").write_text("{\"dev")   # killed while writing its private copy
    ur.bind_cache_device(cache, "mps")
    assert json.loads((cache / ur.CACHE_DEVICE).read_text()) == {"device": "mps"}
    ur.bind_cache_device(cache, "mps")


@pytest.mark.parametrize("same_target", [False, True])
def test_mixpolish_checkpoint_reproduces_selected_calibration(cpu_root, tmp_path, same_target):
    root, _ = cpu_root
    source = root / "train" / "best.pt"
    model, _ = ur.load_checkpoint(source)
    cache = root / "cache"
    with np.load(sorted(cache.glob("train-*.npz"))[0]) as z:
        row = z["leaf_row"][:1]
        planes, scalars = z["leaf_planes"][:1], z["leaf_scalars"][:1]
        shard = dict(S=z["S"][row], c=z["c"][row], planes=planes[:, None],
                     scalars=scalars[:, None], tplanes=planes, tscalars=scalars,
                     target=np.zeros(1, dtype=np.int16))
    with torch.no_grad():
        logits, _, _ = ur.mix_forward(model.readout, shard, np.array([0]))
    favorite = logits[0, 0].argmax().item()
    alternative = logits[0, 0].argmin().item()
    shard["target"][:] = alternative
    np.savez(tmp_path / "train-0.npz", **shard)
    shard["target"][:] = alternative if same_target else favorite
    calib = tmp_path / "calib-0.npz"
    np.savez(calib, **shard)

    out = tmp_path / "result"
    assert ur.main(["mixpolish", "--ckpt", str(source), "--cache", str(cache),
                    "--mix", str(tmp_path), "--out", str(out), "--epochs", "1",
                    "--true-weight", "0", "--reply-weight", "0", "--threads", "1"]) == 0
    selected, saved = ur.load_checkpoint(out / "best.pt")
    assert saved["calib"]["mixpolish_epoch"] == (1 if same_target else 0)
    observed = ur.mix_eval(selected.readout, [calib])
    assert observed["mixture_nll"] == pytest.approx(saved["calib"]["mixpolish"]["mixture_nll"])

def test_scratch_matches_warm_medium_layout_and_refuses_stock_resume(data, tmp_path):
    from scripts.rt4m_deepen import deepen
    from scripts.sz2_export_parity import measure_parity

    stock_arch = "d=288,heads=6,enc_layers=6,xattn_layers=6,x_hidden=256"
    matched_arch = stock_arch + ",outcome_history_width=192"
    out = tmp_path / "control"
    args = ["train", "--data", str(data), "--out", str(out), "--threads", "1", "--loader-threads", "1",
            "--rounds-per-batch", "1", "--epochs", "1", "--buffer-chunks", "1", "--report-buffer", "1"]
    assert ur.main([*args, "--scratch-arch", matched_arch, "--pause-at-report"]) == 7
    assert ur.main([*args, "--scratch-arch", stock_arch, "--expect-resume-buffer", "1"]) == 1
    assert "settings differ" in (out / "status.log").read_text()
    assert ur.main([*args, "--scratch-arch", matched_arch, "--expect-resume-buffer", "1"]) == 0

    scratch, saved = ur.load_checkpoint(out / "best.pt")
    source = tmp_path / "small.pt"
    small = ur.build(dict(d=192, heads=4, enc_layers=4, xattn_layers=4, x_hidden=256, card_self_attn=True))
    torch.save(dict(schema=ur.CKPT_SCHEMA, config=small.config, model=small.state_dict()), source)
    warm_path = tmp_path / "warm.pt"
    deepen(source, hashlib.sha256(source.read_bytes()).hexdigest(), warm_path,
           seed=45, medium_keep_outcome_history=True)
    warm, _ = ur.load_checkpoint(warm_path)
    assert scratch.config == warm.config
    assert {k: v.shape for k, v in scratch.state_dict().items()} == {k: v.shape for k, v in warm.state_dict().items()}
    assert saved["run"]["scratch_arch"] == matched_arch and saved["run"]["init_readout_ckpt"] is None
    assert not torch.equal(scratch.trunk.card_id, warm.trunk.card_id)
    package = tmp_path / "control.npz"
    assert ur.main(["export", "--ckpt", str(out / "best.pt"), "--out", str(package), "--temperature", "1"]) == 0
    parity = measure_parity(out / "best.pt", package, str(data), 12, root_heads=True)
    assert parity["rows"] == 12 and parity["parity"] == "OK"
    assert set(parity["max_abs_diff"]) == {"belief", "value", "reply", "outcome", "policy"}


def test_wide_polish_pass_zero_preserves_torch_and_exported_logits(cpu_root, tmp_path, monkeypatch):
    from shengji.ai import unified_readout_numpy as rn

    base = cpu_root[0]
    source, cache = base / "train/best.pt", base / "cache"
    out = tmp_path / "wide"
    evaluate = ur.polish_eval

    def keep_initial_selection(*args, **kwargs):
        scores = evaluate(*args, **kwargs)
        if (out / ur.POLISH_CHECKPOINT).is_file():
            scores["leaf_value_end"] += 100
        return scores

    monkeypatch.setattr(ur, "polish_eval", keep_initial_selection)
    assert ur.main(["polish", "--ckpt", str(source), "--cache", str(cache), "--out", str(out),
                    "--double-readout-width", "--epochs", "1", "--threads", "1", "--batch", "32",
                    "--epoch-checkpoint"]) == 0
    selected = out / "best.pt"
    old, _ = ur.load_checkpoint(source)
    wide, saved = ur.load_checkpoint(selected)
    arch = old.config["readout"]
    assert wide.config == dict(old.config, readout=dict(arch, width=2 * arch["width"]))
    assert saved["calib"]["polish_epoch"] == 0
    old_state, wide_state = old.state_dict(), wide.state_dict()
    trained = torch.load(out / ur.POLISH_CHECKPOINT, weights_only=True)["model"]
    first, second = trained["readout.stem.weight"].chunk(2, dim=0)
    assert (first - second).abs().max() > 1e-4
    body = tuple("readout." + prefix for prefix in ur.BODY_PREFIXES)
    for key in old_state:
        if not key.startswith(body):
            assert torch.equal(old_state[key], wide_state[key]), key
            assert torch.equal(old_state[key], trained[key]), key

    with np.load(cache / "calib-0000.npz") as z, torch.no_grad():
        inputs = ur._polish_tensors(z)[:4]
        torch.testing.assert_close(wide.readout.body(*inputs), old.readout.body(*inputs), rtol=0, atol=2e-5)
        row = z["leaf_row"][0]
        leaves = z["leaf_row"] == row
        planes, scalars = z["leaf_planes"][leaves], z["leaf_scalars"][leaves]
        decision = z["S"][row].astype(np.float32), z["c"][row].astype(np.float32)

    models = []
    for ckpt, name in ((source, "old"), (selected, "wide")):
        package = tmp_path / f"{name}.npz"
        assert ur.main(["export", "--ckpt", str(ckpt), "--out", str(package), "--temperature", "1"]) == 0
        models.append(rn.load_unified_readout_numpy(package))
    old_np, wide_np = models
    for method in ("leaf_value_logits", "leaf_reply_logits"):
        expected = getattr(old_np, method)(decision, planes, scalars)
        actual = getattr(wide_np, method)(decision, planes, scalars)
        np.testing.assert_allclose(actual, expected, rtol=0, atol=2e-5)
    flat = planes.reshape(len(planes), -1)
    for method in ("leaf_value_probs_fused", "leaf_reply_logits_fused"):
        expected = getattr(old_np, method)(old_np.fused_stem(decision), flat, scalars)
        actual = getattr(wide_np, method)(wide_np.fused_stem(decision), flat, scalars)
        np.testing.assert_allclose(actual, expected, rtol=0, atol=2e-5)


@pytest.mark.parametrize("wide", [False, True], ids=["fixed-width", "double-width"])
@pytest.mark.parametrize("device", [
    "cpu",
    pytest.param("mps", marks=mps),
])
def test_polish_restores_exact_epoch_and_winner(cpu_root, tmp_path, monkeypatch, device, wide):
    base = cpu_root[0]
    cache, source = base / "cache", base / "train/best.pt"
    stopped, uninterrupted = tmp_path / "stopped", tmp_path / "whole"
    argv = ["polish", "--ckpt", str(source), "--cache", str(cache), "--epochs", "4",
            "--batch", "32", "--threads", "1", "--device", device, "--epoch-checkpoint"]
    width_flag = "--double-readout-width"
    if wide:
        argv.append(width_flag)

    evaluate = ur.polish_eval
    call = 0

    def selection_fixture(*args, **kwargs):
        nonlocal call
        scores = evaluate(*args, **kwargs)
        # The winner is earlier than the resume boundary.
        scores["leaf_value_end"] += -100.0 if call == 1 else 0.0
        call += 1
        return scores

    monkeypatch.setattr(ur, "polish_eval", selection_fixture)
    assert ur.main([*argv, "--out", str(uninterrupted)]) == 0
    call = 0

    def interrupt(*args, **kwargs):
        if call == 3:
            raise InterruptedError("fixture interruption before calibration")
        return selection_fixture(*args, **kwargs)

    with monkeypatch.context() as fault:
        fault.setattr(ur, "polish_eval", interrupt)
        with pytest.raises(InterruptedError, match="fixture interruption"):
            ur.main([*argv, "--out", str(stopped)])

    checkpoint = stopped / ur.POLISH_CHECKPOINT
    epoch_two = torch.load(checkpoint, weights_only=True)
    assert epoch_two["epoch"] == 2 and epoch_two["best"]["epoch"] == 1
    assert _tensors_on_cpu(epoch_two)
    assert not (stopped / "best.pt").exists()

    before = (stopped / "status.log").read_bytes()
    other_width = argv[:-1] if wide else [*argv, width_flag]
    with pytest.raises(ur.UnifiedReadoutError, match="settings differ"):
        ur.main([*other_width, "--out", str(stopped)])
    with pytest.raises(ur.UnifiedReadoutError, match="settings differ"):
        ur.main([*argv, "--out", str(stopped), "--seed", "2"])
    extra_marker = cache / "DONE.unexpected"
    extra_marker.write_text("{}")
    try:
        with pytest.raises(ur.UnifiedReadoutError, match="cache files or settings differ"):
            ur.main([*argv, "--out", str(stopped)])
    finally:
        extra_marker.unlink()
    assert before == (stopped / "status.log").read_bytes()

    assert ur.main([*argv, "--out", str(stopped)]) == 0
    continued = torch.load(checkpoint, weights_only=True)
    reference = torch.load(uninterrupted / ur.POLISH_CHECKPOINT, weights_only=True)
    assert continued["epoch"] == reference["epoch"] == 4
    assert continued["best"] == reference["best"]
    assert continued["numpy_rng"] == reference["numpy_rng"]
    for key in ("model", "selected", "optimizer", "torch_rng"):
        torch.testing.assert_close(continued[key], reference[key], rtol=0, atol=0)
    if device == "mps":
        assert torch.equal(continued["mps_rng"], reference["mps_rng"])
    assert _digest(stopped / "best.pt") == _digest(uninterrupted / "best.pt")
    lines = (stopped / "status.log").read_text().splitlines()
    assert sum(" POLISH START " in line for line in lines) == 1
    assert sum(" POLISH EPOCH " in line for line in lines) == 4
    assert any(" POLISH RESUME completed_epochs=2" in line for line in lines)
    assert " POLISH DONE best_epoch=1 " in lines[-1]
    with pytest.raises(ur.UnifiedReadoutError, match="already completed"):
        ur.main([*argv, "--out", str(stopped)])


@pytest.mark.parametrize("device", ["cpu", pytest.param("mps", marks=mps)])
@pytest.mark.parametrize("micro", [False, True])
def test_bf16_fit_preserves_fp32_calibration_and_binds_resume(data, tmp_path, monkeypatch, device, micro):
    seen = set()
    build = ur.build

    def observe(*args, **kwargs):
        model = build(*args, **kwargs)

        def record(module, inputs, outputs):
            seen.add((module.training, outputs["leaf_reply"].dtype))

        model.register_forward_hook(record)
        return model

    monkeypatch.setattr("shengji.train.unified_readout.build", observe)
    args = ["train", "--data", str(data), "--out", str(tmp_path), "--scratch-arch", SCRATCH,
            "--device", device, "--epochs", "1", "--threads", "1", "--loader-threads", "1",
            "--rounds-per-batch", "2", "--buffer-chunks", "1", "--report-buffer", "1"]
    if micro:
        args.extend(["--microbatch-rounds", "1"])
    assert ur.main([*args, "--bf16", "--pause-at-report"]) == 7
    assert ur.main(args) == 1
    assert "settings differ" in (tmp_path / "status.log").read_text()
    assert ur.main([*args, "--bf16", "--expect-resume-buffer", "1"]) == 0
    assert seen == {(True, torch.bfloat16), (False, torch.float32)}
    saved = torch.load(tmp_path / "checkpoint.pt", weights_only=False)
    assert saved["run"]["bf16"] is True
    for tensor in saved["model"].values():
        if tensor.is_floating_point():
            assert tensor.dtype == torch.float32 and torch.isfinite(tensor).all()
    assert all(np.isfinite(v) for v in saved["state"]["history"][-1]["calib"].values())


def test_capacity_window_supplies_the_step_count_for_equal_work(data, tmp_path):
    args = ["train", "--data", str(data), "--scratch-arch", SCRATCH, "--epochs", "1",
            "--threads", "1", "--loader-threads", "1", "--rounds-per-batch", "2",
            "--buffer-chunks", "1", "--capacity-stats", "--require-finite-grad"]
    def sample(tag, flags):
        out = tmp_path / tag
        assert ur.main([*args, "--out", str(out), *flags]) == 0
        lines = (out / "status.log").read_text().splitlines()
        value, = [json.loads(line.split(" CAPACITY ")[1]) for line in lines if " CAPACITY " in line]
        return value

    baseline = sample("timed", ["--capacity-window-seconds", "0.0001"])
    assert baseline["steps"] == 1 and baseline["grad_checked"]
    replay = sample("equal-work", ["--max-steps", str(baseline["steps"])])
    assert (replay["rows"], replay["steps"]) == (baseline["rows"], baseline["steps"])
