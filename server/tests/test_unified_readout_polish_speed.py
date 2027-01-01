"""Polish parity under controlled arithmetic and at the threaded minibatch boundary."""
import json
import re
from hashlib import sha256

import numpy as np
import pytest
import torch

from shengji.train import unified_readout as ur

ARCH = dict(d=32, heads=4, enc_layers=1, xattn_layers=1, x_hidden=32, card_self_attn=True)
READOUT = {"dp": 8, "dc": 12, "width": 24, "hidden": 40, "blocks": 2}
VARIANTS = {
    "defer": ["--defer-stats"],
    "prefetch": ["--prefetch", "2"],
    "prefetch_defer": ["--prefetch", "1", "--defer-stats"],
    "resident": ["--resident-shard"],
    "all": ["--prefetch", "2", "--defer-stats", "--resident-shard"],
}
DEVICES = ["cpu", pytest.param("mps", marks=pytest.mark.skipif(
    not torch.backends.mps.is_available(), reason="MPS is not available on this host"))]


def _part(rng, decisions, weighted):
    row = np.repeat(np.arange(decisions, dtype=np.int32), rng.integers(1, 9, size=decisions))
    n = len(row)
    hand = rng.random((n, 54)) < 0.25
    reply = (hand & (rng.random((n, 54)) < 0.2)).astype(np.uint8)
    z = {"S": rng.standard_normal((decisions, 54, READOUT["dp"])).astype(np.float16),
         "c": np.abs(rng.standard_normal((decisions, READOUT["dc"]))).astype(np.float16),
         "leaf_row": row, "leaf_planes": (rng.random((n, 9, 54)) < 0.1).astype(np.uint8),
         "leaf_scalars": rng.standard_normal((n, 12)).astype(np.float32),
         "leaf_target": rng.integers(0, ur.OUTCOME_CLASSES, size=n).astype(np.int16),
         "leaf_reply": reply, "leaf_reply_hand": hand, "leaf_has_reply": reply.sum(-1) > 0}
    if weighted:
        z["leaf_w"] = rng.choice([0.5, 1.0, 2.0], size=(n, 2)).astype(np.float32)
    return z


@pytest.fixture(scope="module")
def fixture(tmp_path_factory):
    root = tmp_path_factory.mktemp("polish_speed")
    cache = root / "cache"
    cache.mkdir()
    torch.manual_seed(0)
    m = ur.build(ARCH, READOUT)
    torch.save({"schema": ur.CKPT_SCHEMA, "model": m.state_dict(), "config": m.config}, root / "init.pt")
    rng = np.random.default_rng(5)
    parts = [_part(rng, 40 + 7 * i, True) for i in range(3)]
    parts[2]["leaf_scalars"][:, 2] = -np.abs(parts[2]["leaf_scalars"][:, 2])   # reply-only minibatches
    for i, part in enumerate(parts):
        np.savez(cache / f"train-{i:04d}.npz", **part)
    # Calibrating on training leaves makes a polish epoch win, so the selection path runs.
    np.savez(cache / "calib-0000.npz", **{k: v for k, v in parts[0].items() if k != "leaf_w"})
    (cache / "DONE.0").write_text(json.dumps({"groups": 3, "chunks": 3}))
    return root


def _polish(fixture, out, device, extra=(), *, threads=None):
    """One run at the fixed path ``out`` (saved settings carry it), moved to ``out.<n>`` afterwards."""
    if threads is None:
        threads = 1 if device == "cpu" else 2
    argv = ["polish", "--ckpt", str(fixture / "init.pt"), "--cache", str(fixture / "cache"), "--out", str(out),
            "--epochs", "3", "--lr", "3e-3", "--batch", "64", "--threads", str(threads), "--seed", "1", "--device", device,
            "--epoch-checkpoint", *extra]
    assert ur.main(argv) == 0
    lines = [re.sub(r" \(\d+s\)$", "", line.split(" ", 1)[1]) for line in (out / "status.log").read_text().splitlines()]
    result = {name: (out / name).read_bytes() for name in ("best.pt", ur.POLISH_CHECKPOINT)}
    out.rename(out.with_name(f"{out.name}.{len(list(out.parent.glob(out.name + '.*')))}"))
    return lines, result


def _same_polish(name, actual, expected):
    # Avoid asking pytest to format a sequence diff of entire binary checkpoints.
    lines, files = actual
    reference, plain = expected
    assert files.keys() == plain.keys(), name
    for path, data in files.items():
        if data != plain[path]:
            pytest.fail(f"{name}: {path} differs, sha256 {sha256(data).hexdigest()} "
                        f"expected {sha256(plain[path]).hexdigest()}")
    assert lines == reference, name


def test_checkpoint_difference_names_the_variant_and_file():
    payload = bytes(100_000)
    with pytest.raises(pytest.fail.Exception, match=r"defer: best\.pt differs") as error:
        _same_polish("defer", ([], {"best.pt": payload}), ([], {"best.pt": payload[:-1] + b"x"}))
    assert len(str(error.value)) < 256


@pytest.mark.parametrize("device", DEVICES)
def test_speed_options_write_the_plain_loops_bytes(fixture, tmp_path, device):
    out = tmp_path / "run"
    lines, plain = _polish(fixture, out, device)
    assert len([line for line in lines if line.startswith("POLISH EPOCH ")]) == 3
    assert int(re.search(r"best_epoch=(\d+)", lines[-1])[1]) > 0       # a polish epoch was selected
    for name, extra in VARIANTS.items():
        _same_polish(name, _polish(fixture, out, device, extra), (lines, plain))
    saved = torch.load(tmp_path / "run.0" / "best.pt", weights_only=False)
    assert not set(saved["run"]["polish"]) & set(ur.POLISH_SPEED_OPTIONS)


@pytest.mark.parametrize("device", DEVICES)
def test_speed_options_keep_the_value_only_and_widened_polish(fixture, tmp_path, device):
    out = tmp_path / "run"
    options = ["--end-of-trick-value-only", "--double-readout-width"]
    plain = _polish(fixture, out, device, options)
    for name, extra in VARIANTS.items():
        _same_polish(name, _polish(fixture, out, device, options + extra), plain)


def test_threaded_polish_keeps_batches_and_sums(fixture, tmp_path, monkeypatch):
    """Compare both accumulators on the same losses, before independent updates can diverge."""
    step, stats = ur._polish_step, ur._PolishStats
    batches, flushes = [], []

    class PairedStats(stats):
        def __init__(self, defer):
            super().__init__(defer)
            self.other = stats(not defer)

        def add(self, *values):
            assert torch.get_num_threads() == 2
            super().add(*values)
            self.other.add(*values)

        def flush(self):
            super().flush()
            self.other.flush()
            assert self.sums.tobytes() == self.other.sums.tobytes()
            flushes.append((self.defer, len(batches)))

    def observe(readout, body, opt, accumulator, args, batch, **kwargs):
        tensors, weights, skip, teacher = batch
        assert teacher is None
        batches.append((tuple(t.clone() for t in tensors), torch.as_tensor(weights).clone(), skip))
        step(readout, body, opt, accumulator, args, batch, **kwargs)

    monkeypatch.setattr(ur, "_PolishStats", PairedStats)
    monkeypatch.setattr(ur, "_polish_step", observe)
    out = tmp_path / "threaded"
    _polish(fixture, out, "cpu", threads=2)
    expected = batches.copy()
    boundaries = [end for _, end in flushes]
    assert expected and len(boundaries) == 9 and boundaries[-1] == len(expected)
    assert not any(flag for flag, _ in flushes)
    for name, extra in VARIANTS.items():
        batches.clear()
        flushes.clear()
        _polish(fixture, out, "cpu", extra, threads=2)
        assert flushes == [("--defer-stats" in extra, end) for end in boundaries], name
        torch.testing.assert_close(batches, expected, rtol=0, atol=0, msg=name)


def test_deferred_stats_add_the_same_floats_in_the_same_order():
    g = torch.Generator().manual_seed(3)
    now, later = ur._PolishStats(False), ur._PolishStats(True)
    for n in (5, 64, 17, 1):
        v, r = torch.rand(n, generator=g) * 7, torch.rand(n, generator=g)
        end, has = torch.rand(n, generator=g) > 0.4, torch.rand(n, generator=g) > 0.6
        now.add(v, end, r, has)
        later.add(v, end, r, has)
        if n == 17:
            later.flush()
    later.flush()
    assert now.sums.tobytes() == later.sums.tobytes()


def test_prefetch_keeps_order_reraises_and_stops_early():
    assert list(ur._Prefetch(iter(range(50)), 2)) == list(range(50))

    def failing():
        yield 1
        raise ValueError("bad shard")

    with pytest.raises(ValueError, match="bad shard"):
        list(ur._Prefetch(failing(), 1))
    endless = ur._Prefetch(iter(range(10**9)), 2)
    assert next(iter(endless)) == 0
    endless.close()
    assert not endless._thread.is_alive()


@pytest.mark.parametrize("extra", [[], ["--prefetch", "1"], ["--prefetch", "2", "--resident-shard"]],
                         ids=["plain", "prefetch", "prefetch_resident"])
def test_stop_after_a_shard_returns_before_the_next_shard_is_opened(fixture, tmp_path, monkeypatch, extra):
    """STOP set during the first shard ends the epoch at that shard's end, even when the next shard is
    unreadable (a producer that read ahead holds the error, which is never surfaced)."""
    out = tmp_path / "run"
    load, step, training = np.load, ur._polish_step, []

    def unreadable_after_the_first_step(path, *a, **k):
        if training and str(path).endswith(".npz") and "train-" in str(path):
            raise FileNotFoundError(path)
        return load(path, *a, **k)

    def stop_on_first_step(*a, **k):
        if not training:
            training.append(True)
            (out / "STOP").touch()
        return step(*a, **k)

    monkeypatch.setattr(ur.np, "load", unreadable_after_the_first_step)
    monkeypatch.setattr(ur, "_polish_step", stop_on_first_step)
    argv = ["polish", "--ckpt", str(fixture / "init.pt"), "--cache", str(fixture / "cache"), "--out", str(out),
            "--epochs", "2", "--batch", "64", "--threads", "1", *extra]
    assert ur.main(argv) == 3
    assert (out / "status.log").read_text().splitlines()[-1].endswith("STOPPED (STOP file)")


@pytest.mark.parametrize("depth", [1, 2])
def test_prefetch_materialises_at_most_depth_plus_one_items(depth):
    import threading
    import time
    built, lock = [0], threading.Lock()

    def payloads():
        for i in range(10):
            with lock:
                built[0] += 1
            yield i

    work = ur._Prefetch(payloads(), depth)
    items = iter(work)
    for taken in (1, 2):
        next(items)                     # the consumer holds this item; the producer blocks on its slots
        time.sleep(0.3)
        assert built[0] == taken + depth
    work.close()


def test_the_polish_wrapper_takes_only_typed_speed_knobs(tmp_path, monkeypatch):
    from pathlib import Path
    # the wrapper imports its sibling scripts by bare name, as it does when run
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import sz2_polish_arm
    ckpt, cache, out = tmp_path / "ckpt.pt", tmp_path / "cache", tmp_path / "out"
    plain = sz2_polish_arm.polish_argv(ckpt, cache, out, epochs=2, lr=1e-3, device="cpu", epoch_checkpoint=True)
    fast = sz2_polish_arm.polish_argv(ckpt, cache, out, epochs=2, lr=1e-3, device="cpu", epoch_checkpoint=True,
                                      prefetch=2, defer_stats=True, resident_shard=True)
    assert fast == plain + ["--prefetch", "2", "--defer-stats", "--resident-shard"]
    parsed = vars(ur.build_parser().parse_args(fast))
    assert (parsed["ckpt"], parsed["cache"], parsed["out"], parsed["seed"]) == (str(ckpt), str(cache), str(out), 1)
    for bad in (dict(prefetch="2 --cache other"), dict(prefetch=-1), dict(prefetch=True),
                dict(defer_stats="--seed 8"), dict(resident_shard=1)):
        with pytest.raises(ValueError):
            sz2_polish_arm.polish_argv(ckpt, cache, out, epochs=2, lr=1e-3, device="cpu", epoch_checkpoint=True, **bad)
    for override in ("speed", "cache_override", "ckpt", "recipe_path"):     # no free-form argv reaches the command
        with pytest.raises(TypeError):
            sz2_polish_arm.polish_checkpoint(ckpt, cache, {}, out, epochs=2, lr=1e-3, **{override: ["--cache", "x"]})


def test_selective_cache_npz_stores_projections_uncompressed_and_roundtrips(tmp_path):
    import zipfile

    rng = np.random.default_rng(17)
    arrays = _part(rng, 24, True)
    path = tmp_path / "train-0000.npz"
    ur.save_cache_npz_selective(path, arrays)
    with zipfile.ZipFile(path, "r") as zf:
        types = {info.filename: info.compress_type for info in zf.infolist()}
    assert types["S.npy"] == zipfile.ZIP_STORED
    assert types["c.npy"] == zipfile.ZIP_STORED
    assert types["leaf_planes.npy"] == zipfile.ZIP_DEFLATED
    assert types["leaf_reply.npy"] == zipfile.ZIP_DEFLATED
    with np.load(path) as loaded:
        assert set(loaded.files) == set(arrays)
        for key, expected in arrays.items():
            np.testing.assert_array_equal(loaded[key], expected)


def test_cache_encode_settings_selective_compress_and_bf16():
    s = ur.cache_encode_settings(32, selective_compress=True, bf16=True)
    assert s["compression"] == "selective-deflate1"
    assert s["bf16"] is True
    with pytest.raises(ur.UnifiedReadoutError, match="mutually exclusive"):
        ur.cache_encode_settings(32, compress=True, selective_compress=True)


def test_polish_bf16_and_fused_adamw_device_guards_and_mps_smoke(fixture, tmp_path):
    with pytest.raises(ur.UnifiedReadoutError, match="--bf16"):
        ur.main(["polish", "--ckpt", str(fixture / "init.pt"), "--cache", str(fixture / "cache"),
                 "--out", str(tmp_path / "bad_bf16"), "--epochs", "1", "--batch", "64",
                 "--device", "cpu", "--bf16"])
    with pytest.raises(ur.UnifiedReadoutError, match="--fused-adamw"):
        ur.main(["polish", "--ckpt", str(fixture / "init.pt"), "--cache", str(fixture / "cache"),
                 "--out", str(tmp_path / "bad_fused"), "--epochs", "1", "--batch", "64",
                 "--device", "cpu", "--fused-adamw"])
    if torch.backends.mps.is_available():
        out = tmp_path / "mps_bf16_fused"
        rc = ur.main(["polish", "--ckpt", str(fixture / "init.pt"), "--cache", str(fixture / "cache"),
                      "--out", str(out), "--epochs", "1", "--lr", "3e-3", "--batch", "64",
                      "--threads", "2", "--seed", "1", "--device", "mps",
                      "--prefetch", "1", "--defer-stats", "--resident-shard", "--bf16", "--fused-adamw"])
        assert rc == 0
        saved = torch.load(out / "best.pt", weights_only=False)
        assert saved["run"]["polish"]["bf16"] is True
        assert saved["run"]["polish"]["fused_adamw"] is True


def test_unified_seq_predict_keeps_double_cast_on_cpu(monkeypatch):
    from shengji.train import unified_seq as us

    class _NoDeviceDouble:
        def __init__(self, t):
            self._t = t

        def float(self):
            return self._t.float()

        def double(self):
            raise AssertionError("predict must not call .double() before moving to CPU")

    class _StubModel:
        def eval(self):
            return self

        def train(self):
            return self

        def __call__(self, batch):
            n = len(batch["X"])
            return {
                "belief": torch.zeros((n, 54, 4), dtype=torch.float32),
                "q": _NoDeviceDouble(torch.zeros((n, ur.OUTCOME_CLASSES), dtype=torch.float32)),
                "policy": torch.zeros((n, 54), dtype=torch.float32),
            }

    part = {"X": np.zeros((2, 4), dtype=np.float32)}
    monkeypatch.setattr(us.bs, "round_batches", lambda p, r, rng: [([0], np.array([0, 1]))])
    monkeypatch.setattr(us, "make_unified_batch", lambda p, rids, rows: {"X": p["X"][rows]})
    monkeypatch.setattr(us, "to_device", lambda b, dev: b)
    out = us.predict(_StubModel(), part, device="cpu")
    assert out["q"].dtype == np.float64
    np.testing.assert_allclose(out["q"].sum(axis=-1), np.ones(2), atol=1e-12)
