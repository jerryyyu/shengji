"""Produce a paired screen and open its complete, reviewed reservation once."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import re
import stat

from dev.s158screen import pairs
from supervisor import _bounded_seed, _collect, _terminal, _watch_supervisor


TERMINAL_SCHEMA = "s158screen-terminal-v1"
HANDOFF_SCHEMA = "s158screen-handoff-v1"
SEED_WALL_SECONDS = 900


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def file_bytes(path):
    if path != path.resolve() or not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"noncanonical regular file: {path}")
    return path.read_bytes()


def verified(path, expected):
    if not isinstance(expected, str) or not re.fullmatch("[0-9a-f]{64}", expected):
        raise ValueError(f"missing seal for {path}")
    raw = file_bytes(path)
    if digest(raw) != expected:
        raise ValueError(f"seal mismatch: {path}")
    return raw


def reservation(root, dispatch, workers, first_seed, deals):
    if root != root.resolve() or not re.fullmatch("[0-9a-f]{64}", dispatch):
        raise ValueError("noncanonical run root or invalid dispatch")
    if type(workers) is not int or not 1 <= workers <= 12:
        raise ValueError("expected one to twelve workers")
    return dict(schema=TERMINAL_SCHEMA, root=str(root), dispatch_sha256=dispatch,
                first_seed=first_seed, deals=deals, workers=workers, names=pairs.arm_names())


def produce(root, dispatch, workers, directories, *, first_seed=pairs.FIRST_SEED, deals=pairs.DEALS):
    identity = reservation(root, dispatch, workers, first_seed, deals)
    directories = tuple(str(Path(path).resolve()) for path in directories)
    pairs.sides(directories)
    root.mkdir()
    try:
        slots = root / "slots"
        slots.mkdir()

        def submit(pool, seed):
            return pool.submit(_bounded_seed, _write_worker, seed, slots, (directories, first_seed),
                               SEED_WALL_SECONDS)

        with (root / "progress").open("x") as progress, ProcessPoolExecutor(
                max_workers=workers, mp_context=multiprocessing.get_context("spawn"),
                initializer=_watch_supervisor) as pool:
            seals = _collect(pool, submit, range(first_seed, first_seed + deals), workers, progress)
        if len(seals) != deals:
            raise ValueError("incomplete worker seals")
        manifest = json.dumps(seals, sort_keys=True).encode()
        (root / "slot-seals.json").write_bytes(manifest)
        terminal = dict(identity, status="LANE DONE", manifest_sha256=digest(manifest))
    except BaseException as exc:
        _terminal(root, dict(identity, status="FAULT", error=type(exc).__name__))
        raise
    _terminal(root, terminal)


def _write_worker(seed, slots, parameters):
    directories, first_seed = parameters
    return pairs.write_seed(seed, slots, directories, first_seed)


def checked_terminal(root, dispatch, workers, *, first_seed=pairs.FIRST_SEED, deals=pairs.DEALS):
    expected = reservation(root, dispatch, workers, first_seed, deals)
    terminal_raw = file_bytes(root / "terminal.json")
    terminal = json.loads(terminal_raw)
    if terminal.get("status") != "LANE DONE" or any(terminal.get(k) != v for k, v in expected.items()):
        raise ValueError("terminal differs from reservation or dispatch")
    manifest = json.loads(verified(root / "slot-seals.json", terminal["manifest_sha256"]))
    names = {str(seed) for seed in range(first_seed, first_seed + deals)}
    slots = root / "slots"
    if (set(manifest) != names or not all(isinstance(seal, str) and re.fullmatch("[0-9a-f]{64}", seal)
                                           for seal in manifest.values())
            or slots != slots.resolve() or {path.name for path in slots.iterdir()} != names):
        raise ValueError("slot seal inventory differs from the reservation")
    return digest(terminal_raw), manifest


def _holds_clear(paths):
    if any(os.path.lexists(path) for path in paths):
        raise ValueError("readout HOLD")


def read_once(handoff_path, handoff_sha, *, first_seed=pairs.FIRST_SEED, deals=pairs.DEALS, rehearsal=False):
    handoff = json.loads(verified(handoff_path, handoff_sha))
    reader = Path(__file__).resolve()
    if (handoff["schema"] != HANDOFF_SCHEMA or handoff["reader"] != "codex"
            or handoff["reader_path"] != str(reader)):
        raise ValueError("handoff does not name this Codex reader")
    verified(reader, handoff["reader_sha256"])
    verified(Path(pairs.__file__).resolve(), handoff["analysis_sha256"])
    root = Path(handoff["root"])
    if root != root.resolve() or not root.is_dir():
        raise ValueError("noncanonical run root")
    paths = handoff["hold_paths"]
    if not isinstance(paths, list) or not all(isinstance(p, str) and Path(p).is_absolute() for p in paths):
        raise ValueError("malformed handoff HOLD paths")
    holds = [root / "HOLD", root / "READOUT.HOLD", *paths]
    _holds_clear(holds)
    output = root / "codex-readout"
    if os.path.lexists(output):
        if output != output.resolve():
            raise ValueError("noncanonical readout claim")
        receipt = json.loads(file_bytes(output / "receipt.json"))
        if receipt["handoff_sha256"] != handoff_sha:
            raise ValueError("saved result belongs to another handoff")
        return json.loads(verified(output / "result.json", receipt["result_sha256"]))
    terminal, manifest = checked_terminal(root, handoff["dispatch_sha256"], handoff["workers"],
                                          first_seed=first_seed, deals=deals)
    if terminal != handoff["terminal_sha256"]:
        raise ValueError("terminal does not match its handoff seal")
    _holds_clear(holds)
    output.mkdir()
    slots = {}
    for seed in range(first_seed, first_seed + deals):
        _holds_clear(holds)
        raw = verified(root / "slots" / str(seed) / "result.json", manifest[str(seed)])
        slots[seed] = json.loads(raw)
    _holds_clear(holds)
    result = pairs.summarize(slots, first_seed, deals, rehearsal=rehearsal)
    result.update(deals=deals, terminal_sha256=terminal, rehearsal=rehearsal)
    _holds_clear(holds)
    encoded = json.dumps(result, sort_keys=True, allow_nan=False).encode()
    (output / "result.json").write_bytes(encoded)
    receipt = output / "receipt.tmp"
    receipt.write_text(json.dumps(dict(handoff_sha256=handoff_sha, result_sha256=digest(encoded))))
    receipt.rename(output / "receipt.json")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    for mode in ("produce", "terminal"):
        command = commands.add_parser(mode)
        command.add_argument("--root", type=Path, required=True)
        command.add_argument("--dispatch-sha256", required=True)
        command.add_argument("--workers", type=int, required=True)
        if mode == "produce":
            command.add_argument("--package-dir", action="append", required=True)
    reader = commands.add_parser("read")
    reader.add_argument("--handoff", type=Path, required=True)
    reader.add_argument("--handoff-sha256", required=True)
    args = parser.parse_args()
    if args.mode == "read":
        result = read_once(args.handoff, args.handoff_sha256)
        print(json.dumps(result, sort_keys=True))
        return 3 if result["verdict"] == "INVALID" else 0
    elif args.mode == "produce":
        produce(args.root, args.dispatch_sha256, args.workers, args.package_dir)
    else:
        terminal, _ = checked_terminal(args.root, args.dispatch_sha256, args.workers)
        print(terminal)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
