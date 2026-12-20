"""Single-use C2 guest process and three-room handoff over the private machine connection."""

import json
import os
import re
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from hashlib import sha256
from importlib import import_module
from pathlib import Path

PYTHON = "/app/server/.venv/bin/python"
ROOT = Path("/tmp/shengji-c2")
ROOM = re.compile("[A-Z0-9]{4}")


def directory(run_id: str) -> Path:
    if not re.fullmatch(r"(baseline|pooled)-[a-z0-9]{8,32}", run_id):
        raise ValueError("invalid arm identity")
    return ROOT / run_id


def seals(logs: Path) -> dict[str, str]:
    result = {}
    for path in logs.glob("*.jsonl"):
        if not ROOM.fullmatch(path.stem) or not path.is_file() or path.resolve() != path:
            raise ValueError("invalid guest room")
        if not 0 < path.stat().st_size <= 32 * 1024**2:
            raise ValueError("invalid log size")
        raw = path.read_bytes()
        if not raw.endswith(b"\n"):
            raise ValueError("incomplete guest log")
        result[path.stem] = sha256(raw).hexdigest()
    if len(result) != 3:
        raise ValueError("expected exactly three guest rooms")
    return result


def wait_stop(child: subprocess.Popen, stop: Path, deadline: float) -> None:
    while True:
        if child.poll() is not None:
            raise RuntimeError("premature guest exit")
        if time.monotonic() >= deadline:
            raise TimeoutError("guest watchdog")
        if stop.is_file() and not stop.is_symlink():
            break
        time.sleep(0.1)


def supervise(dest: Path, command: list[str], env: dict[str, str], *, seconds: float) -> None:
    dest.mkdir(mode=0o700)
    for name in ("logs", "data"):
        (dest / name).mkdir(mode=0o700)
    stop = dest / "STOP"
    deadline = time.monotonic() + seconds
    with (dest / "server.log").open("xb") as output:
        child = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT)
        try:
            wait_stop(child, stop, deadline)
            child.send_signal(signal.SIGINT)
            if child.wait(timeout=20) != 0:
                raise RuntimeError("unclean guest shutdown")
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
    record = {"run_id": dest.name, "logs": seals(dest / "logs")}
    with (dest / "end.partial").open("x") as stream:
        json.dump(record, stream)
    (dest / "end.partial").rename(dest / "end.json")


def start(run_id: str) -> None:
    app = os.environ["FLY_APP_NAME"]
    dest = directory(run_id)
    if not re.fullmatch("shengji-c2-load-[a-z0-9]{8,32}", app) or ROOT.resolve() != ROOT:
        raise ValueError("unexpected guest")
    if len(os.sched_getaffinity(0)) != 1:
        raise ValueError("expected single CPU")
    env = {
        "FLY_APP_NAME": app,
        "PATH": "/usr/bin:/bin",
        "HOME": str(dest),
        "SHENGJI_FAST": "1",
        "SHENGJI_LOG_DIR": str(dest / "logs"),
        "SHENGJI_DATA_DIR": str(dest / "data"),
        "PYTHONPATH": "/app/server:/app",
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    script = Path(__file__).resolve().with_name("c2_busy.py")
    supervise(dest, [sys.executable, str(script), run_id.split("-")[0], str(ROOT / "models")], env, seconds=780)


class Transfer:
    """The outer controller binds command and get to one machine, with its own hard deadline."""

    def __init__(self, run_id: str, command: Callable[..., str], get: Callable[[Path, Path], None]) -> None:
        self.dest = directory(run_id)
        self.command = command
        self.get = get
        self.pending: dict[str, str] = {}
        self.start = self.clock()
        self.offset(self.start)
        self.stopped = False

    async def drive(self, url: str, output: Path, policy: str) -> int:
        c2_busy = import_module("c2_busy")

        arm = c2_busy.Arm(self.dest.name.startswith("pooled-"), policy, self.dest.name)
        status = await c2_busy.drive(url, output, arm=arm, drain_guest=self.drain_guest, fetch_log=self.fetch_log)
        if not self.stopped or self.pending:
            raise ValueError("incomplete handoff")
        return status

    def clock(self) -> list[tuple[int, int]]:
        samples = []
        for _ in range(3):
            before = time.time_ns()
            value = int(self.command(PYTHON, "-S", "-c", "import time;print(time.time_ns())"))
            after = time.time_ns()
            if after < before:
                raise ValueError("client clock reversed")
            samples.append((value - after, value - before))
        return samples

    def drain_guest(self) -> float:
        if self.stopped:
            raise ValueError("already stopped")
        self.stopped = True
        samples = self.start + self.clock()
        self.command("touch", str(self.dest / "STOP"))
        offset = self.offset(samples)
        terminal = str(self.dest / "end.json")
        wait = 'for i in $(seq 1 25); do if test -f "$1"; then cat "$1"; exit; fi; sleep 1; done; exit 1'
        record = json.loads(self.command("/bin/sh", "-c", wait, "sh", terminal))
        logs = record["logs"]
        if record["run_id"] != self.dest.name or not isinstance(logs, dict) or len(logs) != 3:
            raise ValueError("wrong guest terminal")
        if any(not ROOM.fullmatch(room) or not re.fullmatch("[0-9a-f]{64}", pin) for room, pin in logs.items()):
            raise ValueError("invalid room seal")
        self.pending = logs
        return offset

    @staticmethod
    def offset(samples: list[tuple[int, int]]) -> float:
        low = max(pair[0] for pair in samples)
        high = min(pair[1] for pair in samples)
        if not 0 <= high - low <= 200_000_000:
            raise ValueError("ambiguous clock offset")
        return (low + high) / 2e9

    def fetch_log(self, room: str, target: Path) -> str:
        if room not in self.pending or target.name != f"{room}.jsonl" or os.path.lexists(target):
            raise ValueError("unknown or repeated log")
        pin = self.pending.pop(room)
        self.get(self.dest / "logs" / target.name, target)
        return pin


if __name__ == "__main__":
    (identity,) = sys.argv[1:]
    start(identity)
