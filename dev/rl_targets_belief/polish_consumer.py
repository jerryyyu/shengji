"""Canonical ``unified_readout`` polish consumer wrapper and diagnostic soft-sidecar validator.

Reuses ``shengji.train.unified_readout.main(["polish", ...])`` and
``shengji.train.sparse_leaf_teacher`` directly for hard 204-class labels
(``classes`` in ``0..203``), keeping the companion soft distribution
(``td_probs_<shard>``) strictly as validated diagnostic output.

Exposes only explicit named tuning parameters (no arbitrary CLI pass-through
that could override experiment identity) and verifies from the saved ``best.pt``
run metadata that the consumed treatment matches the requested treatment.
"""
from __future__ import annotations

from hashlib import file_digest
from io import BytesIO
import math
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
    """Strictly validate and load a diagnostic 204-class soft TD(lambda) sidecar.

    Enforces decoded shard identity stability, exact SHA-256 match, unique
    integer ``leaf_indices`` strictly inside ``[0, N)``, completed non-terminal
    leaves, and finite non-negative ``probs`` rows summing to ``1.0``.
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
    lr: float | None = None,
    weight_decay: float | None = None,
    batch: int | None = None,
    reply_weight: float | None = None,
    device: str | None = None,
) -> dict:
    """Invoke the canonical ``unified_readout.main(["polish", ...])`` CLI directly.

    Accepts only explicit named tuning options that cannot override experiment
    identity (``cache``, ``ckpt``, ``out``, ``teacher_dir``, ``teacher_weight``),
    fails closed if ``teacher_weight > 0.0`` without ``sidecar_dir``, and checks
    the saved ``best.pt`` metadata to prove consumed treatment == requested treatment.
    """
    if not math.isfinite(teacher_weight) or teacher_weight < 0.0:
        raise ValueError(f"teacher_weight must be finite and >= 0, got {teacher_weight!r}")
    if teacher_weight > 0.0 and sidecar_dir is None:
        raise ValueError("positive teacher_weight requires an explicit sidecar_dir")

    cmd = [
        "polish",
        "--cache", str(cache_dir),
        "--ckpt", str(ckpt_path),
        "--out", str(out_dir),
        "--epochs", str(int(epochs)),
        "--seed", str(int(seed)),
        "--threads", str(int(threads)),
    ]
    if sidecar_dir is not None:
        cmd.extend(["--teacher-dir", str(sidecar_dir), "--teacher-weight", str(float(teacher_weight))])
    if lr is not None:
        if not math.isfinite(lr) or lr <= 0.0:
            raise ValueError(f"lr must be finite and > 0, got {lr!r}")
        cmd.extend(["--lr", str(float(lr))])
    if weight_decay is not None:
        if not math.isfinite(weight_decay) or weight_decay < 0.0:
            raise ValueError(f"weight_decay must be finite and >= 0, got {weight_decay!r}")
        cmd.extend(["--weight-decay", str(float(weight_decay))])
    if batch is not None:
        if int(batch) < 1:
            raise ValueError(f"batch must be >= 1, got {batch!r}")
        cmd.extend(["--batch", str(int(batch))])
    if reply_weight is not None:
        if not math.isfinite(reply_weight) or reply_weight < 0.0:
            raise ValueError(f"reply_weight must be finite and >= 0, got {reply_weight!r}")
        cmd.extend(["--reply-weight", str(float(reply_weight))])
    if device is not None:
        cmd.extend(["--device", str(device)])

    rc = unified_readout.main(cmd)
    if rc != 0:
        raise RuntimeError(f"unified_readout polish exited with code {rc}")
    best_path = Path(out_dir) / "best.pt"
    model, saved = unified_readout.load_checkpoint(str(best_path))

    run_meta = saved.get("run") or {}
    polish_meta = run_meta.get("polish") or {}
    consumed_pins = run_meta.get("polish_teacher_sidecars")

    if Path(polish_meta.get("cache", "")).resolve() != Path(cache_dir).resolve():
        raise RuntimeError("consumed polish cache path differs from requested cache_dir")
    if Path(polish_meta.get("ckpt", "")).resolve() != Path(ckpt_path).resolve():
        raise RuntimeError("consumed polish ckpt path differs from requested ckpt_path")
    if teacher_weight > 0.0:
        if float(polish_meta.get("teacher_weight", -1.0)) != float(teacher_weight):
            raise RuntimeError(
                f"consumed teacher_weight {polish_meta.get('teacher_weight')!r} != requested {teacher_weight!r}"
            )
        assert sidecar_dir is not None
        if Path(polish_meta.get("teacher_dir", "")).resolve() != Path(sidecar_dir).resolve():
            raise RuntimeError("consumed teacher_dir differs from requested sidecar_dir")
        if not consumed_pins:
            raise RuntimeError("positive teacher_weight run recorded no consumed teacher sidecar pins")
    else:
        if "teacher_weight" in polish_meta or "teacher_dir" in polish_meta or consumed_pins is not None:
            raise RuntimeError("zero-weight control unexpectedly recorded active teacher treatment")

    return {
        "rc": rc,
        "best_path": best_path,
        "teacher_weight": float(teacher_weight),
        "consumed_polish_args": dict(polish_meta),
        "consumed_teacher_sidecars": dict(consumed_pins) if consumed_pins is not None else None,
        "calib": saved.get("calib"),
        "state_dict": {k: v.detach().cpu().clone() for k, v in model.state_dict().items()},
    }
