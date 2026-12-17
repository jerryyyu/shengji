"""Price a pinned census of logged exact ties without dropping unpriced roots.

The pinned room index fixes all source logs and the round-start cutoff. The
pricing mode regenerates the census from those logs before it prices any root.
Each target carries its room, round, ply, exact tie width and world count.
"""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from math import isfinite
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import monotonic

from dev.s176.scheduled_replay import strict_json
from dev.s178 import exact_tie_price as price
from shengji.rl.replay_log import group_rounds


SCHEMA = "s178-exact-tie-batch-v1"
CAPACITY_SCHEMA = "s178-exact-tie-capacity-v1"
MAX_CAPACITY_ROOTS = 16
TAPE_SCHEMA = "s178-exact-tie-tape-v1"
INDEX_SCHEMA = "s178-exact-tie-room-index-v1"
_DIGEST = re.compile(r"[a-f0-9]{64}")


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _digest(value):
    return isinstance(value, str) and _DIGEST.fullmatch(value) is not None


def _integer(value, lower, upper):
    return type(value) is int and lower <= value <= upper


def _read_pinned(path, expected_sha, schema):
    raw = path.read_bytes()
    _require(_digest(expected_sha) and hashlib.sha256(raw).hexdigest() == expected_sha,
             "manifest SHA-256 differs")
    data = json.loads(raw)
    _require(isinstance(data, dict) and data.get("schema") == schema, "invalid batch schema")
    return data


def _index_rooms(rooms):
    _require(isinstance(rooms, list) and rooms, "expected a nonempty room index")
    by_room = {}
    names = set()
    digests = set()
    for row in rooms:
        _require(isinstance(row, dict), "invalid indexed room")
        room, name, sha = (row.get(k) for k in ("room", "log", "sha256"))
        _require(isinstance(room, str) and bool(room) and isinstance(name, str)
                 and Path(name).name == name and name.endswith(".jsonl") and _digest(sha),
                 "invalid room, log basename or SHA-256")
        _require(room not in by_room and name not in names and sha not in digests,
                 "duplicate room or log identity")
        by_room[room] = (name, sha)
        names.add(name)
        digests.add(sha)
    return by_room


def load_manifest(path, expected_sha):
    manifest = _read_pinned(path, expected_sha, SCHEMA)
    by_room = _index_rooms(manifest.get("rooms"))
    targets = manifest.get("targets")
    _require(isinstance(targets, list) and targets, "expected a nonempty target schedule")
    seen = set()
    for row in targets:
        _require(isinstance(row, dict), "invalid census target")
        room, round_no, ply, width, worlds = (
            row.get(k) for k in ("room", "round", "ply", "tie_width", "worlds"))
        _require(isinstance(room, str) and room in by_room
                 and _integer(round_no, 1, 2 ** 31 - 1)
                 and _integer(ply, 0, 99) and ply % 4 != 3
                 and _integer(width, 2, 2 ** 31 - 1)
                 and _integer(worlds, 1, 2 ** 31 - 1), "invalid census target")
        key = room, round_no, ply
        _require(key not in seen, f"duplicate census target {key}")
        seen.add(key)
    _require({room for room, _, _ in seen} == set(by_room), "unused indexed logs")
    return manifest, by_room, targets


def _snapshot(source, dest, expected_sha, room):
    digest = hashlib.sha256()
    with source.open("rb") as inp, dest.open("xb") as out:
        for chunk in iter(lambda: inp.read(1024 * 1024), b""):
            digest.update(chunk)
            out.write(chunk)
    _require(digest.hexdigest() == expected_sha, f"room {room} log SHA-256 differs")
    rounds = group_rounds(str(dest))
    _require(all(event.get("room") == room for events in rounds.values() for event in events),
             f"room {room} log event identity differs")
    return rounds


def _census_targets(room, rounds, min_start, policy):
    """Select completed same-level alternatives from the production census."""
    for round_no, events in sorted(rounds.items()):
        starts = [i for i, event in enumerate(events) if event["e"] == "round_start"]
        _require(len(starts) <= 1, f"duplicate room-round start at {(room, round_no)}")
        if not starts:
            continue
        events = events[starts[0]:]
        if (events[0]["t"] < min_start
                or sum(event["e"] == "round_end" for event in events) != 1
                or any(event.get("training_excluded")
                       or (event.get("experiment") or {}).get("training_excluded") for event in events)):
            continue
        plays = [event for event in events if event["e"] == "play"]
        committed = [play for event in events if event["e"] == "trick" for play in event["plays"]]
        def actions(rows):
            return [(row["seat"], sorted(row["cards"])) for row in rows]

        _require(actions(plays) == actions(committed), f"committed play drift at {(room, round_no)}")
        for ply, event in enumerate(plays):
            record = event.get("decision") or {}
            position = ply % 4
            if (event.get("bot") is not True or record.get("policy") != policy
                    or not record.get("leaf_greedy_finish_exact_skipped") or position == 3):
                continue
            worlds = record.get("worlds")
            key = room, round_no, ply
            _require(record.get("work_complete") is True and type(worlds) is int and worlds > 0,
                     f"invalid exact-skip control at {key}")
            if position == 0:
                if (record.get("exact_lead_status") != "complete"
                        or not record.get("exact_lead_tie_baseline_kept")):
                    continue
                _require(record.get("exact_lead_first_trick") == "minimax"
                         and worlds == record.get("exact_lead_worlds_completed"),
                         f"invalid exact lead control at {key}")
            else:
                if record.get("exact_follow_abandoned"):
                    continue
                _require(record.get("exact_follow_attempted") is True
                         and record["exact_follow_abandoned"] is None
                         and worlds == record.get("exact_follow_worlds"),
                         f"invalid exact follow control at {key}")
            tied, incumbent = price.exact_tie_ballot(record, position)
            if len(tied) >= 2 and incumbent in tied:
                yield {"room": room, "round": round_no, "ply": ply,
                       "tie_width": len(tied), "worlds": worlds}


def _scan_census(index_path, expected_sha, log_dir, temp, *, logs=None):
    index = _read_pinned(index_path, expected_sha, INDEX_SCHEMA)
    indexed = _index_rooms(index.get("rooms"))
    min_start = index.get("min_round_started_at")
    _require(type(min_start) is int and min_start >= 0, "invalid round start cutoff")
    policy = price.releases.load(price.census.RELEASE)["bot_name"]
    rooms, targets = [], []
    for room, (name, sha) in sorted(indexed.items()):
        source = log_dir / name
        try:
            rounds = _snapshot(source, temp / name, sha, room)
        except FileNotFoundError as exc:
            raise ValueError(f"indexed room {room} log absent") from exc
        selected = list(_census_targets(room, rounds, min_start, policy))
        if selected:
            rooms.append({"room": room, "log": name, "sha256": sha})
            targets.extend(selected)
            if logs is not None:
                logs[room] = rounds
    _require(targets, "no exact ties from the pinned census")
    return {"schema": SCHEMA, "room_index_sha256": expected_sha,
            "rooms": rooms, "targets": targets}


def build_manifest(index_path, expected_sha, log_dir):
    with TemporaryDirectory(prefix="s178-tie-census-") as temp:
        return _scan_census(index_path, expected_sha, log_dir, Path(temp))


def _true_deal(root, measured):
    if measured["control_committed"] == measured["alternative_committed"]:
        return {"status": "unchanged", "signed_level_delta": 0.0}
    if max(map(len, root.hands)) > price.census.DD_MAX_CARDS:
        return {"status": "outside_hand_cap"}
    # Use the original requests so the engine applies any throw reduction.
    scores = price.census.dd_scores(root, root.turn, {
        "control": measured["control_requested"],
        "alternative": measured["alternative_requested"],
    })
    if "error" in scores:
        return {"status": "solver_refused", "reason": scores["error"]}
    if not all(isfinite(scores[key]) for key in ("control", "alternative")):
        return {"status": "solver_refused", "reason": "nonfinite signed level"}
    return {"status": "solved", "control": scores["control"],
            "alternative": scores["alternative"], "nodes": scores["nodes"],
            "signed_level_delta": scores["alternative"] - scores["control"]}


def _target(side, row, logs, *, true_deal=False):
    room, round_no, ply = (row[k] for k in ("room", "round", "ply"))
    if room not in logs:
        return {"status": "missing", "reason": "room log absent"}
    events = logs[room].get(round_no, [])
    if ply >= sum(event["e"] == "play" for event in events):
        return {"status": "missing", "reason": "round or play absent"}
    try:
        root, historical = price.replay._logged_control_events(events, ply)
    except ValueError as exc:
        return {"status": "refused", "reason": str(exc)}
    position = len(root.trick.plays)
    record = historical[0]
    _require(position == ply % 4 and record.get("worlds") == row["worlds"],
             f"census position or world count differs at {(room, round_no, ply)}")
    try:
        tied, _ = price.exact_tie_ballot(record, position)
    except ValueError as exc:
        return {"status": "refused", "reason": str(exc)}
    _require(len(tied) == row["tie_width"], f"census tie width differs at {(room, round_no, ply)}")
    try:
        measured = price.measure_logged_tie(side, root, historical)
    except ValueError as exc:
        return {"status": "refused", "reason": str(exc)}
    _require(measured["root_value_rows"] == row["tie_width"] * row["worlds"],
             f"pricer work differs at {(room, round_no, ply)}")
    result = {
        "status": "priced", "price": measured,
        "requested_changed": measured["control_requested"] != measured["alternative_requested"],
        "committed_changed": measured["control_committed"] != measured["alternative_committed"],
    }
    if true_deal:
        result["true_deal"] = _true_deal(root, measured)
    return result


def _summarize(rows, *, true_deal=False):
    counts = Counter(row["status"] for row in rows)
    priced = [row for row in rows if row["status"] == "priced"]
    result = {
        "scheduled": len(rows), "priced": counts["priced"],
        "missing": counts["missing"], "refused": counts["refused"],
        "requested_changes": sum(row["requested_changed"] for row in priced),
        "committed_changes": sum(row["committed_changed"] for row in priced),
        "priced_work": {key: sum(row["price"][key] for row in priced)
                        for key in ("seconds", "root_value_rows", "reply_plays")},
    }
    if true_deal:
        comparisons = [row["true_deal"] for row in priced]
        counts = Counter(row["status"] for row in comparisons)
        solved = [row["signed_level_delta"] for row in comparisons if row["status"] == "solved"]
        result["true_deal"] = {
            "unchanged": counts["unchanged"],
            "improved": sum(delta > 0 for delta in solved),
            "tied": sum(delta == 0 for delta in solved),
            "worsened": sum(delta < 0 for delta in solved),
            "outside_hand_cap": counts["outside_hand_cap"],
            "solver_refused": counts["solver_refused"],
            "unpriced": len(rows) - len(priced),
            "mean_delta_on_solved_changes": sum(solved) / len(solved) if solved else None,
        }
    return result


def _resume_prefix(path, expected_sha, identity, targets):
    raw = path.read_bytes()
    _require(_digest(expected_sha) and hashlib.sha256(raw).hexdigest() == expected_sha,
             "prefix SHA-256 differs")
    lines = raw.splitlines(keepends=True)
    _require(0 < len(lines) <= len(targets) and all(line.endswith(b"\n") for line in lines),
             "prefix must contain whole rows within the schedule")
    rows = []
    for offset, line in enumerate(lines):
        slot = strict_json(line)
        _require(isinstance(slot, dict) and slot.get("identity") == identity
                 and type(slot.get("offset")) is int and slot["offset"] == offset,
                 "prefix differs from the execution identity or order")
        row, target = slot.get("row"), targets[offset]
        _require(isinstance(row, dict) and all(type(row.get(k)) is type(v) and row[k] == v
                                             for k, v in target.items()),
                 "prefix differs from the ordered target")
        status = row.get("status")
        _require(status in ("priced", "missing", "refused"), "prefix row has an unknown status")
        if status == "priced":
            work = row.get("price")
            _require(isinstance(work, dict)
                     and work.get("root_value_rows") == target["tie_width"] * target["worlds"]
                     and _integer(work.get("reply_plays"), 0, 2**63 - 1)
                     and type(work.get("seconds")) in (float, int) and work["seconds"] >= 0
                     and all(type(row.get(k)) is bool for k in ("requested_changed", "committed_changed")),
                     "prefix row has invalid pricing work")
            comparison = row.get("true_deal")
            _require((isinstance(comparison, dict) and comparison.get("status") in
                      ("unchanged", "outside_hand_cap", "solver_refused", "solved")
                      and (comparison["status"] != "solved"
                           or type(comparison.get("signed_level_delta")) in (float, int)))
                     if identity["true_deal"] else comparison is None,
                     "prefix row differs from the true-deal mode")
        rows.append(row)
    return raw, rows


def _price_tape(path, identity, preserved, rows, targets, logs, side_factory):
    with path.open("xb") as tape:
        if preserved:
            tape.write(preserved)
            tape.flush()
            os.fsync(tape.fileno())
        if len(rows) == len(targets):
            return rows
        side = side_factory()
        for offset in range(len(rows), len(targets)):
            target = targets[offset]
            row = {**target, **_target(side, target, logs, true_deal=identity["true_deal"])}
            slot = dict(identity=identity, offset=offset, row=row)
            tape.write((json.dumps(slot, allow_nan=False, sort_keys=True) + "\n").encode())
            tape.flush()
            os.fsync(tape.fileno())
            rows.append(row)
    return rows


def price_batch(manifest, expected_sha, log_dir, side_factory, *, index, index_sha,
                true_deal=False, tape=None, execution_sha=None, prefix=None, prefix_sha=None,
                capacity_roots=None):
    _require((tape is None and execution_sha is None) or (tape is not None and _digest(execution_sha)),
             "a pricing tape requires its exact execution SHA-256")
    _require((prefix is None and prefix_sha is None) or
             (tape is not None and prefix is not None and _digest(prefix_sha)),
             "continuation requires a new tape and a pinned prefix")
    schedule, indexed, targets = load_manifest(manifest, expected_sha)
    if capacity_roots is not None:
        _require(tape is not None and prefix is None and
                 _integer(capacity_roots, 1, min(MAX_CAPACITY_ROOTS, len(targets) - 1)),
                 "capacity requires a new tape and a proper prefix of at most 16 roots")
    _require(_digest(index_sha) and schedule.get("room_index_sha256") == index_sha,
             "manifest room-index SHA-256 differs")
    identity = dict(schema=TAPE_SCHEMA, execution_sha256=execution_sha, manifest_sha256=expected_sha,
                    room_index_sha256=index_sha, true_deal=true_deal)
    preserved, prior = (b"", []) if prefix is None else _resume_prefix(prefix, prefix_sha, identity, targets)
    scan_started = monotonic()
    with TemporaryDirectory(prefix="s178-tie-batch-") as temp:
        logs = {}
        expected = _scan_census(index, index_sha, log_dir, Path(temp), logs=logs)
        _require(indexed == _index_rooms(expected["rooms"]) and targets == expected["targets"],
                 "manifest schedule differs from the full pinned census")
        if capacity_roots is not None:
            pricing_started = monotonic()
            prefix_targets = targets[:capacity_roots]
            rows = _price_tape(tape, identity, b"", [], prefix_targets, logs, side_factory)
            counts = Counter(row["status"] for row in rows)
            return {
                "schema": CAPACITY_SCHEMA, "manifest_sha256": expected_sha,
                "room_index_sha256": index_sha, "execution_sha256": execution_sha,
                "status": "CAPACITY_COMPLETE" if counts["priced"] == capacity_roots else "CAPACITY_INCOMPLETE",
                "scheduled_roots": len(targets), "prefix_roots": capacity_roots,
                "priced": counts["priced"], "missing": counts["missing"], "refused": counts["refused"],
                "scan_wall_seconds": pricing_started - scan_started,
                "pricing_wall_seconds": monotonic() - pricing_started,
                "tape_bytes": tape.stat().st_size,
                "scheduled_value_rows": sum(row["worlds"] * row["tie_width"] for row in targets),
                "prefix_value_rows": sum(row["worlds"] * row["tie_width"] for row in prefix_targets),
            }
        if tape is None:
            side = side_factory()
            rows = [{**target, **_target(side, target, logs, true_deal=true_deal)} for target in targets]
        else:
            rows = _price_tape(tape, identity, preserved, prior, targets, logs, side_factory)
    by_round = defaultdict(list)
    for row in rows:
        by_round[row["room"], row["round"]].append(row)
    counts = _summarize(rows, true_deal=true_deal)
    return {
        "schema": SCHEMA, "manifest_sha256": expected_sha, "room_index_sha256": index_sha,
        "status": "COMPLETE" if counts["priced"] == counts["scheduled"] else "INCOMPLETE",
        "counts": counts,
        "by_site": {site: _summarize([row for row in rows if (row["ply"] % 4 == 0) == lead],
                                    true_deal=true_deal)
                    for site, lead in (("lead", True), ("follow", False))},
        "by_room_round": [{"room": room, "round": round_no, **_summarize(group, true_deal=true_deal)}
                          for (room, round_no), group in sorted(by_round.items())],
        "rows": rows,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path,
                        help="Price this census manifest. Omit to generate the manifest.")
    parser.add_argument("--room-index", type=Path, required=True)
    parser.add_argument("--manifest-sha256")
    parser.add_argument("--room-index-sha256", required=True)
    parser.add_argument("--log-dir", type=Path, required=True)
    parser.add_argument("--inputs", type=Path, action="append")
    parser.add_argument("--true-deal", action="store_true",
                        help="Compare changed plays by bounded double-dummy on the recorded deal.")
    parser.add_argument("--tape", type=Path, help="Create a new durable tape of terminal pricing rows.")
    parser.add_argument("--execution-sha256", help="Pin of the reviewed pricing execution.")
    parser.add_argument("--prefix", type=Path, help="Complete lines from an earlier tape with the same pin.")
    parser.add_argument("--prefix-sha256")
    parser.add_argument("--capacity-roots", type=int,
                        help="Price a bounded initial prefix into a new tape and report only capacity.")
    args = parser.parse_args(argv)
    if not args.manifest:
        if (args.manifest_sha256 or args.inputs or args.true_deal or args.tape is not None
                or args.execution_sha256 or args.prefix is not None or args.prefix_sha256
                or args.capacity_roots is not None):
            parser.error("room-index mode does not accept pricing inputs")
        manifest = build_manifest(args.room_index, args.room_index_sha256, args.log_dir)
        print(json.dumps(manifest, allow_nan=False, sort_keys=True))
        return 0
    if not args.manifest_sha256 or not args.inputs:
        parser.error("pricing mode requires --manifest-sha256 and --inputs")

    def make_side():
        env = price.census.served_env(args.inputs, overrides=("teacher-unbudgeted",))
        return price.census.Side(env)

    report = price_batch(args.manifest, args.manifest_sha256, args.log_dir, make_side,
                         index=args.room_index, index_sha=args.room_index_sha256, true_deal=args.true_deal,
                         tape=args.tape, execution_sha=args.execution_sha256,
                         prefix=args.prefix, prefix_sha=args.prefix_sha256, capacity_roots=args.capacity_roots)
    print(json.dumps(report, allow_nan=False, sort_keys=True))
    return 0 if report["status"] in ("COMPLETE", "CAPACITY_COMPLETE") else 2


if __name__ == "__main__":
    raise SystemExit(main())
