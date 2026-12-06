"""Selective NPZ cache writer for unified readout polish caches."""
from __future__ import annotations

from collections.abc import Mapping
import io
from pathlib import Path
from typing import Any
import zipfile

import numpy as np

_UNCOMPRESSED_CACHE_KEYS = frozenset(("S", "c"))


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
