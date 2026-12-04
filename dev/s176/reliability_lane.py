"""Run and read one exact reservation of paired legal-world recovery slots."""

from concurrent.futures import ProcessPoolExecutor
import json
import multiprocessing
import os
from pathlib import Path
import re

from s167_reader import ReadoutHold, _digest, _verified
from s167_supervisor import MAX_WORKERS, LoadGate, _collect
from supervisor import SEED_WALL_SECONDS, _bounded_seed, _terminal, _watch_supervisor

from . import reliability_readout
from .reliability_census import write_seed


SCHEMA = "s176-recovery-terminal-v1"


def _identity(root, seed0, deals, kind, dispatch_sha256):
    if (type(seed0) is not int or seed0 < 0 or type(deals) is not int or deals < 1
            or not re.fullmatch("[0-9a-f]{64}", dispatch_sha256)):
        raise ValueError("invalid recovery reservation")
    return dict(schema=SCHEMA, root=str(root), seed0=seed0, deals=deals, kind=kind,
                dispatch_sha256=dispatch_sha256)


def _holds(root, holds):
    for path in (root / "HOLD", root / "READOUT.HOLD", *holds):
        if os.path.lexists(path):
            raise ReadoutHold(f"recovery HOLD at {path}")


def run_reserved(root, *, seed0, deals, kind, dispatch_sha256, directories, workers,
                 holds=(), gate=None):
    """Publish one terminal for a fresh reservation. The lane owns admission."""
    root = Path(root)
    if root.resolve() != root or type(workers) is not int or not 1 <= workers <= MAX_WORKERS:
        raise ValueError("expected a canonical run root and a bounded worker count")
    identity = _identity(root, seed0, deals, kind, dispatch_sha256)
    _holds(root, holds)
    root.mkdir()
    slots = root / "slots"
    gate = LoadGate(root / "load.log") if gate is None else gate
    ctx = dict(seed0=seed0, deals=deals, kind=kind,
               directories=[str(Path(p).resolve()) for p in directories])
    try:
        slots.mkdir()
        gate.start()

        def submit(pool, seed):
            _holds(root, holds)
            return pool.submit(_bounded_seed, write_seed, seed, slots, ctx, SEED_WALL_SECONDS)

        with (root / "progress").open("x") as progress, ProcessPoolExecutor(
                max_workers=workers, mp_context=multiprocessing.get_context("spawn"),
                initializer=_watch_supervisor) as pool:
            seals = _collect(pool, submit, range(seed0, seed0 + deals), workers, progress, gate)
        _holds(root, holds)
        if seals.keys() != set(range(seed0, seed0 + deals)):
            raise ValueError("incomplete recovery slot seals")
        manifest = json.dumps(seals, sort_keys=True).encode()
        (root / "slot-seals.json").write_bytes(manifest)
        receipt = dict(identity, status="LANE DONE", manifest_sha256=_digest(manifest), **gate.record())
    except BaseException as exc:
        _terminal(root, dict(identity, status="FAULT", error=type(exc).__name__))
        raise
    _terminal(root, receipt)
    return receipt


def read_once(root, *, seed0, deals, kind, dispatch_sha256, terminal_sha256, holds=()):
    """Verify the exact terminal and claim the readout before opening any slot."""
    root = Path(root)
    if root.resolve() != root or not root.is_dir():
        raise ValueError("expected a canonical run root")
    _holds(root, holds)
    identity = _identity(root, seed0, deals, kind, dispatch_sha256)
    terminal = json.loads(_verified(root / "terminal.json", terminal_sha256))
    if terminal.get("status") != "LANE DONE" or any(terminal.get(k) != v for k, v in identity.items()):
        raise ValueError("terminal differs from the reserved recovery run")
    binding = dict(identity, terminal_sha256=terminal_sha256,
                   reader_sha256=_digest(Path(__file__).read_bytes()),
                   analysis_sha256=_digest(Path(reliability_readout.__file__).read_bytes()))
    output = root / "readout"
    result_path, receipt_path = output / "result.json", output / "receipt.json"
    if os.path.lexists(output):
        if output.resolve() != output or not receipt_path.is_file() or receipt_path.is_symlink():
            raise ValueError("recovery readout already claimed without a completed receipt")
        receipt = json.loads(receipt_path.read_bytes())
        if any(receipt.get(k) != v for k, v in binding.items()):
            raise ValueError("saved recovery readout differs from its binding")
        return json.loads(_verified(result_path, receipt["result_sha256"]))
    manifest = json.loads(_verified(root / "slot-seals.json", terminal["manifest_sha256"]))
    seeds = range(seed0, seed0 + deals)
    slots = root / "slots"
    expected = {str(seed) for seed in seeds}
    if (not isinstance(manifest, dict) or manifest.keys() != expected or slots.resolve() != slots
            or {path.name for path in slots.iterdir()} != expected):
        raise ValueError("manifest or slots differ from the complete reservation")
    _holds(root, holds)
    output.mkdir()
    evidence = {}
    for seed in seeds:
        _holds(root, holds)
        evidence[seed] = json.loads(_verified(slots / str(seed) / "result.json", manifest[str(seed)]))
    _holds(root, holds)
    result = reliability_readout.summarize_slots(evidence, seed0=seed0, deals=deals, kind=kind)
    encoded = json.dumps(result, sort_keys=True, allow_nan=False).encode()
    _holds(root, holds)
    result_path.write_bytes(encoded)
    pending = output / "receipt.tmp"
    pending.write_text(json.dumps(dict(binding, result_sha256=_digest(encoded)), sort_keys=True))
    pending.rename(receipt_path)
    return result
