"""Sparse training-only end-of-trick targets bound to an existing cache shard."""

from functools import lru_cache
from hashlib import file_digest, sha256
from io import BytesIO
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile

import numpy as np

from ..rl.value_afterstate import OUTCOME_CLASSES


_FIELDS = {"cache_sha256", "leaf_indices", "classes"}
_HAND_PLANES = 4


def _identity(info):
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("expected a regular cache shard")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def cache_identity(path):
    """Capture the identity of a regular shard before decoding its leaf arrays."""
    return _identity(Path(path).lstat())


def _expected_identity(path, expected):
    identity = cache_identity(path)
    if expected is not None and identity != expected:
        raise ValueError("cache shard identity differs from the decoded cache")
    return identity


@lru_cache(maxsize=4096)
def _cache_digest(path, identity):
    # Check identity on every use but hash stable shard bytes only on first use.
    with path.open("rb") as stream:
        if _identity(os.fstat(stream.fileno())) != identity:
            raise ValueError("cache shard changed before hashing")
        digest = file_digest(stream, "sha256").digest()
        if _identity(os.fstat(stream.fileno())) != identity or cache_identity(path) != identity:
            raise ValueError("cache shard changed during hashing")
    return digest


def _sparse_arrays(z, indices, classes):
    n = len(z["leaf_row"])
    if (indices.ndim != 1 or classes.shape != indices.shape
            or indices.dtype.kind not in "iu" or classes.dtype.kind not in "iu"):
        raise ValueError("expected parallel one-dimensional integer teacher arrays")
    if (len(indices) > n or (indices < 0).any() or (indices >= n).any()
            or len(np.unique(indices)) != len(indices)):
        raise ValueError("teacher indices must be unique and inside the cache shard")
    if (classes < 0).any() or (classes >= OUTCOME_CLASSES).any():
        raise ValueError("teacher class is outside the actor-perspective outcome support")

    indices = indices.astype(np.int64, copy=False)
    if indices.size:
        scalars, planes = z["leaf_scalars"], z["leaf_planes"]
        if (scalars.ndim != 2 or scalars.shape[0] != n or scalars.shape[1] < 3
                or planes.ndim != 3 or planes.shape[0] != n or planes.shape[1] < _HAND_PLANES):
            raise ValueError("cache leaf arrays differ from the cache row layout")
        if not (scalars[indices, 2] == 1).all():
            raise ValueError("teacher targets require a completed trick")
        if not planes[indices, :_HAND_PLANES].any(axis=(1, 2)).all():
            raise ValueError("teacher targets must omit terminal leaves")
    return indices, classes


def write_targets(sidecar_dir, shard_path, leaf_indices, classes, *, expected_cache_identity=None):
    """Publish sparse actor-perspective classes, leaving any existing sidecar intact.

    The directory must already exist. Empty integer arrays explicitly mark an
    unlabelled shard. Indices refer to the stored leaf order, not decision rows.
    Pass expected_cache_identity captured before decoding the inputs used to
    compute the labels.
    """
    shard_path = Path(shard_path).absolute()
    destination = Path(sidecar_dir) / shard_path.name
    identity = _expected_identity(shard_path, expected_cache_identity)
    cache_sha = _cache_digest(shard_path, identity)
    indices, classes = np.asarray(leaf_indices), np.asarray(classes)
    if indices.shape == classes.shape == (0,):
        indices = classes = np.empty(0, dtype=np.int64)
    with np.load(shard_path, allow_pickle=False) as z:
        indices, classes = _sparse_arrays(z, indices, classes)
    with NamedTemporaryFile(dir=destination.parent, prefix=f".{destination.name}.") as stream:
        np.savez(stream, cache_sha256=np.frombuffer(cache_sha, dtype=np.uint8),
                 leaf_indices=indices, classes=classes.astype(np.uint8, copy=False))
        stream.flush()
        os.fsync(stream.fileno())
        if cache_identity(shard_path) != identity:
            raise ValueError("cache shard changed before sidecar publication")
        os.link(stream.name, destination)
    return destination


def load_targets(sidecar_dir, shard_path, z, *, expected_sha256=None, expected_cache_identity=None):
    """Load dense signed labels for the cache arrays in z, with -1 for missing labels.

    A sidecar is required for every selected training shard. Optional
    expected_sha256 pins the sidecar bytes read by this call. Pass
    expected_cache_identity captured before decoding z.
    """
    shard_path = Path(shard_path).absolute()
    identity = _expected_identity(shard_path, expected_cache_identity)
    source = Path(sidecar_dir) / shard_path.name
    try:
        if not stat.S_ISREG(source.lstat().st_mode):
            raise ValueError("expected a regular teacher sidecar")
        raw = source.read_bytes()
    except FileNotFoundError as exc:
        raise ValueError(f"missing teacher sidecar: {source}") from exc
    if expected_sha256 is not None and sha256(raw).hexdigest() != expected_sha256:
        raise ValueError(f"teacher sidecar SHA-256 differs: {source}")
    try:
        data = np.load(BytesIO(raw), allow_pickle=False)
        if not isinstance(data, np.lib.npyio.NpzFile):
            raise ValueError("expected a numeric teacher NPZ")
        with data:
            if len(data.files) != len(_FIELDS) or set(data.files) != _FIELDS:
                raise ValueError("unexpected teacher sidecar fields")
            cache_sha, indices, classes = (data[field] for field in ("cache_sha256", "leaf_indices", "classes"))
    except (EOFError, BadZipFile) as exc:
        raise ValueError(f"invalid teacher sidecar: {source}") from exc

    if (cache_sha.shape != (32,) or cache_sha.dtype != np.uint8
            or cache_sha.tobytes() != _cache_digest(shard_path, identity)):
        raise ValueError(f"teacher sidecar binds different cache shard bytes: {shard_path}")
    indices, classes = _sparse_arrays(z, indices, classes)
    dense = np.full(len(z["leaf_row"]), -1, dtype=np.int64)
    dense[indices] = classes
    if cache_identity(shard_path) != identity:
        raise ValueError("cache shard changed during teacher validation")
    return dense
