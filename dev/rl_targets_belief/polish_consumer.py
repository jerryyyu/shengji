"""Canonical ``unified_readout`` polish consumer wrapper and strict soft-sidecar validator.

Reuses ``shengji.train.unified_readout.main(["polish", ...])`` and
``shengji.train.sparse_leaf_teacher`` directly so zero-weight control parity is
bit-identical to the canonical CLI across every model tensor, optimizer state,
clipping rule, and held-out true-outcome evaluation.
"""
from __future__ import annotations

from hashlib import file_digest
from io import BytesIO
from pathlib import Path
import stat
from zipfile import BadZipFile

import numpy as np

from shengji.rl.value_afterstate import OUTCOME_CLASSES
from shengji.train import unified_readout
from shengji.train.sparse_leaf_teacher import cache_identity, load_targets

_SOFT_FIELDS = frozenset({"cache_sha256", "leaf_indices", "probs"})


def verify_sidecar_compatible_with_sparse_teacher(sidecar_dir: Path, shard_path: Path) -> np.ndarray:
    """Validate a sparse class sidecar through the canonical ``sparse_leaf_teacher.load_targets``."""
    shard_path = Path(shard_path)
    stamp = cache_identity(shard_path)
    with np.load(shard_path, allow_pickle=False) as z:
        return load_targets(sidecar_dir, shard_path, z, expected_cache_identity=stamp)


def load_soft_td_sidecar(
    sidecar_dir: Path,
    shard_path: Path,
    z,
    *,
    expected_cache_identity=None,
) -> tuple[np.ndarray, np.ndarray]:
    """Strictly validate and load a 204-class soft TD(lambda) distribution sidecar.

    Enforces:
    - regular shard and sidecar files + decoded shard identity stability;
    - exact SHA-256 match against the cache shard bytes;
    - integer 1D ``leaf_indices`` that are unique and strictly inside ``[0, N)``
      (refuses negative indices such as ``-1``);
    - every labelled leaf is a completed-trick non-terminal leaf;
    - finite, non-negative ``probs`` of shape ``(len(indices), 204)`` whose rows
      each sum to ``1.0`` within ``1e-4``.
    """
    shard_path = Path(shard_path).absolute()
    stamp = cache_identity(shard_path)
    if expected_cache_identity is not None and stamp != expected_cache_identity:
        raise ValueError("cache shard identity differs from the decoded cache")
    with shard_path.open("rb") as stream:
        expected_sha = file_digest(stream, "sha256").digest()

    source = Path(sidecar_dir) / f"td_probs_{shard_path.name}"
    try:
        if not stat.S_ISREG(source.lstat().st_mode):
            raise ValueError("expected a regular soft TD sidecar")
        raw = source.read_bytes()
    except FileNotFoundError as exc:
        raise ValueError(f"missing soft TD sidecar: {source}") from exc

    try:
        data = np.load(BytesIO(raw), allow_pickle=False)
        if not isinstance(data, np.lib.npyio.NpzFile):
            raise ValueError("expected a numeric soft TD NPZ")
        with data:
            if len(data.files) != len(_SOFT_FIELDS) or set(data.files) != _SOFT_FIELDS:
                raise ValueError(f"unexpected soft TD sidecar fields: {set(data.files)}")
            cache_sha = data["cache_sha256"]
            indices = data["leaf_indices"]
            probs = data["probs"]
    except (EOFError, BadZipFile) as exc:
        raise ValueError(f"invalid soft TD sidecar: {source}") from exc

    if cache_sha.shape != (32,) or cache_sha.dtype != np.uint8 or cache_sha.tobytes() != expected_sha:
        raise ValueError(f"soft TD sidecar binds different cache shard bytes: {shard_path}")

    n = len(z["leaf_row"])
    if indices.ndim != 1 or indices.dtype.kind not in "iu":
        raise ValueError("soft TD leaf_indices must be a 1D integer array")
    if (
        len(indices) > n
        or (indices < 0).any()
        or (indices >= n).any()
        or len(np.unique(indices)) != len(indices)
    ):
        raise ValueError("soft TD leaf_indices must be unique and inside [0, N)")

    if probs.ndim != 2 or probs.shape != (len(indices), OUTCOME_CLASSES):
        raise ValueError(
            f"soft TD probs must have shape {(len(indices), OUTCOME_CLASSES)}, got {probs.shape}"
        )
    if probs.dtype.kind != "f":
        raise ValueError("soft TD probs must be floating-point")
    if not np.isfinite(probs).all() or (probs < -1e-6).any():
        raise ValueError("soft TD probs must be finite and non-negative")
    if len(indices):
        row_sums = probs.sum(axis=1)
        if not np.allclose(row_sums, 1.0, atol=1e-4):
            raise ValueError("every soft TD probability row must sum to 1.0")
        scalars, planes = z["leaf_scalars"], z["leaf_planes"]
        if not (scalars[indices, 2] == 1).all():
            raise ValueError("soft TD targets require completed trick leaves")
        if not planes[indices, :4].any(axis=(1, 2)).all():
            raise ValueError("soft TD targets must omit terminal leaves")

    if cache_identity(shard_path) != stamp:
        raise ValueError("cache shard changed during soft TD validation")

    dense_probs = np.zeros((n, OUTCOME_CLASSES), dtype=np.float32)
    mask = np.zeros(n, dtype=bool)
    dense_probs[indices.astype(np.int64, copy=False)] = probs.astype(np.float32, copy=False)
    mask[indices.astype(np.int64, copy=False)] = True
    return dense_probs, mask


def polish_with_td_targets(
    cache_dir: Path,
    ckpt_path: Path,
    out_dir: Path,
    *,
    sidecar_dir: Path | None = None,
    teacher_weight: float = 0.0,
    epochs: int = 1,
    seed: int = 0,
    threads: int = 1,
    extra_args: list[str] | None = None,
) -> dict:
    """Invoke the canonical ``unified_readout.main(["polish", ...])`` CLI directly.

    - Fails closed if ``teacher_weight > 0.0`` and ``sidecar_dir is None``.
    - Passes ``--teacher-dir`` and ``--teacher-weight`` straight to the
      canonical polish CLI so ``teacher_weight == 0.0`` is guaranteed
      bit-identical across every model tensor against the unmodified CLI.
    """
    if not np.isfinite(teacher_weight) or teacher_weight < 0.0:
        raise ValueError(f"teacher_weight must be finite and >= 0, got {teacher_weight!r}")
    if teacher_weight > 0.0 and sidecar_dir is None:
        raise ValueError("positive teacher_weight requires an explicit sidecar_dir")

    cmd = [
        "polish",
        "--cache", str(cache_dir),
        "--ckpt", str(ckpt_path),
        "--out", str(out_dir),
        "--epochs", str(epochs),
        "--seed", str(seed),
        "--threads", str(threads),
    ]
    if sidecar_dir is not None:
        cmd.extend(["--teacher-dir", str(sidecar_dir), "--teacher-weight", str(teacher_weight)])
    if extra_args:
        cmd.extend(extra_args)

    rc = unified_readout.main(cmd)
    if rc != 0:
        raise RuntimeError(f"unified_readout polish exited with code {rc}")
    best_path = Path(out_dir) / "best.pt"
    model, saved = unified_readout.load_checkpoint(str(best_path))
    return {
        "rc": rc,
        "best_path": best_path,
        "teacher_weight": float(teacher_weight),
        "calib": saved.get("calib"),
        "state_dict": {k: v.detach().cpu().clone() for k, v in model.state_dict().items()},
    }
