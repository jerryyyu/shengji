"""Seal the exact feature batches used by the scaled declare fitter."""
from __future__ import annotations

from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import subprocess

import numpy as np

from shengji.luna.atomic_io import publish_exclusive_bytes

MANIFEST = "features.json"


def cache_source() -> str:
    root = Path(__file__).resolve().parents[2]
    git = ["git", "-C", str(root)]
    subprocess.run([*git, "diff", "--quiet", "HEAD", "--"], check=True)
    return subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()


def _digest(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"{path.name}: expected a regular feature file")
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def load_or_prepare(directory: Path, identity: dict, *, guard, prepare, expected_sha=None):
    """Reuse a complete cache only after validating its binding and batch bytes."""
    guard()
    directory.mkdir(exist_ok=True)
    if directory.is_symlink():
        raise ValueError("expected a local feature cache")
    manifest = directory / MANIFEST
    if manifest.is_symlink():
        raise ValueError("expected a regular feature cache seal")
    if manifest.exists():
        raw = manifest.read_bytes()
        actual_sha = sha256(raw).hexdigest()
        if actual_sha != expected_sha:
            raise ValueError("feature cache seal differs or is unpinned")
        seal = json.loads(raw)
        if seal["identity"] != identity:
            raise ValueError("feature cache source or input pins differ")
        entries = seal["batches"]
        names = [entry["name"] for entry in entries]
        if (not names or any(not re.fullmatch(r"[0-9]{4,}\.npz", name) for name in names)
                or [int(Path(name).stem) for name in names] != sorted({int(Path(name).stem) for name in names})):
            raise ValueError("feature cache batch inventory differs")
        paths = [directory / name for name in names]
        for path, entry in zip(paths, entries, strict=True):
            guard()
            if _digest(path) != entry["sha256"]:
                raise ValueError(f"{path.name}: feature batch changed")
        center = np.asarray(seal["center"], dtype=np.float32)
        scale = np.asarray(seal["scale"], dtype=np.float32)
        if (center.ndim != 1 or scale.shape != center.shape or not len(center)
                or not np.isfinite(center).all() or not np.isfinite(scale).all() or np.any(scale <= 0)
                or type(seal["ballots"]) is not int or type(seal["candidates"]) is not int
                or not 0 < seal["ballots"] <= seal["candidates"]):
            raise ValueError("feature cache normalization or counts differ")
        return (paths, seal["ballots"], seal["candidates"], center, scale), actual_sha
    if expected_sha is not None:
        raise ValueError("pinned feature cache has no seal")
    if any(directory.iterdir()):
        raise ValueError("feature cache has unfinished output; use a fresh directory")
    publish_exclusive_bytes(directory / "building.json",
                            (json.dumps(identity, sort_keys=True) + "\n").encode())
    cache = prepare(directory)
    paths, ballots, candidates, center, scale = cache
    entries = []
    for path in paths:
        guard()
        entries.append(dict(name=path.name, sha256=_digest(path)))
    seal = dict(identity=identity, batches=entries, ballots=ballots, candidates=candidates,
                center=center.tolist(), scale=scale.tolist())
    guard()
    raw = (json.dumps(seal, sort_keys=True, allow_nan=False) + "\n").encode()
    publish_exclusive_bytes(manifest, raw)
    return cache, sha256(raw).hexdigest()
