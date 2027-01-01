"""Construct the direct duel reservation from reviewed inputs. No launch or raw read."""

import json
import os
import socket
import subprocess
import sys
from importlib import import_module
from pathlib import Path
from typing import Any

import c2_screen as screen
import c2_smoke as smoke
import rt5_udv_strength_packet as packet
from shengji.native_check import NATIVE_MODULES, require_all_native

ROOT = smoke.ROOT.parent / "codex-s217-screen-v1"
TREE = ROOT / "source"
WINDOW = "s217-c2-3217000000"
INPUTS = {
    "exposure.json": "bcd1f601f35cb2ba517f518911f7af270d982322bc0233a023ca12aa49976751",
    "check.json": "2b01045d804c42fa7e9bd2899dc6b7d934261c145680f0bca397d60a226ecb32",
}


def reservation(head: str, receipt: str, smoke_pin: str) -> tuple[dict[str, Any], list[Path]]:
    screen.guard(ROOT)
    timing = screen.deadlines(screen.require_smoke(receipt, smoke_pin))
    paths = [ROOT / name for name in INPUTS]
    for path in paths:
        if smoke.digest(path) != INPUTS[path.name]:
            raise ValueError("wrong screen clearance")
    manifest = TREE / "server/releases/r57.json"
    if smoke.digest(manifest) != smoke.MANIFEST:
        raise ValueError("different R57 release")
    models = ROOT / "models"
    weights = [models / item["basename"] for item in json.loads(manifest.read_bytes())["packages"].values()]
    if len(weights) != 3 or any(not p.is_file() or p.resolve() != p for p in weights):
        raise ValueError("expected local R57 weights")
    sources = [
        Path(m.__file__).resolve()
        for m in (
            packet,
            packet.strength,
            packet.strength.room,
            packet.strength.room.srv,
            screen,
            smoke,
            smoke.c2_witness,
        )
    ]
    native = [Path(import_module(name).__file__).resolve() for name in NATIVE_MODULES]
    if any(not p.is_relative_to(TREE) for p in sources + native):
        raise ValueError("foreign screen runtime")
    paths.extend([manifest, TREE / "server/runs/seed_windows.d" / f"{WINDOW}.json", Path(sys.executable).resolve()])
    plan = {
        "root": str(ROOT),
        "host": socket.gethostname(),
        "head": head,
        "workers": smoke.WORKERS,
        "shards": [10] * screen.SHARDS,
        "direct_release": 57,
        "manifest_sha256": smoke.MANIFEST,
        "seed0": packet.DIRECT_SEED0,
        "deals": packet.DIRECT_DEALS,
        "window": WINDOW,
        "deal_delay_seconds": 0.2,
        "smoke_receipt_sha256": receipt,
        "smoke_reservation_sha256": smoke_pin,
        "reader": {"name": "codex", "path": str(sources[0]), "sha256": smoke.digest(sources[0])},
        "producer_sha256": smoke.digest(sources[1]),
        "room_sha256": smoke.digest(sources[2]),
        "runtime_sha256": smoke.digest(sources[3]),
        "package_dirs": [str(models)],
        "lower_bound": "lb95_one_sided",
        "bar": {"lb95_min": -0.010, "max_play_fault_share": 0.0001},
        **timing,
    }
    packet._sides(plan)
    return plan, paths + weights + sources + native


def stage(receipt: str, smoke_pin: str) -> None:
    if socket.gethostname() != "Jerrys-Mac-Studio.local" or Path.cwd() != ROOT or "SHENGJI_ALLOW_PURE" in os.environ:
        raise ValueError("unexpected duel environment")
    require_all_native("C2 duel")

    def git(*args: str) -> str:
        return subprocess.check_output(["git", "-C", TREE, *args], text=True).strip()

    head = git("rev-parse", "HEAD")
    if git("status", "--porcelain") or head != git("rev-parse", "origin/main"):
        raise ValueError("expected clean merged source")
    check_registry()
    plan, paths = reservation(head, receipt, smoke_pin)
    paths.extend([Path(__file__).resolve(), TREE / "server/scripts/lanes/lane_lib.sh"])
    screen.guard(ROOT)
    path = ROOT / "reservation.json"
    with path.open("x") as stream:
        print(json.dumps(plan, sort_keys=True, allow_nan=False), file=stream)
    packet._reservation(ROOT, smoke.digest(path))
    with (ROOT / "pins").open("x") as stream:
        for entry in paths:
            if entry.resolve() != entry or not entry.is_file() or not entry.stat().st_size:
                raise ValueError("unexpected pin input")
            print(smoke.digest(entry), entry, sep="  ", file=stream)


def check_registry() -> None:
    subprocess.run(
        [
            "/bin/bash",
            "-ec",
            'source "$1"; LANE_SEED_TREE=$2; LANE_PY=$3; LANE_SEED_PURPOSE=screen; '
            'lane_require_registered_seeds 3217000000 3920 || { echo "$LANE_MSG" >&2; exit 6; }',
            "screen",
            str(TREE / "server/scripts/lanes/lane_lib.sh"),
            str(TREE),
            sys.executable,
        ],
        env={"PATH": "/usr/bin:/bin:/usr/sbin:/sbin"},
        check=True,
        timeout=60,
    )


if __name__ == "__main__":
    reviewed_receipt_sha256, reviewed_plan_sha256 = sys.argv[1:]
    stage(reviewed_receipt_sha256, reviewed_plan_sha256)
