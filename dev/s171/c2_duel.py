"""Ultra launch checks for the one-attempt, smoke-qualified direct screen."""

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import c2_screen as screen
from c2_freeze import ROOT, TREE
from shengji.native_check import require_all_native

HOST = "Jerrys-Mac-Studio.local"
SCRIPT = TREE / "dev/s171/c2_duel.sh"


def admission(path: Path, token: str) -> None:
    if not 0 <= time.time() - path.stat().st_mtime < 30 or max(os.getloadavg()[:2]) > 32:
        raise ValueError("stale queue or busy Ultra")
    rows = json.loads(screen._bytes(path, 1_000_000))["hosts"]["ultra"]
    active = [row for row in rows if not row.get("filler")]
    if not active or not token or any(row["state"] == "running" for row in rows):
        raise ValueError("Ultra unavailable")
    matching = [row for row in rows if row.get("id") == ROOT.name or row.get("sha") == token]
    expected = {"id": ROOT.name, "sha": token, "state": "released", "kind": "screen", "launcher": str(SCRIPT)}
    if matching != active[:1] or active[0].get("blocked_on") or any(active[0].get(k) != v for k, v in expected.items()):
        raise ValueError("wrong queue entry")


def ceiling(plan: dict[str, Any]) -> int:
    timing = screen.deadlines(screen.require_smoke(plan["smoke_receipt_sha256"], plan["smoke_reservation_sha256"]))
    if any(plan.get(k) != v for k, v in timing.items()) or type(plan["lane_seconds"]) is not int:
        raise ValueError("unqualified lane ceiling")
    return plan["lane_seconds"]


def check_attempt(root: Path, token: str) -> None:
    attempt = root / "attempt"
    lock = root.parent / ".claude-host.lock"
    owner = screen._bytes(lock / "owner", 1024).decode().split()
    if owner[:2] != [os.environ["C2_OWNER"], root.name] or not attempt.is_dir() or attempt.resolve() != attempt:
        raise ValueError("missing attempt or lock ownership")
    if screen._bytes(root / "launcher.RELEASE", 4096).decode().split()[0] != token:
        raise ValueError("release changed")
    if os.getpriority(os.PRIO_PROCESS, 0) != 19:
        raise ValueError("expected nice 19")
    (attempt / "capture").mkdir()


def main(action: str) -> None:
    if socket.gethostname() != HOST or Path.cwd() != ROOT or "SHENGJI_ALLOW_PURE" in os.environ:
        raise ValueError("wrong duel environment")
    screen.guard(ROOT)
    require_all_native("Ultra duel")
    pin = os.environ["C2_PLAN_SHA"]
    plan = screen.packet._reservation(ROOT, pin)
    head = subprocess.check_output(["git", "-C", TREE, "rev-parse", "HEAD"], text=True).strip()
    if plan["head"] != head or plan["host"] != HOST or plan["reader"]["name"] != "codex":
        raise ValueError("wrong duel source, host or reader")
    limit = ceiling(plan)
    if action == "ceiling":
        print(limit)
        return
    if str(limit) != os.environ["LANE_MAX_SECONDS"]:
        raise ValueError("wrong supervisor deadline")
    token = os.environ["LANE_ARMED_ID"]
    admission(ROOT / "queue.json", token)
    if action == "guard":
        return
    if action != "capture":
        raise ValueError("unexpected action")
    check_attempt(ROOT, token)
    screen.capture(ROOT, pin)


if __name__ == "__main__":
    main(sys.argv[1])
