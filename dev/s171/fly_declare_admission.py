"""Validate Fly inventory before the operator releases the isolated timing guest."""
import argparse
import json
from pathlib import Path
import re

APP = "shengji-s171-timing"
GUEST = {"cpu_kind": "performance", "cpus": 1, "memory_mb": 2048}
STUDENT_WAVE = "udv-student-wave-v1"
MAX_STUDENT_GUESTS = 8


def _valid_id(machine_id):
    return isinstance(machine_id, str) and re.fullmatch("[a-f0-9]+", machine_id) is not None


def _inventory(snapshot, student_wave):
    if not isinstance(snapshot, dict) or not student_wave:
        if not isinstance(snapshot, list) or len(snapshot) != 1:
            raise ValueError("expected one machine in the isolated app")
        return snapshot
    if snapshot.keys() != {"schema", "owned_ids", "machines"} or snapshot["schema"] != STUDENT_WAVE:
        raise ValueError("invalid student wave inventory")
    owned, machines = snapshot["owned_ids"], snapshot["machines"]
    if (not isinstance(owned, list) or not isinstance(machines, list)
            or not 1 <= len(owned) == len(machines) <= MAX_STUDENT_GUESTS
            or not all(_valid_id(machine_id) for machine_id in owned)
            or len(set(owned)) != len(owned)
            or {machine["id"] for machine in machines} != set(owned)):
        raise ValueError("student wave inventory differs from owned guests or exceeds the cap")
    return machines


def verify_wave_inventories(shards):
    """Every member of a wave must bind the same complete app snapshot."""
    for digest, members in shards.values():
        if any(shards.get(member, (None, ()))[0] != digest for member in members):
            raise ValueError("student wave peers do not share the same sealed inventory")


def admit(snapshot, machine_id, image_digest, *, student_wave=False):
    if not _valid_id(machine_id) or re.fullmatch("sha256:[a-f0-9]{64}", image_digest) is None:
        raise ValueError("expected the reviewed machine and image digest")
    machines = _inventory(snapshot, student_wave)
    if not any(machine["id"] == machine_id for machine in machines):
        raise ValueError("producing guest is absent from the isolated inventory")
    for machine in machines:
        _admit_machine(machine, image_digest)
    return {"app": APP, "machine": machine_id, "image": image_digest}


def _admit_machine(machine, image_digest):
    config = machine["config"]
    if (machine["state"] != "started"
            or machine["region"] != "ewr" or machine["image_ref"]["digest"] != image_digest
            or any(config["guest"].get(key) != value for key, value in GUEST.items())):
        raise ValueError("guest identity, image, geometry, region or state drift")
    if (config.get("services") or config.get("mounts") or config.get("env")
            or config.get("auto_destroy") is not True
            or config.get("restart", {}).get("policy") != "no"
            or config.get("init", {}).get("cmd") != ["/bin/sleep", "3600"]):
        raise ValueError("guest must auto-destroy after the expiring sleep command, without services or volumes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("machine")
    parser.add_argument("image_digest")
    parser.add_argument("--student-wave", action="store_true")
    args = parser.parse_args()
    print(json.dumps(admit(json.loads(args.inventory.read_text()), args.machine, args.image_digest,
                           student_wave=args.student_wave)))
