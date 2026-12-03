from hashlib import sha256

import numpy as np
import pytest

from shengji.train import sparse_leaf_teacher
from shengji.train.sparse_leaf_teacher import cache_identity, load_targets, write_targets


@pytest.fixture
def shard(tmp_path):
    sidecars = tmp_path / "sidecars"
    sidecars.mkdir()
    path = tmp_path / "train-0004.npz"
    scalars = np.zeros((4, 12), dtype=np.float32)
    scalars[[1, 2, 3], 2] = 1
    planes = np.zeros((4, 9, 54), dtype=np.uint8)
    planes[[0, 1, 3], :4, 3] = 1
    planes[:, 4, :4] = 2
    arrays = dict(leaf_row=np.array([0, 0, 1, 2]), leaf_scalars=scalars, leaf_planes=planes)
    np.savez_compressed(path, **arrays)
    return sidecars, path, arrays


def test_sparse_sidecar_uses_leaf_ordinals_and_exact_named_file(shard):
    sidecars, cache, arrays = shard
    target = write_targets(sidecars, cache, [3, 1], [203, 0])
    assert target == sidecars / cache.name
    exact = target.read_bytes()
    pin = sha256(exact).hexdigest()
    dense = load_targets(sidecars, cache, arrays, expected_sha256=pin)
    assert dense.dtype == np.int64
    np.testing.assert_array_equal(dense, [-1, 0, -1, 203])
    with pytest.raises(ValueError, match="sidecar SHA-256 differs"):
        load_targets(sidecars, cache, arrays, expected_sha256="0" * 64)
    with pytest.raises(FileExistsError):
        write_targets(sidecars, cache, [], [])
    assert target.read_bytes() == exact


def test_only_explicit_empty_sidecar_marks_an_unlabelled_shard(shard):
    sidecars, cache, arrays = shard
    with pytest.raises(ValueError, match="missing teacher sidecar"):
        load_targets(sidecars, cache, arrays)
    write_targets(sidecars, cache, [], [])
    np.testing.assert_array_equal(load_targets(sidecars, cache, arrays), [-1] * 4)


def test_sidecar_refuses_changed_cache_bytes_even_if_leaf_arrays_match(shard):
    sidecars, cache, arrays = shard
    write_targets(sidecars, cache, [1], [99])
    load_targets(sidecars, cache, arrays)
    with cache.open("ab") as stream:
        stream.write(b"changed cache trailer")
    with pytest.raises(ValueError, match="different cache shard bytes"):
        load_targets(sidecars, cache, arrays)


@pytest.mark.parametrize(("indices", "classes", "message"), [
    ([-1], [0], "inside the cache shard"),
    ([4], [0], "inside the cache shard"),
    ([1, 1], [0, 2], "unique"),
    ([1], [204], "outcome support"),
    ([1], [-1], "outcome support"),
    ([1], [1.0], "integer"),
    ([0], [1], "completed trick"),
    ([2], [1], "terminal leaves"),
])
def test_reader_and_writer_check_label_semantics(shard, indices, classes, message):
    sidecars, cache, arrays = shard
    with pytest.raises(ValueError, match=message):
        write_targets(sidecars, cache, indices, classes)
    path = sidecars / cache.name
    assert not path.exists()
    pin = np.frombuffer(sha256(cache.read_bytes()).digest(), dtype=np.uint8)
    np.savez(path, cache_sha256=pin, leaf_indices=indices, classes=classes)
    with pytest.raises(ValueError, match=message):
        load_targets(sidecars, cache, arrays)


def test_loader_refuses_pickle_sidecar(shard):
    sidecars, cache, arrays = shard
    pin = np.frombuffer(sha256(cache.read_bytes()).digest(), dtype=np.uint8)
    np.savez(sidecars / cache.name, cache_sha256=pin, leaf_indices=[1], classes=np.array([{}], dtype=object))
    with pytest.raises(ValueError, match="Object arrays cannot be loaded"):
        load_targets(sidecars, cache, arrays)


@pytest.mark.parametrize("operation", ["write", "load"])
def test_refuses_cache_replaced_after_decode(shard, operation, monkeypatch):
    sidecars, cache, arrays = shard
    decoded_identity = cache_identity(cache)
    replacement = cache.with_name("fresh.npz")
    np.savez_compressed(replacement, **arrays)
    replacement.replace(cache)
    assert cache_identity(cache) != decoded_identity

    if operation == "load":
        # A sidecar can legitimately name the replacement; it must still fail
        # when consumed with leaf arrays decoded from the original shard.
        write_targets(sidecars, cache, [1], [10])
    monkeypatch.setattr(sparse_leaf_teacher, "_cache_digest",
                        lambda *_: pytest.fail("replacement must be detected before hashing"))

    with pytest.raises(ValueError, match="cache shard identity differs"):
        if operation == "write":
            write_targets(sidecars, cache, [1], [10], expected_cache_identity=decoded_identity)
        else:
            load_targets(sidecars, cache, arrays, expected_cache_identity=decoded_identity)
    if operation == "write":
        assert not (sidecars / cache.name).exists()
