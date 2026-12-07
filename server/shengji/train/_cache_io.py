"""Selective NPZ cache writer, polish runtime helpers, and perf CLI flags."""
from __future__ import annotations

import argparse
from collections.abc import Mapping
import importlib
import io
import os
from pathlib import Path
import tempfile
from typing import Any
import zipfile

import numpy as np

_UNCOMPRESSED_CACHE_KEYS = frozenset(("S", "c"))


def _torch() -> Any:  # noqa: ANN401 - lazy torch import for import-walk
    return importlib.import_module("torch")


def save_cache_npz_selective(path: str | Path, arrays: Mapping[str, Any]) -> None:
    """Write dense float16 projections uncompressed and deflate sparse leaf arrays at level 1."""
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as zf:
        for name, arr in arrays.items():
            buf = io.BytesIO()
            np.save(buf, np.asanyarray(arr), allow_pickle=False)
            data = buf.getvalue()
            if name in _UNCOMPRESSED_CACHE_KEYS:
                zf.writestr(f"{name}.npy", data, compress_type=zipfile.ZIP_STORED)
            else:
                zf.writestr(f"{name}.npy", data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=1)


def write_cache_npz(
    path: str | Path,
    arrays: Mapping[str, Any],
    *,
    compress: bool = False,
    selective_compress: bool = False,
) -> None:
    """Write a cache shard archive in plain, full-deflate, or selective-deflate format."""
    if selective_compress:
        save_cache_npz_selective(path, arrays)
        return
    writer: Any = np.savez_compressed if compress else np.savez
    writer(path, **arrays)


def _save_polish_checkpoint(path: Path, payload: Any) -> None:  # noqa: ANN401
    torch = _torch()
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f"{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as stream:
            torch.save(payload, stream)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


class _PolishStats:
    """The epoch's training sums, optionally deferred on device until shard end."""

    def __init__(self, defer: bool) -> None:  # noqa: FBT001 - preserves positional caller API
        self.sums = np.zeros(6)
        self.defer = bool(defer)
        self._pending: list[tuple[Any, Any, int]] = []

    def add(self, v: Any, end: Any, r: Any, has: Any) -> None:  # noqa: ANN401, PLR0917
        torch = _torch()
        if not self.defer:
            self.sums += [float(v.sum().detach()), len(v), float((v * end).sum().detach()), float(end.sum()),
                          float(r.sum().detach()), float(has.sum())]
            return
        with torch.no_grad():
            self._pending.append((torch.stack([v.sum(), (v * end).sum(), r.sum()]),
                                  torch.stack([end.sum(), has.sum()]), len(v)))

    def flush(self) -> None:
        if not self._pending:
            return
        torch = _torch()
        losses = torch.stack([p[0] for p in self._pending]).cpu().numpy()
        counts = torch.stack([p[1] for p in self._pending]).cpu().numpy()
        for (v, v_end, r), (end, has), n in zip(losses, counts, (p[2] for p in self._pending), strict=True):
            self.sums += [float(v), n, float(v_end), float(end), float(r), float(has)]
        self._pending = []


def _polish_tensors(z: Mapping[str, Any], pick: Any = None, device: Any = "cpu") -> tuple[Any, ...]:  # noqa: ANN401
    torch = _torch()
    row = z["leaf_row"] if pick is None else z["leaf_row"][pick]
    t = (torch.from_numpy(z["S"][row].astype(np.float32)), torch.from_numpy(z["c"][row].astype(np.float32)),
         torch.from_numpy((z["leaf_planes"] if pick is None else z["leaf_planes"][pick]).astype(np.float32)),
         torch.from_numpy(z["leaf_scalars"] if pick is None else z["leaf_scalars"][pick]),
         torch.from_numpy((z["leaf_target"] if pick is None else z["leaf_target"][pick]).astype(np.int64)),
         torch.from_numpy((z["leaf_reply"] if pick is None else z["leaf_reply"][pick]).astype(np.float32)),
         torch.from_numpy(z["leaf_reply_hand"] if pick is None else z["leaf_reply_hand"][pick]),
         torch.from_numpy(z["leaf_has_reply"] if pick is None else z["leaf_has_reply"][pick]))
    return t if torch.device(device).type == "cpu" else tuple(x.to(device) for x in t)


def _resident_tensors(dz: Mapping[str, Any], p: Any) -> tuple[Any, ...]:  # noqa: ANN401
    """Gather one minibatch from tensors already on the training device."""
    row = dz["leaf_row"][p].long()
    return (dz["S"][row].float(), dz["c"][row].float(), dz["leaf_planes"][p].float(), dz["leaf_scalars"][p],
            dz["leaf_target"][p].long(), dz["leaf_reply"][p].float(), dz["leaf_reply_hand"][p], dz["leaf_has_reply"][p])


def check_polish_perf_options(args: Any, device: Any, error_cls: type[Exception]) -> tuple[bool, bool]:  # noqa: ANN401
    """Validate opt-in polish --bf16 and --fused-adamw against the resolved device."""
    polish_bf16 = bool(getattr(args, "bf16", False))
    if polish_bf16 and device.type == "cpu":
        raise error_cls("--bf16 polish requires a non-CPU device")
    polish_fused = bool(getattr(args, "fused_adamw", False))
    if polish_fused and device.type != "mps":
        raise error_cls("--fused-adamw polish requires --device mps")
    return polish_bf16, polish_fused


def add_cache_perf_arguments(parser: argparse.ArgumentParser) -> None:
    """Register opt-in cache throughput flags."""
    parser.add_argument("--selective-compress", action="store_true",
                        help="store dense float16 projections uncompressed and deflate sparse leaf arrays at level 1")
    parser.add_argument("--bf16", action="store_true",
                        help="autocast cache trunk forward in bfloat16 on non-CPU devices")


def add_polish_perf_arguments(parser: argparse.ArgumentParser) -> None:
    """Register opt-in polish throughput flags with SUPPRESS to keep default identity identical."""
    parser.add_argument("--bf16", action="store_true", default=argparse.SUPPRESS,
                        help="autocast readout body forward in bfloat16 on non-CPU devices (losses stay float32)")
    parser.add_argument("--fused-adamw", action="store_true", default=argparse.SUPPRESS,
                        help="use fused AdamW for MPS polish")
