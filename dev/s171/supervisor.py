"""Produce both S171 comparison arms under one pinned dispatch.

Only the caller owns the host lock and RELEASE. The supervisor owns the output
root, bounds and alternates the two arms, and can reuse complete slots from
the same interrupted dispatch without replacing them.
"""
import argparse
from concurrent.futures import ProcessPoolExecutor
import fcntl
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from dev.s171 import declare_duel as duel
from dev.s170.supervisor import _bounded_seed, _collect, _watch_supervisor, SEED_WALL_SECONDS

DISPATCH_SCHEMA = "s171-dispatch-v1"
TERMINAL_SCHEMA = "s171-terminal-v1"
WIRING_SCHEMA = "s171-wiring-v1"
MAX_WORKERS = 24


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _hex(value, size):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]+", value) and len(value) == size


def _canonical_file(path):
    if path.resolve() != path or not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"expected a canonical regular file: {path}")
    return path


def _canonical_dir(path):
    if path.resolve() != path or not path.is_dir():
        raise ValueError(f"expected a canonical directory: {path}")


def _encode(record):
    return json.dumps(record, allow_nan=False, sort_keys=True).encode() + b"\n"


def _publish(path, raw, *, replace=False):
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(raw)
            stream.close()
            if replace:
                temp.replace(path)
            else:
                path.hardlink_to(temp)
        finally:
            temp.unlink(missing_ok=True)


def _hold_check(holds):
    for path in holds:
        if os.path.lexists(path):
            raise ValueError(f"dispatch HOLD {path}")


def _read_dispatch(path, expected):
    raw = _canonical_file(path).read_bytes()
    if not _hex(expected, 64) or digest(raw) != expected:
        raise ValueError("dispatch seal mismatch")
    dispatch = json.loads(raw)
    expected_fields = dict(schema=DISPATCH_SCHEMA, kind="duel", arms=list(duel.DEV_ARMS),
                           first_seed=duel.SEED0, reserved_deals=duel.DEALS)
    if not isinstance(dispatch, dict) or any(dispatch.get(k) != v for k, v in expected_fields.items()):
        raise ValueError("dispatch does not match the S171 paired reservation")
    if not _hex(dispatch.get("source_head"), 40):
        raise ValueError("dispatch needs the full source head")
    root = dispatch.get("root")
    host = dispatch.get("host")
    hold_paths = dispatch.get("hold_paths")
    if (not isinstance(root, str) or Path(root).resolve() != Path(root)
            or not isinstance(host, str) or not host.strip()
            or not isinstance(hold_paths, list)
            or any(not isinstance(p, str) or not Path(p).is_absolute() for p in hold_paths)):
        raise ValueError("dispatch needs a canonical root, host and absolute HOLD paths")
    deals = dispatch.get("deals")
    rehearsal = dispatch.get("rehearsal")
    workers = dispatch.get("workers")
    if (type(deals) is not int or not 1 <= deals <= duel.DEALS
            or type(rehearsal) is not bool or (deals != duel.DEALS and not rehearsal)
            or type(workers) is not int or not 1 <= workers <= MAX_WORKERS):
        raise ValueError("invalid dispatch deal count, rehearsal or worker count")
    reader = dispatch.get("reader")
    if (not isinstance(reader, dict) or reader.get("owner") != "codex"
            or not isinstance(reader.get("path"), str) or not Path(reader["path"]).is_absolute()
            or not _hex(reader.get("sha256"), 64)):
        raise ValueError("dispatch needs the named reader and its seal")
    names = dispatch.get("names")
    if (not isinstance(names, dict) or set(names) != set(duel.DEV_ARMS)
            or any(not isinstance(pair, dict) or set(pair) != {"def", "ex"}
                   or any(not isinstance(name, str) or not name for name in pair.values())
                   for pair in names.values())):
        raise ValueError("dispatch must pin both policy names for each arm")
    return raw, dispatch


def _source_head():
    git = ["git", "-C", str(ROOT)]
    changed = subprocess.run([*git, "diff", "--quiet", "HEAD", "--", "dev/s170", "dev/s171",
                              "server/shengji", "server/runs/seed_windows.d", "fly.toml"], check=False)
    if changed.returncode:
        raise ValueError("dispatch checkout has modified source")
    return subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()


def _check_resume(root, dispatch_raw, identity):
    if _canonical_file(root / "dispatch.json").read_bytes() != dispatch_raw:
        raise ValueError("cannot resume another dispatch")
    terminal_path = root / "terminal.json"
    if os.path.lexists(terminal_path):
        terminal = json.loads(_canonical_file(terminal_path).read_bytes())
        if (not isinstance(terminal, dict) or terminal.get("status") != "FAULT"
                or any(terminal.get(key) != value for key, value in identity.items())):
            raise ValueError("cannot resume a sealed or incompatible terminal")


def _assignment(index):
    n, arm = divmod(index, len(duel.DEV_ARMS))
    return duel.DEV_ARMS[arm], duel.SEED0 + n


def _worker(index, slots, ctx):
    arm, seed = _assignment(index)
    _hold_check(ctx["holds"])
    path = slots / arm / f"{seed}.json"
    if ctx["expected_seal"] is not None:
        _canonical_file(path)
    actual = duel.write_deal(arm, seed, ctx["defender"], ctx["candidates"][arm], slots)
    if actual != seed:
        raise ValueError("worker wrote a different seed")
    raw = _canonical_file(path).read_bytes()
    seal = digest(raw)
    if ctx["expected_seal"] is not None and seal != ctx["expected_seal"]:
        raise ValueError(f"{arm} seed {seed}: completed slot changed since it was first sealed")
    return index, seal


def _check_slots(slots, deals, *, complete=False):
    allowed_arms = set(duel.DEV_ARMS)
    expected = {f"{seed}.json" for seed in range(duel.SEED0, duel.SEED0 + deals)}
    visible_arms = {p.name for p in slots.iterdir()}
    if not visible_arms <= allowed_arms or (complete and visible_arms != allowed_arms):
        raise ValueError("arm directories do not match the reservation")
    for arm in visible_arms:
        directory = slots / arm
        _canonical_dir(directory)
        # An interrupted publisher may leave its unpublished temporary file.
        found = set()
        for path in directory.iterdir():
            _canonical_file(path)
            if not re.fullmatch(r"\.slot-[A-Za-z0-9_-]+\.tmp", path.name):
                found.add(path.name)
        if not found <= expected or (complete and found != expected):
            raise ValueError(f"{arm}: unexpected or missing deal files")


def _progress_seals(path, size):
    seals = {}
    for line in _canonical_file(path).read_text().splitlines():
        index, seal = line.split()
        index = int(index)
        if not 0 <= index < size or not _hex(seal, 64) or seals.get(index, seal) != seal:
            raise ValueError("invalid or conflicting progress seal")
        seals[index] = seal
    return seals


def _seal_manifest(slot_digests):
    manifest = {arm: {} for arm in duel.DEV_ARMS}
    for index, sha in slot_digests.items():
        arm, seed = _assignment(index)
        manifest[arm][str(seed)] = sha
    return _encode(manifest)


def _run_locked(root, dispatch, identity, directories, holds):
    _hold_check(holds)
    defender, maps = duel.control_env(directories)
    candidates = {arm: duel.candidate_env(arm, defender, maps) for arm in duel.DEV_ARMS}
    names = {arm: duel.names(defender, candidate) for arm, candidate in candidates.items()}
    if names != dispatch["names"]:
        raise ValueError("live policy names disagree with the pinned dispatch")
    wiring = _encode(dict(schema=WIRING_SCHEMA, names=names,
                          overrides={arm: list(duel.ARMS[arm]) for arm in duel.DEV_ARMS}))
    wiring_path = root / "wiring.json"
    if os.path.lexists(wiring_path):
        if _canonical_file(wiring_path).read_bytes() != wiring:
            raise ValueError("cannot resume with different side wiring")
    else:
        _publish(wiring_path, wiring)
    slots = root / "slots"
    slots.mkdir(exist_ok=True)
    _canonical_dir(slots)
    _check_slots(slots, dispatch["deals"])
    workers = dispatch["workers"]
    size = len(duel.DEV_ARMS) * dispatch["deals"]
    ctx = dict(defender=defender, candidates=candidates, holds=holds)
    progress_path = root / "progress"
    existing_seals = _progress_seals(progress_path, size) if os.path.lexists(progress_path) else {}

    def submit(pool, index):
        _hold_check(holds)
        pinned = dict(ctx, expected_seal=existing_seals.get(index))
        return pool.submit(_bounded_seed, _worker, index, slots, pinned, SEED_WALL_SECONDS)

    with progress_path.open("a") as progress, ProcessPoolExecutor(
            max_workers=workers, mp_context=multiprocessing.get_context("spawn"),
            initializer=_watch_supervisor) as pool:
        seals = _collect(pool, submit, range(size), workers, progress)
    if len(seals) != size:
        raise ValueError("incomplete worker seals")
    _hold_check(holds)
    _check_slots(slots, dispatch["deals"], complete=True)
    manifest = _seal_manifest(seals)
    manifest_path = root / "slot-seals.json"
    if os.path.lexists(manifest_path):
        if _canonical_file(manifest_path).read_bytes() != manifest:
            raise ValueError("existing manifest disagrees with the completed slots")
    else:
        _publish(manifest_path, manifest)
    return dict(identity, status="LANE DONE", wiring_sha256=digest(wiring), manifest_sha256=digest(manifest))


def run_reserved(dispatch_path, dispatch_sha256, directories, *, resume=False):
    raw, dispatch = _read_dispatch(Path(dispatch_path).absolute(), dispatch_sha256)
    if dispatch["source_head"] != _source_head():
        raise ValueError("checkout head does not match the dispatch source")
    duel.check_seed_window(duel.SEED0)
    root = Path(dispatch["root"])
    holds = (root / "HOLD", *(Path(p) for p in dispatch["hold_paths"]))
    _hold_check(holds)
    identity = {k: dispatch[k] for k in
                ("root", "source_head", "arms", "kind", "first_seed", "deals", "reserved_deals", "rehearsal", "workers")}
    identity.update(schema=TERMINAL_SCHEMA, dispatch_sha256=dispatch_sha256)

    if not resume:
        root.mkdir()
    _canonical_dir(root)
    lock = os.open(root / "supervisor.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    terminal_path = root / "terminal.json"
    try:
        if not stat.S_ISREG(os.fstat(lock).st_mode):
            raise ValueError("supervisor lock must be a regular file")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if resume:
            _check_resume(root, raw, identity)
        else:
            _publish(root / "dispatch.json", raw)
        try:
            terminal = _run_locked(root, dispatch, identity, directories, holds)
            _hold_check(holds)
        except BaseException as exc:
            _publish(terminal_path, _encode(dict(identity, status="FAULT", error=type(exc).__name__)),
                     replace=True)
            raise
        _publish(terminal_path, _encode(terminal), replace=True)
        return terminal
    finally:
        os.close(lock)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dispatch", type=Path, required=True)
    p.add_argument("--dispatch-sha256", required=True)
    p.add_argument("--package-dir", type=Path, action="append", required=True)
    p.add_argument("--resume", action="store_true")
    args = p.parse_args(argv)
    terminal = run_reserved(args.dispatch, args.dispatch_sha256, args.package_dir, resume=args.resume)
    print(json.dumps(terminal, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
