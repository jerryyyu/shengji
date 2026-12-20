"""Pool sealed room timing samples across one-CPU Fly shards.

The pinned manifest orders contiguous spans and identifies their guest inventory
and producer seals. Each machine directory holds the pinned inventory.json and
receipt.json and the tape.jsonl named by that receipt.
"""

import argparse
from functools import partial
from hashlib import sha256
import json
from pathlib import Path
import re

from fly_declare_admission import admit, verify_wave_inventories
import rt5_udv_cpu as cpu
import rt5_udv_room as room
from shengji.luna.benchmark_readout_receipt import run_once

META_BYTES = 1 << 20
ROOM_BYTES = 256 << 10
CLOCK_REFUSAL = "declare commit preceded its admitted search"


def _bytes(path, limit, digest=None):
    if path.resolve() != path or not path.is_file():
        raise ValueError(f"expected canonical regular file: {path}")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit or (digest is not None and sha256(data).hexdigest() != digest):
        raise ValueError(f"size or seal differs: {path}")
    return data


def _sealed(path, limit, digest):
    if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError(f"missing SHA-256: {path}")
    return _bytes(path, limit, digest)


def _hold(root):
    for path in (root / "HOLD", root / "READOUT.HOLD"):
        if path.is_symlink() or path.exists():
            raise ValueError(f"readout HOLD: {path}")


def _span(seed0, count):
    return type(seed0) is int and seed0 >= 0 and type(count) is int and count > 0


def _shards(root, plan):
    cursor = 0
    receipts = []
    machines = set()
    cpu_evidence = []
    student_wave = plan["mode"] == "student"
    wave_inventory = {}
    for shard in plan["shards"]:
        machine, count = shard["machine"], shard["count"]
        if (not re.fullmatch(r"[a-f0-9]+", machine) or machine in machines
                or not _span(shard["start"], count) or shard["start"] != cursor):
            raise ValueError("Fly shards must partition the reserved seed span")
        machines.add(machine)
        directory = root / machine
        inventory = json.loads(_sealed(directory / "inventory.json", META_BYTES, shard["inventory_sha256"]))
        admit(inventory, machine, plan["image"], student_wave=student_wave)
        members = inventory["owned_ids"] if isinstance(inventory, dict) else [machine]
        wave_inventory[machine] = (shard["inventory_sha256"], members)
        terminal = _sealed(directory / "producer.done", META_BYTES, shard["terminal_sha256"]).decode().split()
        expected_terminal = [plan["launcher_id"], plan["bundle_sha256"], plan["image"],
                             shard["inventory_sha256"], machine, plan["window"], str(plan["seed0"]),
                             str(cursor), str(count), plan["mode"], shard["receipt_sha256"], "rc=0"]
        if terminal != expected_terminal:
            raise ValueError("Fly supervisor terminal differs from its released shard")
        receipt = json.loads(_sealed(directory / "receipt.json", META_BYTES, shard["receipt_sha256"]))
        expected = dict(status="LANE DONE", app=plan["app"], machine=machine, mode=plan["mode"],
                        seed0=plan["seed0"], start=cursor, count=count, producer_sha256=plan["producer_sha256"])
        if plan["mode"] == "student":
            expected.update(student_sha256=plan["student_sha256"],
                            student_adapter_sha256=plan["student_adapter_sha256"])
        if "joint_candidate_sha256" in plan:
            expected["joint_candidate_sha256"] = plan["joint_candidate_sha256"]
        fields = expected.keys() | {"bytes", "sha256"}
        epochs = {"started_epoch", "finished_epoch"}
        if (receipt.keys() not in (fields, fields | epochs)
                or any(type(receipt[k]) is not type(v) or receipt[k] != v for k, v in expected.items())
                or not re.fullmatch(r"[a-f0-9]{64}", receipt["sha256"])
                or type(receipt["bytes"]) is not int or receipt["bytes"] < 1
                or (epochs <= receipt.keys() and (
                    any(type(receipt[key]) is not int for key in epochs)
                    or not 0 <= receipt["started_epoch"] < receipt["finished_epoch"]))):
            raise ValueError("shard receipt differs from its reservation")
        if plan["mode"] == "student" and not epochs <= receipt.keys():
            raise ValueError("student timing requires guest capture epochs")
        if "cpu_sha256" in shard:
            witness = json.loads(_sealed(directory / "cpu-observation.json", META_BYTES, shard["cpu_sha256"]))
            cpu_evidence.append(dict(machine=machine, aggregate_steal=cpu.validate(
                witness, machine, shard["terminal_sha256"], receipt)))
        receipts.append((directory / "tape.jsonl", receipt))
        cursor += count
    verify_wave_inventories(wave_inventory)
    if cursor != plan["count"]:
        raise ValueError("Fly shards do not cover the full reservation")
    if cpu_evidence and len(cpu_evidence) != len(receipts):
        raise ValueError("Fly CPU evidence must cover every shard or be omitted for a diagnostic")
    return receipts, cpu_evidence


def _clock_recovery(root, plan, plan_sha, reader_ref, authorization):
    path, pin = authorization
    binding = json.loads(_sealed(Path(path).absolute(), META_BYTES, pin))
    expected = dict(root=str(root), cohort_sha256=plan_sha, reader=reader_ref,
                    analysis_sha256=sha256(Path(room.__file__).read_bytes()).hexdigest(),
                    producer_sha256=plan["producer_sha256"])
    if (plan["mode"] != "async" or plan["reader"]["name"] != reader_ref["name"]
            or any(binding.get(k) != v for k, v in expected.items())):
        raise ValueError("wrong clock recovery binding")
    terminal = _sealed(root / "U.terminal", META_BYTES, binding["supervisor_terminal_sha256"]).decode().split()
    if len(terminal) != 4 or terminal[:2] != ["SEALED", f"plan_sha256={plan_sha}"]:
        raise ValueError("clock recovery requires the sealed original supervisor terminal")
    refusal = json.loads(_sealed(root / "readout" / "refusal.json", META_BYTES, binding["refusal_sha256"]))
    original_claim = dict(root=str(root), cohort_sha256=plan_sha, reader=plan["reader"])
    if (refusal.get("status") != "refused" or refusal.get("identity") != original_claim
            or refusal.get("error") != {"type": "ValueError", "message": CLOCK_REFUSAL}
            or (root / "readout" / "receipt.json").exists()):
        raise ValueError("clock recovery requires the exact original timing refusal")
    return pin


def _reader_ref(plan, reader):
    here = Path(__file__).resolve()
    reader_ref = dict(name=reader, path=str(here), sha256=sha256(here.read_bytes()).hexdigest())
    if (not _span(plan["seed0"], plan["count"])
            or plan["mode"] not in ("serial", "async", "student")
            or (plan["mode"] == "student") != ("student_sha256" in plan)
            or (plan["mode"] == "student") != ("student_adapter_sha256" in plan)
            or ("joint_candidate_sha256" in plan and plan["mode"] != "student")
            or any(not re.fullmatch(r"[a-f0-9]{64}", plan[k])
                   for k in ("student_sha256", "student_adapter_sha256", "joint_candidate_sha256") if k in plan)
            or any(not re.fullmatch(r"[a-f0-9]{64}", plan[key])
                   for key in ("pair_sha256", "launcher_id", "bundle_sha256"))):
        raise ValueError("wrong reader or cohort reservation")
    return reader_ref


def joint_options(root, plan):
    if "joint_candidate_sha256" not in plan:
        return {}
    from dev.bd_declare_speed import joint_candidate as joint

    if sha256(Path(joint.__file__).read_bytes()).hexdigest() != plan["joint_candidate_sha256"]:
        raise ValueError("joint candidate loader differs from the cohort reservation")
    paths = (root / joint.PACKAGE_MEMBER, root / joint.HEAD_MEMBER)
    if any(path.resolve() != path or not path.is_file() for path in paths):
        raise ValueError("expected the canonical joint candidate artifacts")
    return dict(joint_artifacts=paths, paced_joint=True)


def read_once(root, plan_path, plan_sha, *, reader, inputs, pair_path, clock_recovery=None,
              student_report=None):
    root = root.absolute()
    if root.resolve() != root or not root.is_dir():
        raise ValueError("expected canonical cohort root")
    _hold(root)
    plan = json.loads(_sealed(plan_path.absolute(), META_BYTES, plan_sha))
    reader_ref = _reader_ref(plan, reader)
    output = root / "readout"
    identity = dict(root=str(root), cohort_sha256=plan_sha, reader=reader_ref)
    if clock_recovery is None:
        if plan["reader"] != reader_ref or plan["producer_sha256"] != sha256(Path(room.__file__).read_bytes()).hexdigest():
            raise ValueError("wrong reader or cohort reservation")
    else:
        identity["clock_recovery_sha256"] = _clock_recovery(root, plan, plan_sha, reader_ref, clock_recovery)
        output = root / "readout-clock-recovery"
    if output.exists() or output.is_symlink():
        receipt = json.loads(_bytes(output / "receipt.json", META_BYTES))
        if receipt.get("status") != "complete" or receipt.get("identity") != identity:
            raise ValueError("saved readout belongs to another claim")
        result = json.loads(_sealed(output / "result.json", META_BYTES, receipt["result_sha256"]))
        _hold(root)
        return result

    room.require_registered_span(plan["window"], plan["seed0"], 0, plan["count"])
    shards, cpu_evidence = _shards(root, plan)
    pair = json.loads(_sealed(pair_path.absolute(), META_BYTES, plan["pair_sha256"]))
    if plan["mode"] == "student":
        import rt5_udv_student_room as student

        if student_report is None:
            raise ValueError("student cohort requires the reserved pilot report")
        if sha256(Path(student.__file__).read_bytes()).hexdigest() != plan["student_adapter_sha256"]:
            raise ValueError("student adapter differs from the cohort reservation")
        sides = student.build_sides(inputs, pair, student_report.absolute(), plan["student_sha256"],
                                    **joint_options(root, plan))
        arms = student.ARMS
        summarize = partial(student.summarize, isolated_cpu_verified=bool(cpu_evidence))
    else:
        if student_report is not None:
            raise ValueError("unexpected pilot report for a non-student cohort")
        sides = room.build_sides(inputs, pair)
        asynchronous = plan["mode"] == "async"
        arms = room.async_arms(legacy_commit_clock=clock_recovery is not None) if asynchronous else room.ARMS
        summarize = room.summarize_async if asynchronous else room.summarize

    def records():
        for path, shard in shards:
            _hold(root)
            rooms = 2 * len(arms) * shard["count"]
            raw = _sealed(path, min(shard["bytes"], ROOM_BYTES * rooms), shard["sha256"])
            lines = raw.splitlines()
            if len(raw) != shard["bytes"] or not raw.endswith(b"\n") or len(lines) != rooms:
                raise ValueError("shard tape does not cover its reserved span")
            start = plan["seed0"] + shard["start"]
            for line in lines:
                record = json.loads(line)
                if type(record["seed"]) is not int or not start <= record["seed"] < start + shard["count"]:
                    raise ValueError("room appears outside its producing Fly shard")
                yield record

    def summarize_once():
        kwargs = {"legacy_commit_clock": True} if clock_recovery is not None else {}
        report = summarize(records(), sides, plan["seed0"], plan["count"], **kwargs)
        if not cpu_evidence or clock_recovery is not None:
            report["clears_150ms"] = False
            if "clears_queued_150ms" in report:
                report["clears_queued_150ms"] = False
            if "keeps_r55_deal_pace" in report:
                report["keeps_r55_deal_pace"] = False
            if "keeps_r56_deal_pace" in report:
                report["keeps_r56_deal_pace"] = False
        _hold(root)
        return dict(report, cohort_sha256=plan_sha, mode=plan["mode"], deals=plan["count"],
                    timing_cpu_evidence=cpu_evidence)

    _hold(root)
    return run_once(output, identity, summarize_once)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--plan-sha256", required=True)
    parser.add_argument("--reader", required=True)
    parser.add_argument("--inputs", type=Path, action="append", required=True)
    parser.add_argument("--rt5-pair", type=Path, required=True)
    parser.add_argument("--clock-recovery", nargs=2, metavar=("BINDING", "SHA256"))
    parser.add_argument("--student-report", type=Path)
    args = parser.parse_args()
    report = read_once(args.root, args.plan, args.plan_sha256, reader=args.reader,
                       inputs=args.inputs, pair_path=args.rt5_pair, clock_recovery=args.clock_recovery,
                       student_report=args.student_report)
    print(json.dumps(report, allow_nan=False))
