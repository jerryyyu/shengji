"""Single-worker execution body for an admitted S174 Mini reservation."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from tempfile import mkdtemp, NamedTemporaryFile

from dev.s158b import seed_worker, supervisor
from dev.s174 import probe, stage_a
from shengji import releases
from shengji.engine.cards import RANKS


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _regular_bytes(path):
    if path.resolve() != path or not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"expected canonical regular file: {path}")
    return path.read_bytes()


def _publish(path, raw, *, replace=False):
    with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        try:
            temporary.write(raw)
            temporary.flush()
            if replace:
                os.replace(temporary.name, path)
            else:
                os.link(temporary.name, path)
        finally:
            Path(temporary.name).unlink(missing_ok=True)


def _encode(record):
    return json.dumps(record, sort_keys=True, allow_nan=False).encode()


def write_seed(seed, slots, directories):
    destination = slots / str(seed)
    if os.path.lexists(destination):
        raise FileExistsError(destination)
    record = probe.play(seed, directories, False)
    _check_slot_identity(record, seed)
    # Only complete slots carrying their publication digest enter the reservation.
    staging = Path(mkdtemp(prefix=f".slot-{seed}-", dir=slots.parent))
    seal = seed_worker._publish(staging, json.dumps(record, allow_nan=False))
    (staging / "result.sha256").write_text(f"{seal}  {seed}/result.json\n")
    staging.rename(destination)
    return seed, seal


def _check_slot_identity(record, seed):
    expected = dict(schema=stage_a.SCHEMA, status="complete", seed=seed, release=55,
                    arm_name=releases.load(55)["bot_name"],
                    rank=RANKS[(seed - stage_a.FIRST_SEED) % 12])
    if (
        not isinstance(record, dict)
        or type(record.get("seed")) is not int
        or record.get("fixture") is not False
        or any(record.get(key) != value for key, value in expected.items())
    ):
        raise ValueError(f"slot {seed} has invalid completion or identity")


def _check_holds(holds):
    for path in holds:
        if os.path.lexists(path):
            raise ValueError(f"HOLD present: {path}")


def _publish_progress(path, seals):
    raw = "".join(f"{seed} {seal}\n" for seed, seal in seals.items()).encode()
    _publish(path, raw, replace=True)


def _recover_seals(slots, progress, identity, holds):
    first = identity["first_seed"]
    stop = first + identity["deals"]
    seals = {}
    if os.path.lexists(progress):
        for line in _regular_bytes(progress).decode().splitlines():
            seed_string, seal = line.split()
            seed = first + len(seals)
            if seed >= stop or seed_string != str(seed) or not re.fullmatch("[0-9a-f]{64}", seal):
                raise ValueError("progress does not describe a sealed prefix")
            _check_holds(holds)
            path = slots / seed_string / "result.json"
            if _digest(_regular_bytes(path)) != seal:
                raise ValueError(f"sealed slot {seed} does not match progress")
            seals[seed] = seal
    extras = {path.name for path in slots.iterdir()} - {str(seed) for seed in seals}
    if not extras:
        return seals
    seed = first + len(seals)
    if seed >= stop or extras != {str(seed)}:
        raise ValueError("unexpected slot outside the sealed prefix")
    _check_holds(holds)
    slot = slots / str(seed)
    seal = _digest(_regular_bytes(slot / "result.json"))
    if _regular_bytes(slot / "result.sha256") != f"{seal}  {seed}/result.json\n".encode():
        raise ValueError(f"slot {seed} does not match its publication seal")
    _check_holds(holds)
    seals[seed] = seal
    _publish_progress(progress, seals)
    return seals


def _run_locked(root, directories, identity, holds, *, resume):
    binding = _encode(dict(identity, package_dirs=list(map(str, directories)), holds=list(map(str, holds))))
    dispatch_path = root / "producer-dispatch.json"
    terminal_path = root / "terminal.json"
    _check_holds(holds)
    if resume:
        if not os.path.lexists(dispatch_path) or _regular_bytes(dispatch_path) != binding:
            raise ValueError("resume requires the original bound dispatch")
        if os.path.lexists(terminal_path):
            terminal = json.loads(_regular_bytes(terminal_path))
            if (not isinstance(terminal, dict) or terminal.get("status") != "FAULT"
                    or any(terminal.get(key) != value for key, value in identity.items())):
                raise ValueError("resume requires a matching FAULT or absent terminal")
    else:
        _publish(dispatch_path, binding)

    slots = root / "slots"
    slots.mkdir(exist_ok=True)
    if slots.resolve() != slots or not slots.is_dir():
        raise ValueError("expected canonical slots directory")
    progress = root / "progress"
    seals = _recover_seals(slots, progress, identity, holds) if resume else {}
    first = identity["first_seed"]
    stop = first + identity["deals"]
    try:
        for seed in range(first + len(seals), stop):
            _check_holds(holds)
            actual, seal = supervisor._bounded_seed(write_seed, seed, slots, directories, 900)
            if actual != seed or not re.fullmatch("[0-9a-f]{64}", seal):
                raise ValueError("worker returned an invalid slot seal")
            seals[seed] = seal
            _publish_progress(progress, seals)
        _check_holds(holds)
        manifest = _encode(seals)
        manifest_path = root / "slot-seals.json"
        if os.path.lexists(manifest_path):
            if _regular_bytes(manifest_path) != manifest:
                raise ValueError("published manifest does not match the sealed slots")
        else:
            _publish(manifest_path, manifest)
        terminal = dict(identity, status="LANE DONE", manifest_sha256=_digest(manifest))
    except Exception as exc:
        _publish(terminal_path, _encode(dict(identity, status="FAULT", error=type(exc).__name__)), replace=True)
        raise
    _publish(terminal_path, _encode(terminal), replace=True)
    return terminal


def run(root, directories, dispatch, *, resume=False, holds=()):
    if not re.fullmatch("[0-9a-f]{64}", dispatch):
        raise ValueError("invalid dispatch digest")
    root = Path(root).absolute()
    if root.resolve() != root:
        raise ValueError("expected canonical run root")
    holds = (root / "HOLD", root / "READOUT.HOLD", *map(Path, holds))
    if any(not hold.is_absolute() or ".." in hold.parts for hold in holds):
        raise ValueError("expected absolute HOLD paths")
    _check_holds(holds)
    identity = dict(schema="s174-terminal-v1", root=str(root), dispatch_sha256=dispatch,
                    first_seed=stage_a.FIRST_SEED, deals=stage_a.DEALS, workers=1,
                    arm_name=releases.load(55)["bot_name"])
    directories = tuple(Path(path).resolve() for path in directories)
    if not resume:
        root.mkdir()
    elif not root.is_dir() or not os.path.lexists(root / "producer-dispatch.json"):
        raise ValueError("resume requires a bound run root")
    fd = os.open(root / "supervisor.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("expected regular supervisor lock")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return _run_locked(root, directories, identity, holds, resume=resume)
    finally:
        os.close(fd)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    parser.add_argument("--package-dir", required=True, action="append")
    parser.add_argument("--dispatch-sha256", required=True)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--hold", action="append", default=[])
    args = parser.parse_args()
    run(args.root, args.package_dir, args.dispatch_sha256, resume=args.resume, holds=args.hold)
