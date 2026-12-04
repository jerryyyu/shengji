"""Write an ordered, create-only S181 fidelity tape or contiguous tape shard."""

import argparse
from hashlib import file_digest
from itertools import groupby
import json
from operator import itemgetter
import os
from pathlib import Path

from dev.s176.paired_fidelity import compare, require_faithful_mode
from dev.s176.paired_fidelity_readout import read_schedule, schedule_roots
from server.scripts import belief_debug as debug
from shengji import releases
from shengji.train.data import deal_key


def _identity(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _snapshot(path, digest, verified):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"expected a regular room snapshot: {path}")
    if path not in verified:
        with path.open("rb") as stream:
            stamp = _identity(os.fstat(stream.fileno()))
            if file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError(f"room snapshot SHA-256 differs: {path}")
        verified[path] = stamp
    stamp = verified[path]
    if _identity(path.stat()) != stamp:
        raise ValueError(f"room snapshot changed: {path}")
    return stamp


def _positions(path, root_ids, stamp):
    requested = set(root_ids)
    found = {}
    for number, ply, rnd, seat, fields in debug.room_log_decisions(path):
        key = number, ply
        if key in requested:
            found[key] = rnd, seat, fields
            if requested == found.keys():
                break
    if _identity(path.stat()) != stamp:
        raise ValueError(f"room snapshot changed while replaying: {path}")
    if missing := requested - found.keys():
        raise ValueError(f"scheduled roots absent from {path}: {sorted(missing)}")
    return found


def run(schedule, digest, log_dir, output, start=0, count=None, *, faithful_native=False):
    require_faithful_mode(faithful_native)
    roots = schedule_roots(read_schedule(schedule, digest))
    end = len(roots) if count is None else start + count
    if not 0 <= start < end <= len(roots):
        raise ValueError("expected a nonempty shard within the schedule")
    policy = releases.load(55)["bot_name"]
    verified = {}
    with output.open("x") as tape:
        for room, group in groupby(roots[start:end], key=itemgetter(0)):
            group = list(group)
            path = log_dir / f"{room}.jsonl"
            stamp = _snapshot(path, group[0][3], verified)
            positions = _positions(path, [(number, ply) for _, number, ply, *_ in group], stamp)
            for _, number, ply, log_sha, deck, cap in group:
                rnd, seat, recorded = positions.pop((number, ply))
                if deal_key(rnd.deck) != deck:
                    raise ValueError(f"scheduled deck differs at {room} round {number} ply {ply}")
                if recorded.get("policy") != policy:
                    raise ValueError(f"scheduled root is not the served R55 policy: {room} round {number} ply {ply}")
                row = compare(rnd, seat, recorded, cap, faithful_native=faithful_native)
                tape.write(json.dumps(dict(row, room=room, round=number, ply=ply, log_sha256=log_sha),
                                      allow_nan=False, sort_keys=True) + "\n")
                tape.flush()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--schedule", required=True, type=Path)
    parser.add_argument("--schedule-sha256", required=True)
    parser.add_argument("--log-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--start", type=int, default=0, help="zero-based first root")
    parser.add_argument("--count", type=int, help="root count, defaulting to the rest of the schedule")
    parser.add_argument("--faithful-native", action="store_true", help="require the native faithful proposal kernel")
    args = parser.parse_args(argv)
    run(args.schedule, args.schedule_sha256, args.log_dir, args.output, args.start, args.count,
        faithful_native=args.faithful_native)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
