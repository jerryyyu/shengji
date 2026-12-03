"""Write one terminal tape line per scheduled capacity-search replay.

An independently pinned prefix from a stopped execution can seed a new tape
under the same reviewed execution identity. Authorization and producer/input
compatibility are properties of the external run packet.
"""

import argparse
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys


ROOT_FIELDS = ("room", "round", "ply", "max_attempts")
_ROOM = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_CHECKOUT = Path(__file__).resolve().parents[2]
if not __package__:
    sys.path[:0] = [str(_CHECKOUT), str(_CHECKOUT / "server")]
_ROW_TYPES = {"recorded": dict, "control": dict, "capacity": dict, "draws": list,
              "control_matches_recorded": bool, "comparable": bool, "changed": (bool, type(None))}


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON field: {key}")
        result[key] = value
    return result


def _finite_float(token):
    value = float(token)
    if not math.isfinite(value):
        raise ValueError("non-finite JSON number")
    return value


def strict_json(raw):
    return json.loads(raw, object_pairs_hook=_unique_keys, parse_float=_finite_float,
                      parse_constant=_finite_float)


def load_schedule(path: Path, digest: str) -> list[dict]:
    if not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
        raise ValueError("expected a lowercase schedule SHA256")
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError("schedule SHA256 differs")
    schedule = strict_json(raw)
    if not isinstance(schedule, list) or not schedule:
        raise ValueError("expected a nonempty root schedule")
    seen = set()
    for entry in schedule:
        if not isinstance(entry, dict) or set(entry) != set(ROOT_FIELDS):
            raise ValueError("unexpected scheduled-root fields")
        room, number, ply, cap = (entry[field] for field in ROOT_FIELDS)
        if (not isinstance(room, str) or not _ROOM.fullmatch(room)
                or type(number) is not int or number < 1
                or type(ply) is not int or ply < 0
                or type(cap) is not int or cap < 1):
            raise ValueError("invalid scheduled room, round, ply or attempt cap")
        key = room, number, ply
        if key in seen:
            raise ValueError(f"duplicate scheduled root: {key}")
        seen.add(key)
    return schedule


def _command(root, log_dir, packages):
    # Isolate child imports from the operator's PYTHONPATH and current directory.
    entry = ("import runpy, sys; checkout = sys.argv.pop(1); "
             "sys.path[:0] = [checkout, checkout + '/server']; "
             "runpy.run_module('dev.s176.capacity_search', run_name='__main__')")
    return [
        sys.executable, "-BI", "-c", entry, str(_CHECKOUT),
        "--log", str(log_dir / f"{root['room']}.jsonl"),
        "--round", str(root["round"]), "--ply", str(root["ply"]),
        "--max-attempts", str(root["max_attempts"]), "--packages", *map(str, packages),
    ]


def _run_root(root, log_dir, packages, timeout_seconds):
    try:
        completed = subprocess.run(_command(root, log_dir, packages), stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, timeout=timeout_seconds, check=False)
    except subprocess.TimeoutExpired:
        return dict(status="timeout", returncode=None)
    except OSError:
        return dict(status="spawn_error", returncode=None)
    if completed.returncode != 0:
        return dict(status="exit", returncode=completed.returncode)

    try:
        lines = completed.stdout.decode("utf-8").splitlines()
        if len(lines) == 1:
            row = strict_json(lines[0])
            if (isinstance(row, dict)
                    and all(type(row.get(field)) is type(value) and row[field] == value
                            for field, value in root.items())
                    and all(field in row and isinstance(row[field], expected)
                            for field, expected in _ROW_TYPES.items())):
                return dict(status="row", row=row)
    except (ValueError, RecursionError):
        pass
    return dict(status="invalid_output", returncode=0)


def _verified_prefix(path, digest, schedule, schedule_sha256, execution_sha256):
    from dev.s176.paired_evidence import summarize_schedule

    if not _DIGEST.fullmatch(digest):
        raise ValueError("expected a lowercase prefix SHA256")
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError("prefix SHA256 differs")
    lines = raw.splitlines(keepends=True)
    if not 0 < len(lines) < len(schedule) or not all(line.endswith(b"\n") for line in lines):
        raise ValueError("expected a nonempty, complete-line prefix shorter than the schedule")
    terminals = [strict_json(line) for line in lines]
    for terminal, root in zip(terminals, schedule):
        if (not isinstance(terminal, dict) or terminal.get("execution_sha256") != execution_sha256
                or any(type(terminal.get(field)) is not type(value) or terminal[field] != value
                       for field, value in root.items())):
            raise ValueError("prefix differs from the execution pin or ordered schedule")
    summarize_schedule(schedule[:len(lines)], schedule_sha256, terminals)
    return raw, len(lines)


def run_schedule(schedule_path, schedule_sha256, log_dir, packages, output, timeout_seconds, *,
                 execution_sha256=None, prefix=None, prefix_sha256=None):
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError("per-root timeout must be finite and positive")
    if not log_dir.is_dir() or not packages or any(not package.is_dir() for package in packages):
        raise ValueError("log and package inputs must be directories")
    if execution_sha256 is not None and not _DIGEST.fullmatch(execution_sha256):
        raise ValueError("expected a lowercase execution SHA256")
    if (prefix is None) != (prefix_sha256 is None) or (prefix is not None and execution_sha256 is None):
        raise ValueError("prefix continuation requires its SHA256 and the original execution SHA256")
    schedule = load_schedule(schedule_path, schedule_sha256)
    preserved, completed = (b"", 0) if prefix is None else _verified_prefix(
        prefix, prefix_sha256, schedule, schedule_sha256, execution_sha256)
    log_dir, packages = log_dir.absolute(), [package.absolute() for package in packages]
    with output.open("xb") as tape:
        if preserved:
            tape.write(preserved)
            tape.flush()
            os.fsync(tape.fileno())
        for root in schedule[completed:]:
            terminal = _run_root(root, log_dir, packages, timeout_seconds)
            envelope = dict(schedule_sha256=schedule_sha256, **root, **terminal)
            if execution_sha256 is not None:
                envelope["execution_sha256"] = execution_sha256
            tape.write((json.dumps(envelope, separators=(",", ":"), allow_nan=False) + "\n").encode())
            tape.flush()
            os.fsync(tape.fileno())


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--schedule", required=True, type=Path)
    parser.add_argument("--schedule-sha256", required=True)
    parser.add_argument("--log-dir", required=True, type=Path)
    parser.add_argument("--packages", required=True, type=Path, nargs="+")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--timeout-seconds", required=True, type=float)
    parser.add_argument("--execution-sha256", help="pin of the reviewed execution inputs and settings")
    parser.add_argument("--prefix", type=Path, help="completed lines from a stopped execution with the same pin")
    parser.add_argument("--prefix-sha256")
    args = parser.parse_args()
    try:
        run_schedule(args.schedule, args.schedule_sha256, args.log_dir, args.packages, args.output,
                     args.timeout_seconds, execution_sha256=args.execution_sha256,
                     prefix=args.prefix, prefix_sha256=args.prefix_sha256)
    except (OSError, ValueError, RecursionError) as exc:
        parser.exit(2, f"scheduled replay refused: {exc}\n")


if __name__ == "__main__":
    main()
