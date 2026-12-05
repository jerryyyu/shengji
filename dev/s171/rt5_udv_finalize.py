"""Seal a Fly acceptance plan from its reviewed binding and collected shard metadata."""

import argparse
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import tarfile

from fly_declare_admission import APP, admit, verify_wave_inventories
import rt5_udv_cohort as cohort


MAX_STUDENT_SHARD_DEALS = 10


def _publish(path, plan):
    raw = (json.dumps(plan, allow_nan=False, sort_keys=True) + "\n").encode()
    if len(raw) > cohort.META_BYTES:
        raise ValueError("acceptance plan exceeds the reader's metadata bound")
    with path.open("xb") as stream:
        stream.write(raw)
    return sha256(raw).hexdigest()


def bind_student(root, candidate_sha):
    """Bind a complete Fly inventory before its reviewed launcher can dispatch."""
    import rt5_udv_student_room as student

    root = root.absolute()
    if root.resolve() != root or not root.is_dir():
        raise ValueError("expected canonical cohort root")
    cohort._hold(root)
    request = json.loads(cohort._sealed(root / "student-dispatch.json", cohort.META_BYTES, candidate_sha))
    if request.get("root") != str(root) or request.get("app") != APP or request.get("mode") != "student":
        raise ValueError("expected an isolated student cohort")
    plan = {key: value for key, value in request.items() if key != "root"}
    for digest in ("launcher_id", "bundle_sha256", "pair_sha256", "student_sha256",
                   "student_adapter_sha256", "producer_sha256"):
        if not re.fullmatch(r"[a-f0-9]{64}", plan.get(digest, "")):
            raise ValueError(f"missing Fly source pin {digest}")
    if (plan["student_adapter_sha256"] != sha256(Path(student.__file__).read_bytes()).hexdigest()
            or plan["producer_sha256"] != sha256(Path(cohort.room.__file__).read_bytes()).hexdigest()):
        raise ValueError("Fly plan differs from the exact room or student consumer source")
    if not plan["reader"]["name"] or plan["reader"] != cohort._reader_ref(plan, plan["reader"]["name"]):
        raise ValueError("Fly plan requires its exact named reader")
    cohort.room.require_registered_span(plan["window"], plan["seed0"], 0, plan["count"])

    options = cohort.joint_options(root, plan)
    student_report = root / "student-report.json"
    joint_checks = ()
    if options:
        from dev.bd_declare_speed import joint_candidate as joint
        from shengji.ai.unified_numpy import PACKAGE_MAX_BYTES

        artifacts = options["joint_artifacts"]
        trunk, _ = student.load_candidate(student_report, plan["student_sha256"], artifacts)
        evidence = json.loads(cohort._sealed(student_report, student.STUDENT_REPORT_BYTES, plan["student_sha256"]))
        joint_checks = (
            ("dev/bd_declare_speed/joint_candidate.py", cohort.META_BYTES, plan["joint_candidate_sha256"]),
            (joint.PACKAGE_MEMBER, PACKAGE_MAX_BYTES, trunk.package_sha256),
            (joint.HEAD_MEMBER, joint.MAX_HEAD_BYTES, evidence["head_sha256"]),
        )
    cohort._sealed(root / "local-pair.json", cohort.META_BYTES, plan["pair_sha256"])
    bundle = root / "bundle.tgz"
    if bundle.resolve() != bundle or not bundle.is_file():
        raise ValueError("expected canonical Fly bundle")
    with bundle.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != plan["bundle_sha256"]:
            raise ValueError("Fly bundle seal differs")
        stream.seek(0)
        with tarfile.open(fileobj=stream, mode="r:gz") as package:
            if not joint_checks and "dev/bd_declare_speed/joint_candidate.py" in package.getnames():
                raise ValueError("joint timing bundle requires a reserved joint loader")
            checks = (
                ("student-report.json", student.STUDENT_REPORT_BYTES, plan["student_sha256"]),
                ("dev/s171/rt5_udv_student_room.py", cohort.META_BYTES, plan["student_adapter_sha256"]),
                ("dev/s171/rt5_udv_room.py", cohort.META_BYTES, plan["producer_sha256"]),
            )
            for name, limit, digest in checks + joint_checks:
                member = package.getmember(name)
                if not member.isfile() or member.size > limit:
                    raise ValueError(f"invalid Fly bundle member {name}")
                with package.extractfile(member) as member_stream:
                    if file_digest(member_stream, "sha256").hexdigest() != digest:
                        raise ValueError(f"Fly bundle member seal differs for {name}")
    if not joint_checks:
        student.load_student(student_report, plan["student_sha256"])

    cursor, inventories = 0, {}
    for shard in plan["shards"]:
        if shard.keys() != {"machine", "start", "count", "inventory_sha256"}:
            raise ValueError("expected an inventory-only Fly shard")
        machine = shard["machine"]
        count = shard["count"]
        if (not re.fullmatch(r"[a-f0-9]+", machine) or machine in inventories
                or not cohort._span(shard["start"], count) or shard["start"] != cursor
                or count > MAX_STUDENT_SHARD_DEALS):
            raise ValueError("Fly student shards must partition the reservation within the room cap")
        inventory = cohort._sealed(root / machine / "inventory.json", cohort.META_BYTES, shard["inventory_sha256"])
        snapshot = json.loads(inventory)
        admit(snapshot, machine, plan["image"], student_wave=True)
        members = snapshot["owned_ids"] if isinstance(snapshot, dict) else [machine]
        inventories[machine] = (shard["inventory_sha256"], members)
        cursor += count
    verify_wave_inventories(inventories)
    if cursor != plan["count"]:
        raise ValueError("Fly student shards do not cover the reservation")
    cohort._hold(root)
    return _publish(root / "binding.json", plan)


def finalize(root, binding_sha256):
    root = root.absolute()
    if root.resolve() != root or not root.is_dir():
        raise ValueError("expected canonical cohort root")
    cohort._hold(root)
    plan = json.loads(cohort._sealed(root / "binding.json", cohort.META_BYTES, binding_sha256))
    if plan["app"] != APP or not plan["reader"]["name"]:
        raise ValueError("expected the isolated timing app and a named reader")
    cohort._reader_ref(plan, plan["reader"]["name"])
    cohort.room.require_registered_span(plan["window"], plan["seed0"], 0, plan["count"])
    for shard in plan["shards"]:
        if (shard.keys() != {"machine", "start", "count", "inventory_sha256"}
                or not re.fullmatch(r"[a-f0-9]+", shard["machine"])):
            raise ValueError("expected an inventory-only shard binding")
        directory = root / shard["machine"]
        for name, field in (("receipt.json", "receipt_sha256"), ("producer.done", "terminal_sha256"),
                            ("cpu-observation.json", "cpu_sha256")):
            shard[field] = sha256(cohort._bytes(directory / name, cohort.META_BYTES)).hexdigest()
    tapes, _ = cohort._shards(root, plan)
    for path, receipt in tapes:
        if path.resolve() != path or not path.is_file() or path.stat().st_size != receipt["bytes"]:
            raise ValueError("transported timing tape is missing or incomplete")
    cohort._hold(root)
    return _publish(root / "plan.json", plan)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("input_sha256")
    parser.add_argument("--bind-student", action="store_true")
    args = parser.parse_args()
    print((bind_student if args.bind_student else finalize)(args.root, args.input_sha256))
