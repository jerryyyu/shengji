"""Stage and supervise a single fixed-concurrency, verdict-free Ultra smoke."""

import argparse
import json
import os
import socket
import subprocess
import sys
import time
from hashlib import sha256
from pathlib import Path
from importlib import import_module

import c2_witness
from shengji.native_check import NATIVE_MODULES, require_all_native

ROOT = Path("/Users/jeryyu/fleet/codex-s217-smoke-v3")
TREE = ROOT / "source"
PRIOR_NAME = "codex-s217-smoke-v1"
COMPLETED_NAME = "codex-s217-smoke-v2"
WORKERS = 16
WINDOW = "s217-c2-3217020000"
MANIFEST = "6319518fa6e7d27ae45462a21952cafd066d593bac55c175ed0d12dd14bb6c51"


def digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def guard(root: Path) -> None:
    if root == ROOT:
        guard(root.with_name(COMPLETED_NAME))
        prior = root.with_name(PRIOR_NAME)
        if any(
            os.path.lexists(prior / name)
            for name in ("HOLD", "READOUT.HOLD", "launcher.HOLD", "attempt", "supervisor.claim", "launcher.RELEASE")
        ):
            raise RuntimeError("prior smoke held or admitted")
    if any(os.path.lexists(root / name) for name in ("HOLD", "READOUT.HOLD", "launcher.HOLD")):
        raise RuntimeError("smoke held")


def idle_load() -> bool:
    """Check short load averages and competing jobs even while their workers are waiting."""
    return all(0 <= value <= 8 for value in os.getloadavg()[:2]) and not c2_witness.competing_work()


def queue(path: Path, token: str) -> None:
    if path.is_symlink() or not 0 <= time.time() - path.stat().st_mtime < 30:
        raise ValueError("stale queue snapshot")
    hosts = json.loads(path.read_bytes())["hosts"]
    # A completed attempt can remain in history, never in the active queue.
    retired = (PRIOR_NAME, COMPLETED_NAME)
    launchers = {str(ROOT.with_name(name) / "source/dev/s171/c2_smoke.sh") for name in retired}
    if any(
        row.get("id") in retired or row.get("launcher") in launchers
        for entries in hosts.values()
        for row in entries
    ):
        raise ValueError("prior smoke still queued")
    rows = hosts["ultra"]
    active = [row for row in rows if not row.get("filler")]
    if not active or any(row["state"] == "running" for row in rows):
        raise ValueError("Ultra unavailable")
    first = active[0]
    if (
        (first["id"], first["state"]) != (ROOT.name, "released")
        or first["sha"] != token
        or first.get("blocked_on")
        or first["launcher"] != str(TREE / "dev/s171/c2_smoke.sh")
    ):
        raise ValueError("queue does not release this launcher first")


def evidence(root: Path) -> None:
    exposure = json.loads((root / "exposure.json").read_bytes())
    checks = json.loads((root / "check.json").read_bytes())
    name = "f65f70885affe1970aa39ae9c6899e04505da48a84eeb7fcdb6c17c3e8dc92a3"
    expected = {"seed0": 3217020000, "count": 16, "deals_used": 16, "deal_keys_sha256": name}
    if exposure["windows"] != {WINDOW: expected} or exposure["distinct"] != WORKERS:
        raise ValueError("unexpected smoke population")
    if checks != {"holdout": 12048, "roster": 273819, "screen": 3920}:
        raise ValueError("RT6 inventory differs")
    if exposure["rt5"] != {"controls": 50, "keys": 250000, "overlaps": 0, "spans": 50}:
        raise ValueError("RT5 exposure differs")
    if exposure["initializer"] != {"control_hits": 1, "overlaps": 0, "seeds": 834400, "stores": 132}:
        raise ValueError("initializer exposure differs")


def smoke_plan(head: str, sources: list[Path]) -> dict:
    """Use the duel checkout's own modules when checking the saved smoke."""
    return {
        "root": str(ROOT),
        "host": "Jerrys-Mac-Studio.local",
        "head": head,
        "workers": WORKERS,
        "smoke": True,
        "direct_release": 57,
        "manifest_sha256": MANIFEST,
        "deal_delay_seconds": 0.2,
        "package_dirs": [str(ROOT / "models")],
        "window": WINDOW,
        "seed0": 3217020000,
        "deals": WORKERS,
        "shards": [1] * WORKERS,
        "reader": {
            "name": "codex",
            "path": str(ROOT / "source/dev/s171/rt5_udv_strength_packet.py"),
            "sha256": digest(sources[0]),
        },
        "producer_sha256": digest(sources[1]),
        "room_sha256": digest(sources[2]),
        "runtime_sha256": digest(sources[3]),
    }


def stage(head: str) -> None:
    evidence(ROOT)
    packet = import_module("rt5_udv_strength_packet")
    manifest = TREE / "server/releases/r57.json"
    if digest(manifest) != MANIFEST:
        raise ValueError("unexpected R57 release")
    paths = [
        manifest,
        TREE / "server/runs/seed_windows.d" / f"{WINDOW}.json",
        ROOT / "exposure.json",
        ROOT / "check.json",
        Path(sys.executable).resolve(),
    ]
    sources = [
        Path(m.__file__).resolve()
        for m in (packet, packet.strength, packet.strength.room, packet.strength.room.srv, c2_witness)
    ]
    native = [Path(import_module(name).__file__).resolve() for name in NATIVE_MODULES]
    if any(not path.is_relative_to(TREE) for path in sources + native):
        raise ValueError("foreign runtime")
    models = ROOT / "models"
    weights = [models / item["basename"] for item in json.loads(manifest.read_bytes())["packages"].values()]
    if len(weights) != 3 or any(p.is_symlink() or not p.is_file() for p in weights):
        raise ValueError("expected three local R57 packages")
    plan = smoke_plan(head, sources)
    packet._sides(plan)
    with (ROOT / "reservation.json").open("x") as stream:
        print(json.dumps(plan, sort_keys=True), file=stream)
    packet._reservation(ROOT, digest(ROOT / "reservation.json"))
    with (ROOT / "pins").open("x") as stream:
        for path in paths + sources + native + weights:
            if not path.stat().st_size or path.is_symlink():
                raise ValueError("invalid pin input")
            print(digest(path), path, sep="  ", file=stream)


def supervise(root: Path, command: list[str], seconds: float) -> None:
    guard(root)
    children = []
    deadline = time.monotonic() + seconds
    try:
        for index in range(WORKERS):
            guard(root)
            with (root / f"child-{index}.log").open("xb") as log:
                children.append(subprocess.Popen([*command, "--capture", "--shard-index", str(index)], stdout=log))
        while True:
            guard(root)
            statuses = [child.poll() for child in children]
            if any(status not in (None, 0) for status in statuses):
                raise RuntimeError("smoke shard failed")
            if time.monotonic() >= deadline:
                raise TimeoutError("shard watchdog")
            if None not in statuses:
                break
            time.sleep(0.2)
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
        for child in children:
            child.wait()
    pins = [(root / f"child-{index}.log").read_text().strip().splitlines()[-1] for index in range(WORKERS)]
    guard(root)
    subprocess.run([*command, "--seal-shards", *pins], check=True, timeout=60)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["stage", "guard", "capture"])
    action = parser.parse_args().action
    if socket.gethostname() != "Jerrys-Mac-Studio.local" or Path.cwd() != ROOT or "SHENGJI_ALLOW_PURE" in os.environ:
        raise ValueError("unexpected smoke environment")
    guard(ROOT)
    require_all_native("Ultra smoke")
    head = subprocess.check_output(["git", "-C", TREE, "rev-parse", "HEAD"], text=True).strip()
    if not idle_load():
        raise ValueError("Ultra load ceiling or competing workload")
    if action == "stage":
        stage(head)
        return
    packet = import_module("rt5_udv_strength_packet")
    pin = os.environ["C2_PLAN_SHA"]
    token = os.environ["LANE_ARMED_ID"]
    plan = json.loads(packet._sealed(ROOT / "reservation.json", packet.META_BYTES, pin))
    if plan["head"] != head or plan.get("smoke") is not True:
        raise ValueError("reservation drift")
    queue(ROOT / "queue.json", token)
    if action == "guard":
        return
    attempt = ROOT / "attempt"
    owner = packet._bytes(ROOT.parent / ".claude-host.lock/owner", 1024).decode().partition("\n")[0].split()
    if owner[:2] != [os.environ["C2_OWNER"], ROOT.name] or not attempt.is_dir() or attempt.resolve() != attempt:
        raise ValueError("missing attempt or lock ownership")
    if packet._bytes(ROOT / "launcher.RELEASE", 4096).decode().partition("\n")[0].split()[:1] != [token]:
        raise ValueError("release changed")
    if os.getpriority(os.PRIO_PROCESS, 0) != 19:
        raise ValueError("expected supervised low-priority capture")
    (attempt / "capture").mkdir()
    supervise(
        ROOT,
        [
            sys.executable,
            "-B",
            str(TREE / "dev/s171/rt5_udv_strength_packet.py"),
            str(ROOT),
            "--reservation-sha256",
            pin,
        ],
        480,
    )


if __name__ == "__main__":
    main()
