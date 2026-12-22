"""Capture the reserved async strength comparison and read its sealed tape once."""

import argparse
import asyncio
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import socket
from typing import Any
from unittest.mock import patch

import rt5_udv_room as timing
import rt5_udv_strength as strength
import rt5_udv_student_room as student
from rt5_udv_cohort import META_BYTES, ROOM_BYTES, _bytes, _hold, _sealed, _span
from shengji import releases, seeds
from shengji.luna.benchmark_readout_receipt import run_once


DIRECT_SEED0 = 3217000000
DIRECT_DEALS = 3920
SMOKE_SEED0 = 3217010000
SMOKE_DEALS = 16
SMOKE_WINDOW = "s217-c2-3217010000"


def _sha(path):
    return sha256(path.read_bytes()).hexdigest()


def _validate_smoke_plan(plan: dict[str, Any]) -> None:
    expected = {
        "direct_release": 57, "seed0": SMOKE_SEED0, "deals": SMOKE_DEALS, "workers": SMOKE_DEALS,
        "window": SMOKE_WINDOW, "shards": [1] * SMOKE_DEALS, "deal_delay_seconds": 0.2,
    }
    if (any(type(plan.get(key)) is not type(value) or plan[key] != value for key, value in expected.items())
            or {"student", "bar", "lower_bound"} & plan.keys()):
        raise ValueError("expected the reserved R57 smoke span, concurrency and pace")


def _validate_screen_load(plan: dict[str, Any]) -> None:
    expected = {
        "seed0": DIRECT_SEED0, "window": f"s217-c2-{DIRECT_SEED0}",
        "deal_delay_seconds": 0.2, "workers": SMOKE_DEALS,
    }
    shards = plan.get("shards")
    if (any(type(plan.get(k)) is not type(v) or plan[k] != v for k, v in expected.items())
            or not isinstance(shards, list) or len(shards) < SMOKE_DEALS):
        raise ValueError("direct duel requires the registered screen, smoke concurrency and real card pace")


def _validate_mode(plan: dict[str, Any]) -> bool:
    smoke = plan.get("smoke", False)
    if type(smoke) is not bool:
        raise ValueError("smoke mode must be a boolean")
    if smoke:
        _validate_smoke_plan(plan)
        bar = {}
    else:
        bar = plan["bar"]
    required = {"lb95_min", "max_play_fault_share"}
    if not smoke and (not required <= bar.keys() <= required | {"full_w64_lb95_min"}
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in bar.values())
            or not 0 <= bar["max_play_fault_share"] <= 1):
        raise ValueError("expected the preregistered strength and fault bars")
    if not smoke and "direct_release" in plan:
        if (type(plan["direct_release"]) is not int or plan["direct_release"] != 57
                or plan["deals"] != DIRECT_DEALS or "student" in plan):
            raise ValueError("direct duel requires the complete R57 screen")
        _validate_screen_load(plan)
        if (bar != {"lb95_min": -0.010, "max_play_fault_share": 0.0001}
                or plan.get("lower_bound") != "lb95_one_sided"):
            raise ValueError("direct duel requires the one-sided non-inferiority bar")
    if "student" in plan:
        spec = plan["student"]
        expected_source = {
            "adapter": _sha(Path(student.__file__)),
            "scorer": _sha(Path(student.scorer.__file__)),
            "actor_view": _sha(Path(student.teacher.__file__)),
            "admission_trace": _sha(Path(student.trace.__file__)),
        }
        if "joint_artifacts" in spec:
            from dev.bd_declare_speed import joint_candidate

            joint = spec["joint_artifacts"]
            if (not isinstance(joint, list) or len(joint) != 2
                    or any(not isinstance(path, str) or not Path(path).is_absolute() for path in joint)):
                raise ValueError("joint strength requires absolute package and head paths")
            if spec.get("include_r56") is not True:
                raise ValueError("joint strength requires the served R56 control")
            expected_source["joint_candidate"] = _sha(Path(joint_candidate.__file__))
        if (bar.keys() != required or spec["source_sha256"] != expected_source
                or not Path(spec["report_path"]).is_absolute()
                or not re.fullmatch(r"[a-f0-9]{64}", spec["report_sha256"])
                or type(spec.get("include_r56", False)) is not bool
                or (spec["report_sha256"] == student.NOMINATED_STUDENT_SHA256 and not spec.get("include_r56"))):
            raise ValueError("student strength reservation differs from its exact source or head")
    return smoke


def _reservation(root: Path, digest: str) -> dict[str, Any]:
    _hold(root)
    plan = json.loads(_sealed(root / "reservation.json", META_BYTES, digest))
    reader = plan["reader"]
    path = Path(__file__).resolve()
    if (plan["root"] != str(root) or root.resolve() != root or reader["path"] != str(path)
            or reader["sha256"] != _sha(path) or not reader["name"]
            or plan["producer_sha256"] != _sha(Path(strength.__file__))
            or plan["room_sha256"] != _sha(Path(strength.room.__file__))
            or plan["runtime_sha256"] != _sha(Path(strength.room.srv.__file__))
            or not _span(plan["seed0"], plan["deals"])):
        raise ValueError("strength reservation differs from the exact source or room span")
    smoke = _validate_mode(plan)
    pace = plan.get("deal_delay_seconds")
    if type(pace) not in (int, float) or not math.isfinite(pace) or not 0 < pace <= 0.2:
        raise ValueError("expected the reserved positive card cadence")
    registry = seeds.load(seeds.DEFAULT_REGISTRY)
    window = seeds.find(registry, plan["window"])
    if window is None or (window["purpose"], window["seed0"], window["clusters"]) != (
            "other" if smoke else "screen", plan["seed0"], plan["deals"]):
        raise ValueError("strength reservation differs from its registered window")
    if "shards" in plan:
        counts = plan["shards"]
        if (not isinstance(counts, list) or not counts
                or any(type(count) is not int or count <= 0 for count in counts)
                or sum(counts) != plan["deals"]):
            raise ValueError("strength shards must partition the reserved deal span")
    seeds.require_disjoint(registry, plan["seed0"], plan["deals"], exclude_name=plan["window"],
                           what=plan["window"])
    return plan


def _sides(plan):
    directories = [Path(path) for path in plan["package_dirs"]]
    if "direct_release" in plan:
        manifest = json.loads(_sealed(releases.manifest_path(57), META_BYTES, plan["manifest_sha256"]))
        releases.validate(manifest)
        if manifest["release"] != 57 or len(directories) != 1:
            raise ValueError("direct duel requires R57 and one complete package directory")
        paths = releases.package_paths(manifest, directories[0])
        if paths.keys() != manifest["packages"].keys():
            raise ValueError("incomplete local R57 packages")
        env = releases.local_env(manifest, paths)
        budgets = ("SHENGJI_PV_SERVING_BUDGET_SECONDS", "SHENGJI_PV_BURY_SERVING_BUDGET_SECONDS")
        if any(float(env.get(key, "nan")) != 3 for key in budgets):
            raise ValueError("direct comparison requires the three-second R57 play and bury budgets")
        return strength.direct_sides(env)
    pair = json.loads(_sealed(Path(plan["pair_path"]), META_BYTES, plan["pair_sha256"]))
    if "student" in plan:
        spec = plan["student"]
        pair = timing.validate_pair(pair)
        options = {}
        if "joint_artifacts" in spec:
            options["joint_artifacts"] = tuple(Path(path) for path in spec["joint_artifacts"])
        sides = student.build_sides(directories, pair, Path(spec["report_path"]), spec["report_sha256"], **options)
        if spec.get("include_r56", False):
            _, release = timing.rt5_envs(directories, pair)
            sides["r56"] = timing.timing.dev.duel.Side(release)
        return sides
    return strength.build_sides(directories, timing.validate_pair(pair),
                                include_full_w64="full_w64_lb95_min" in plan["bar"])


def _rooms(plan, deals):
    if "direct_release" in plan:
        return deals * 2
    third_arm = "full_w64_lb95_min" in plan["bar"] or plan.get("student", {}).get("include_r56", False)
    return deals * (6 if third_arm else 4)


def _shard(root, plan, index):
    if type(index) is not int or not 0 <= index < len(plan.get("shards", [])):
        raise ValueError("expected a reserved strength shard index")
    counts = plan["shards"]
    return root / f"shard-{index:05d}", sum(counts[:index]), counts[index]


def _check_cadence(plan: dict[str, Any], record: dict[str, Any]) -> None:
    delay = record.get("deal_delay_seconds")
    if type(delay) not in (int, float) or delay != plan["deal_delay_seconds"]:
        raise ValueError("scored strength room differs from the reserved card cadence")
    if "direct_release" not in plan:
        return
    row = record["row"]
    gaps = row.get("card_gaps")
    close = row.get("first_card_to_declare_close")
    play = row.get("first_card_to_play")
    if not isinstance(gaps, list) or len(gaps) != 4 * strength.room.HAND_SIZE - 1:
        raise ValueError("incomplete direct room publication gaps")
    # The room paces from the previous publication. Allow one microsecond
    # of clock skew, but never let a slower frame mask a rushed one.
    if (any(type(v) not in (int, float) or not math.isfinite(v) for v in (*gaps, close, play))
            or min(gaps) < delay - 1e-6 or not math.fsum(gaps) <= close <= play):
        raise ValueError("inconsistent direct room publication timing")


async def capture(root, reservation_sha256, *, index=None):
    plan = _reservation(root, reservation_sha256)
    if (socket.gethostname() != plan["host"] or not timing.fast.is_active()
            or timing._gelu_float32 is None or timing.timing.srv.DEAL_DELAY != 0.2
            or timing.rules_profile.active() != timing.rules_profile.DEFAULT):
        raise ValueError("expected the admitted host and compiled paced-room runtime")
    sides = _sides(plan)
    if "shards" in plan:
        directory, start, count = _shard(root, plan, index)
        directory.mkdir(mode=0o700)
    elif index is not None:
        raise ValueError("strength reservation is not sharded")
    else:
        directory, start, count = root, 0, plan["deals"]
    digest = sha256()
    size = rooms = 0
    smoke_options = {"smoke": True} if plan.get("smoke") else {}
    with (directory / "rooms.jsonl").open("xb") as stream, patch.object(
            strength.room.srv, "DEAL_DELAY", plan["deal_delay_seconds"]):
        async for row in strength.collect(sides, plan["seed0"], count, directory, root / "HOLD",
                                          start=start, **smoke_options):
            _hold(root)
            _check_cadence(plan, row)
            line = (json.dumps(row, allow_nan=False) + "\n").encode()
            if len(line) > ROOM_BYTES:
                raise ValueError("room evidence exceeds its record bound")
            stream.write(line)
            digest.update(line)
            size += len(line)
            rooms += 1
    _hold(root)
    if rooms != _rooms(plan, count):
        raise ValueError("producer did not score all rooms in its reserved span")
    terminal = dict(status="LANE DONE", reservation_sha256=reservation_sha256,
                    rooms=rooms, bytes=size, tape_sha256=digest.hexdigest())
    if index is not None:
        terminal.update(index=index, start=start, count=count)
    with (directory / "terminal.json").open("x") as stream:
        print(json.dumps(terminal, sort_keys=True), file=stream)
    return _sha(directory / "terminal.json")


def _shard_terminals(root, plan, reservation_sha256, digests):
    if not isinstance(digests, list) or len(digests) != len(plan["shards"]):
        raise ValueError("expected one terminal seal per reserved strength shard")
    for index, digest in enumerate(digests):
        directory, start, count = _shard(root, plan, index)
        terminal = json.loads(_sealed(directory / "terminal.json", META_BYTES, digest))
        scope = (terminal.get("index"), terminal.get("start"), terminal.get("count"))
        if any(type(value) is not int for value in scope) or scope != (index, start, count):
            raise ValueError("strength shard terminal differs from its reserved span")
        _check_terminal(terminal, reservation_sha256, _rooms(plan, count))
        yield directory / "rooms.jsonl", start, count, terminal


def seal_shards(root, reservation_sha256, digests):
    plan = _reservation(root, reservation_sha256)
    if "shards" not in plan:
        raise ValueError("strength reservation is not sharded")
    for path, _, _, terminal in _shard_terminals(root, plan, reservation_sha256, digests):
        if path.resolve() != path or not path.is_file() or path.stat().st_size != terminal["bytes"]:
            raise ValueError("strength shard tape is missing or incomplete")
    _hold(root)
    with (root / "terminal.json").open("x") as stream:
        print(json.dumps(dict(status="LANE DONE", reservation_sha256=reservation_sha256,
                              rooms=_rooms(plan, plan["deals"]), shards=digests), sort_keys=True), file=stream)
    return _sha(root / "terminal.json")


def _check_terminal(terminal, reservation_sha256, rooms):
    tape_digest = terminal.get("tape_sha256")
    if (terminal.get("status") != "LANE DONE" or terminal.get("reservation_sha256") != reservation_sha256
            or terminal.get("rooms") != rooms or type(terminal.get("bytes")) is not int
            or not 0 < terminal["bytes"] <= ROOM_BYTES * rooms
            or not isinstance(tape_digest, str) or not re.fullmatch(r"[a-f0-9]{64}", tape_digest)):
        raise ValueError("strength terminal does not cover the reservation")


def _direct_verdict(levels: dict[str, float], deals: int, threshold: float) -> str:
    bound = levels["lb95_one_sided"]
    if levels["n"] != deals or type(bound) not in (int, float) or not math.isfinite(bound):
        raise ValueError("invalid paired direct strength estimate")
    return "PASS" if bound > threshold else "FAIL"


def read(root, reservation_sha256, terminal_sha256, reader):
    plan = _reservation(root, reservation_sha256)
    if plan["reader"]["name"] != reader:
        raise ValueError("strength readout belongs to another reader")
    terminal = json.loads(_sealed(root / "terminal.json", META_BYTES, terminal_sha256))
    rooms = _rooms(plan, plan["deals"])
    if (terminal.get("status") != "LANE DONE" or terminal.get("reservation_sha256") != reservation_sha256
            or terminal.get("rooms") != rooms):
        raise ValueError("strength terminal does not cover the reservation")
    identity = dict(root=str(root), reader=plan["reader"], reservation_sha256=reservation_sha256,
                    terminal_sha256=terminal_sha256)
    output = root / "readout"
    if output.exists() or output.is_symlink():
        receipt = json.loads(_bytes(output / "receipt.json", META_BYTES))
        if receipt.get("status") != "complete" or receipt.get("identity") != identity:
            raise ValueError("saved strength result belongs to another claim")
        result = json.loads(_sealed(output / "result.json", META_BYTES, receipt["result_sha256"]))
        _hold(root)
        return result
    sides = _sides(plan)
    if "shards" in plan:
        tapes = list(_shard_terminals(root, plan, reservation_sha256, terminal.get("shards")))
    else:
        _check_terminal(terminal, reservation_sha256, rooms)
        tapes = [(root / "rooms.jsonl", 0, plan["deals"], terminal)]

    def records():
        for path, start, count, shard in tapes:
            _hold(root)
            raw = _sealed(path, shard["bytes"], shard["tape_sha256"])
            lines = raw.splitlines()
            if len(raw) != shard["bytes"] or len(lines) != _rooms(plan, count) or not raw.endswith(b"\n"):
                raise ValueError("strength tape does not cover the reservation")
            lo = plan["seed0"] + start
            for line in lines:
                row = json.loads(line)
                if type(row["seed"]) is not int or not lo <= row["seed"] < lo + count:
                    raise ValueError("strength room lies outside its producing shard")
                _check_cadence(plan, row)
                yield row

    def analyze():
        if plan.get("smoke"):
            result = strength.summarize_smoke(records(), sides, (plan["seed0"], plan["deals"]))
            _hold(root)
            return result
        bar = plan["bar"]
        result = strength.summarize(records(), sides, plan["seed0"], plan["deals"],
                                    max_play_fault_share=bar["max_play_fault_share"])
        if "direct_release" in plan:
            result.update(direct_release=57, manifest_sha256=plan["manifest_sha256"],
                          lower_bound=plan["lower_bound"])
            if result.get("verdict") != "DEV_INVALID":
                result["verdict"] = _direct_verdict(result["direct_levels"], plan["deals"], bar["lb95_min"])
        elif "paired_delta" in result:
            passes = result["paired_delta"]["ci95"][0] > bar["lb95_min"]
            result["verdict"] = "PASS" if passes else "FAIL"
            if "full_w64_lb95_min" in bar:
                full = result["vs_full_w64"]
                full_passes = full["paired_delta"]["ci95"][0] > bar["full_w64_lb95_min"]
                full["verdict"] = "PASS" if full_passes else "FAIL"
                result["both_strength_bars_pass"] = passes and full_passes
        _hold(root)
        return dict(result, bar=bar, deal_delay_seconds=plan["deal_delay_seconds"])

    _hold(root)
    return run_once(output, identity, analyze)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--reservation-sha256", required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--capture", action="store_true")
    action.add_argument("--seal-shards", nargs="+", metavar="SHARD_TERMINAL_SHA256")
    action.add_argument("--read", nargs=2, metavar=("TERMINAL_SHA256", "READER"))
    parser.add_argument("--shard-index", type=int, help="reserved zero-based index for --capture")
    args = parser.parse_args()
    if args.shard_index is not None and not args.capture:
        parser.error("--shard-index requires --capture")
    root = args.root.absolute()
    if args.read:
        print(json.dumps(read(root, args.reservation_sha256, *args.read), allow_nan=False))
    elif args.seal_shards:
        print(seal_shards(root, args.reservation_sha256, args.seal_shards))
    else:
        print(asyncio.run(capture(root, args.reservation_sha256, index=args.shard_index)))
