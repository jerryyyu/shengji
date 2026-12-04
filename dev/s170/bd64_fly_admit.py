"""Verify the isolated Fly guest before releasing BD64 timing."""
import argparse
import json
from pathlib import Path
import re

APP = "shengji-bd64-ewr-dec03"
IMAGE = "sha256:637739e42582cca7a10faa7e2bb5395bda498ae9d3d04f13c76a38df2ec5b278"


def admit(machines, machine_id):
    if len(machines) != 1 or not re.fullmatch("[a-f0-9]+", machine_id):
        raise ValueError("expected one identified guest")
    machine, = machines
    config = machine["config"]
    expected = {"cpu_kind": "performance", "cpus": 1, "memory_mb": 2048}
    if (machine["id"] != machine_id or machine["state"] != "started"
            or machine["region"] != "ewr" or machine["image_ref"]["digest"] != IMAGE
            or any(config["guest"].get(key) != value for key, value in expected.items())):
        raise ValueError("guest image, identity, geometry or state differs")
    if (config.get("services") or config.get("mounts") or config.get("env")
            or config.get("auto_destroy") is not True
            or config.get("restart", {}).get("policy") != "no"
            or config.get("init", {}).get("cmd") != ["/bin/sleep", "3600"]):
        raise ValueError("guest lifetime or isolation differs")
    return {"app": APP, "machine": machine_id, "image": IMAGE, "guest": expected}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("machine_id")
    args = parser.parse_args()
    print(json.dumps(admit(json.loads(args.inventory.read_text()), args.machine_id)))
