"""Validate Fly inventory before the operator releases the isolated timing guest."""
import argparse
import json
from pathlib import Path
import re

APP = "shengji-s171-timing"
GUEST = {"cpu_kind": "performance", "cpus": 1, "memory_mb": 2048}


def admit(machines, machine_id, image_digest):
    if (len(machines) != 1 or re.fullmatch("[a-f0-9]+", machine_id) is None
            or re.fullmatch("sha256:[a-f0-9]{64}", image_digest) is None):
        raise ValueError("expected one machine and the reviewed image digest")
    machine, = machines
    config = machine["config"]
    if (machine["id"] != machine_id or machine["state"] != "started"
            or machine["region"] != "ewr" or machine["image_ref"]["digest"] != image_digest
            or any(config["guest"].get(key) != value for key, value in GUEST.items())):
        raise ValueError("guest identity, image, geometry, region or state drift")
    if (config.get("services") or config.get("mounts") or config.get("env")
            or config.get("auto_destroy") is not True
            or config.get("restart", {}).get("policy") != "no"
            or config.get("init", {}).get("cmd") != ["/bin/sleep", "3600"]):
        raise ValueError("guest must auto-destroy after the expiring sleep command, without services or volumes")
    return {"app": APP, "machine": machine_id, "image": image_digest}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("machine")
    parser.add_argument("image_digest")
    args = parser.parse_args()
    print(json.dumps(admit(json.loads(args.inventory.read_text()), args.machine, args.image_digest)))
