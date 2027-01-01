"""Read-only Ultra operator checks. A clean sample cannot authorize dispatch.

Both smoke and duel require one- and five-minute loads at most 8. This conservative
idle bound is about a quarter of the 30-core host and catches sustained contention
spread across many processes below the per-process threshold. Check other jobs
separately. Save both preflight samples and all heartbeat samples with the packet
and its readout archive.

From the checkout run ssh ultra /usr/bin/python3 -I -B - before < dev/s171/c2_witness.py
before requesting release and again immediately before dispatch. During the duel
sample with 'heartbeat' in place of 'before' every 30 seconds until terminal.
Inspect review_pids for other workloads. A refusal or missing sample calls for investigation, never an automatic retry.
"""

import json
import math
import os
import re
import socket
import stat
import subprocess
import sys
import time
from typing import Any
from pathlib import Path

IDLE_LOAD_MAX = 8
HOST = "Jerrys-Mac-Studio.local"
FLEET = Path("/Users/jeryyu/fleet")
PATTERNS = {
    "catan": r"catan|openhex|onpolicy_rows\.py",
    "ladder": r"\bladder-load-\d+\b|\bladder_capacity_bench\.py\b",
    "census": r"post_leg|y_datagen|\blaunch\.py\b",
    "producer": r"c2_(smoke|duel)\.(sh|py)|rt5_udv_strength_packet\.py",
    "spawn": r"multiprocessing\.spawn",
}


def census(snapshot: str, observer: int) -> dict[str, list[int]]:
    """Keep only reason and pid. Full process arguments may contain secrets."""
    seen = set()
    found: dict[str, list[int]] = {}
    for line in snapshot.splitlines():
        number, cpu_text, command = line.split(maxsplit=2)
        pid, cpu = int(number), float(cpu_text)
        if pid in seen or pid < 0 or not math.isfinite(cpu) or cpu < 0:
            raise ValueError("invalid process sample")
        seen.add(pid)
        if pid == observer:
            continue
        for reason, pattern in PATTERNS.items():
            if re.search(pattern, command, re.I):
                found.setdefault(reason, []).append(pid)
        if cpu >= 50:
            found.setdefault("busy", []).append(pid)
    if not {1, observer}.issubset(seen):
        raise ValueError("incomplete process sample")
    return found


def processes() -> dict[str, list[int]]:
    sample = subprocess.check_output(
        ["/bin/ps", "-axww", "-o", "pid=,%cpu=,command="],
        text=True,
        errors="replace",
        env={"LC_ALL": "C"},
        timeout=10,
    )
    return census(sample, os.getpid())


def competing_work() -> bool:
    # The launcher's own producer and lock are expected during capture.
    return not {"catan", "ladder", "census"}.isdisjoint(processes())


def before() -> dict[str, Any]:
    matches = processes()
    review = {k: matches.pop(k) for k in ("spawn", "busy") if k in matches}
    load = os.getloadavg()[:2]
    locked = any(os.path.lexists(base / ".claude-host.lock") for base in (FLEET, FLEET.parent))
    return {
        "matches": matches,
        "review_pids": review,
        "load": load,
        "locked": locked,
        "blocked": bool(matches) or locked or not all(0 <= n <= IDLE_LOAD_MAX for n in load),
    }


def heartbeat(root: Path, now: float) -> dict[str, Any]:
    """Inspect only metadata. Even an exit with a terminal needs separate adjudication."""
    path = root / "progress.jsonl"
    if root.resolve() != root or os.path.lexists(root / "terminal.json"):
        raise ValueError("wrong root or terminal present, check lane status")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not info.st_size:
        raise ValueError("invalid progress file")
    age = now - info.st_mtime
    return {"heartbeat_age_s": age, "blocked": not 0 <= age <= 90}


def main(mode: str) -> int:
    if socket.gethostname() != HOST or mode not in ("before", "heartbeat"):
        raise ValueError("wrong host or mode")
    result = before() if mode == "before" else heartbeat(FLEET / "codex-s217-screen-v1", time.time())
    print(json.dumps({"host": HOST, "mode": mode, "utc_s": time.time(), **result}))
    if result["blocked"]:
        return 3
    return 2 if result.get("review_pids") else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
