"""Bundle repeated NPY members once and restore the original belief package for boot."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import shutil
import struct
import sys
import tomllib
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import BinaryIO
from zipfile import ZIP_STORED, ZipFile, ZipInfo

MODEL_PREFIX = "/data/models/"
BELIEF_KEY = "SHENGJI_PV_BELIEF_CKPT"
SHARED_KEY = "SHENGJI_PV_UNIFIED_CKPT"
MAX_PACKAGE_BYTES = 64 * 1024 * 1024


def sidecar(path: Path) -> Path:
    """Keep the full package name in the reference so older and newer releases can coexist."""
    return path.with_suffix(".npz.refs")


def _payload_offset(data: bytes, member: ZipInfo) -> int:
    # The local file header has its own name and extra-field lengths.
    name_size, extra_size = struct.unpack_from("<HH", data, member.header_offset + 26)
    return member.header_offset + 30 + name_size + extra_size


def _member_refs(data: bytes, shared: ZipFile) -> list[tuple[int, str, int]]:
    refs = []
    with ZipFile(io.BytesIO(data)) as belief:
        shared_names = set(shared.namelist())
        for member in belief.infolist():
            name = member.filename
            if member.compress_type != ZIP_STORED or not name.startswith("w:") or name not in shared_names:
                continue
            start = _payload_offset(data, member)
            if data[start:start + member.file_size] == shared.read(name):
                refs.append((start, name, member.file_size))
    return sorted(refs)


def _compact(data: bytes, shared_path: Path) -> bytes:
    with ZipFile(shared_path) as shared:
        refs = _member_refs(data, shared)
    if not refs:
        return b""
    body = bytearray()
    layout = []
    previous = 0
    for start, name, size in refs:
        if start < previous:
            raise ValueError("overlapping belief archive members")
        body.extend(data[previous:start])
        layout.append((len(body), name))
        previous = start + size
    body.extend(data[previous:])
    compact = io.BytesIO()
    with ZipFile(compact, "w") as archive:
        archive.writestr(ZipInfo("layout.json"), json.dumps(layout, separators=(",", ":")))
        archive.writestr(ZipInfo("body"), body)
    return compact.getvalue()


def _chunks(reference: Path, shared_path: Path) -> Iterator[bytes]:
    with ZipFile(reference) as compact, ZipFile(shared_path) as shared:
        body = compact.read("body")
        layout = json.loads(compact.read("layout.json"))
        previous = 0
        for offset, name in layout:
            if not previous <= offset <= len(body) or not name.startswith("w:"):
                raise ValueError("invalid belief archive reference")
            yield body[previous:offset]
            member = shared.getinfo(name)
            if member.file_size > MAX_PACKAGE_BYTES:
                raise ValueError("belief member too large")
            yield shared.read(member)
            previous = offset
        yield body[previous:]


def restore(reference: Path, shared_path: Path, expected_sha: str, *, output: BinaryIO | None = None) -> None:
    """Verify the exact original archive while restoring it, including its belief metadata."""
    size = 0
    digest = hashlib.sha256()
    for chunk in _chunks(reference, shared_path):
        size += len(chunk)
        if size > MAX_PACKAGE_BYTES:
            raise ValueError("restored belief package too large")
        digest.update(chunk)
        if output is not None:
            output.write(chunk)
    if digest.hexdigest() != expected_sha:
        raise ValueError("restored belief package differs from the release pin")


def _check(src: Path, pin: str) -> None:
    with src.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    if digest != pin:
        raise ValueError(f"sha256 mismatch for {src.name}: {digest} != {pin}")


def _bundle_belief(src: Path, dest: Path, shared: Path, *, pin: str) -> None:
    ref = sidecar(src)
    if ref.is_file() and not src.is_file():
        restore(ref, shared, pin)
        shutil.copyfile(ref, sidecar(dest))
        return
    _check(src, pin)
    data = src.read_bytes()
    compact = _compact(data, shared)
    if 0 < len(compact) < len(data):
        sidecar(dest).write_bytes(compact)
        restore(sidecar(dest), shared, pin)
    else:
        shutil.copyfile(src, dest)


def served_settings(config: Path, releases: Path) -> dict[str, str]:
    """``fly.toml``'s ``[env]`` with its ``SHENGJI_RELEASE`` line written out as that release's
    settings, as ``served_config.fly_env`` gives them, without importing shengji."""
    with config.open("rb") as handle:
        env = {str(k): str(v) for k, v in tomllib.load(handle)["env"].items()}
    return _release_env().expand(env, releases)


def _release_env() -> ModuleType:
    """``shengji/release_env.py`` by path, in the payload or the checkout: importing the package
    picks the engine from an environment that is not set up yet."""
    here = Path(__file__).resolve().parent
    package = here / "shengji"
    path = (package if package.is_dir() else here.parents[2] / "server" / "shengji") / "release_env.py"
    spec = importlib.util.spec_from_file_location("release_env", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def stage_models(env: dict[str, str], manifest: Path, source: Path, *, dest: Path, casual: str) -> None:
    """Verify the full input package pins and stage the offline model set."""
    names = {v.removeprefix(MODEL_PREFIX) for v in env.values() if v.startswith(MODEL_PREFIX)}
    if not names:
        raise ValueError("the served release names no /data/models/ weight file")
    pins = {name: digest for digest, name in (line.split() for line in manifest.read_text().splitlines())}
    belief = env.get(BELIEF_KEY, "").removeprefix(MODEL_PREFIX)
    shared = env.get(SHARED_KEY, "").removeprefix(MODEL_PREFIX)
    if belief in names and shared in names and belief != shared:
        names.remove(belief)
        _bundle_belief(source / belief, dest / belief, source / shared, pin=pins[belief])
    for name in sorted(names | {casual}):
        _check(source / name, pins[name])
        shutil.copyfile(source / name, dest / name)


if __name__ == "__main__":
    fly, release_dir, manifest_path, weights, models, casual_name = sys.argv[1:]
    stage_models(served_settings(Path(fly), Path(release_dir)), Path(manifest_path), Path(weights), dest=Path(models), casual=casual_name)
