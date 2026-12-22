"""Single-use C2 guest process and three-room handoff over the private machine connection."""

import json
import os
import re
import secrets
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from http.client import HTTPConnection
from importlib import import_module
from pathlib import Path
from typing import Any

ROOT = Path("/tmp/shengji-c2")
ROOM = re.compile("[A-Z0-9]{4}")


def directory(run_id: str) -> Path:
    if not re.fullmatch(r"(baseline|pooled)-[a-z0-9]{8,32}", run_id):
        raise ValueError("invalid arm identity")
    return ROOT / run_id


def clocked(app: Callable, run_id: str) -> Callable:
    """Only the isolated guest stamps the controller's health probes."""
    directory(run_id)

    async def wrapped(scope: dict[str, Any], receive: Callable, send: Callable) -> object:
        if scope["type"] != "http" or scope["path"] != "/healthz":
            return await app(scope, receive, send)
        nonce = dict(scope["headers"]).get(b"x-c2-probe", b"")
        if not re.fullmatch(b"[a-f0-9]{32}", nonce):
            return await app(scope, receive, send)

        async def stamp(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                value = b" ".join((run_id.encode(), nonce, str(time.time_ns()).encode()))
                message = {**message, "headers": [*message.get("headers", ()), (b"x-c2-clock", value)]}
            await send(message)

        return await app(scope, receive, stamp)

    return wrapped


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
        "C2_RUN_ID": run_id,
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

    def __init__(
        self,
        run_id: str,
        command: Callable[..., str],
        get: Callable[[Path, Path], None],
        *,
        url: str,
        read_end: Callable[..., str] | None = None,
    ) -> None:
        match = re.fullmatch(r"http://127[.]0[.]0[.]1:([1-9][0-9]{0,4})", url)
        if not match or int(match[1]) > 65535:
            raise ValueError("expected private proxy on loopback")
        self.url = url
        self.port = int(match[1])
        self.dest = directory(run_id)
        self.command = command
        self.get = get
        self.read_end = command if read_end is None else read_end
        self.pending: dict[str, str] = {}
        self.start = self.clock()
        self.offset(self.start)
        self.stopped = False
        self.end: list[tuple[int, int]] = []

    async def collect(self, root: Path, policy: str) -> str:
        output = root / self.dest.name
        output.mkdir(mode=0o700)
        if await self.drive(output, policy) != 0:
            raise ValueError("invalid guest workload")
        return arm_seal(output)

    async def drive(self, output: Path, policy: str) -> int:
        c2_busy = import_module("c2_busy")

        arm = c2_busy.Arm(self.dest.name.startswith("pooled-"), policy, self.dest.name)
        status = await c2_busy.drive(self.url, output, arm=arm, drain_guest=self.drain_guest, fetch_log=self.fetch_log)
        if not self.stopped or self.pending:
            raise ValueError("incomplete handoff")
        with (output / "clock.json").open("x") as stream:
            json.dump({"run_id": self.dest.name, "start_ns": self.start, "end_ns": self.end}, stream)
        return status

    def clock(self) -> list[tuple[int, int]]:
        client = HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            return [self.probe(client) for _ in range(3)]
        finally:
            client.close()

    def probe(self, client: HTTPConnection) -> tuple[int, int]:
        nonce = secrets.token_hex(16)
        before = time.time_ns()
        client.request("GET", "/healthz", headers={"x-c2-probe": nonce})
        response = client.getresponse()
        after = time.time_ns()
        fields = response.getheader("x-c2-clock", "").split()
        if len(fields) != 3 or fields[:2] != [self.dest.name, nonce] or not fields[2].isdigit():
            raise ValueError("wrong guest clock identity")
        if after < before or response.status != 200 or json.loads(response.read())["ok"] is not True:
            raise ValueError("invalid guest health or clock")
        value = int(fields[2])
        return value - after, value - before

    def drain_guest(self) -> float:
        if self.stopped:
            raise ValueError("already stopped")
        self.stopped = True
        self.end = self.clock()
        samples = self.start + self.end
        self.command("touch", str(self.dest / "STOP"))
        offset = self.offset(samples)
        terminal = str(self.dest / "end.json")
        wait = 'for i in $(seq 1 25); do if test -f "$1"; then cat "$1"; exit; fi; sleep 1; done; exit 1'
        record = json.loads(self.read_end("/bin/sh", "-c", wait, "sh", terminal))
        logs = record["logs"]
        if record["run_id"] != self.dest.name or not isinstance(logs, dict) or len(logs) != 3:
            raise ValueError("wrong guest terminal")
        if any(not ROOM.fullmatch(room) or not re.fullmatch("[0-9a-f]{64}", pin) for room, pin in logs.items()):
            raise ValueError("invalid room seal")
        self.pending = logs
        return offset

    @staticmethod
    def estimate(samples: list[tuple[int, int]]) -> tuple[float, int]:
        """Signed intersection width. A small negative gap allows a host clock correction."""
        if any(lo > hi for lo, hi in samples):
            raise ValueError("invalid clock bracket")
        low = max(pair[0] for pair in samples)
        high = min(pair[1] for pair in samples)
        if not -100_000_000 <= high - low <= 200_000_000:
            raise ValueError("ambiguous clock offset")
        return (low + high) / 2e9, high - low

    @staticmethod
    def offset(samples: list[tuple[int, int]]) -> float:
        return Transfer.estimate(samples)[0]

    def fetch_log(self, room: str, target: Path) -> str:
        if room not in self.pending or target.name != f"{room}.jsonl" or os.path.lexists(target):
            raise ValueError("unknown or repeated log")
        pin = self.pending.pop(room)
        self.get(self.dest / "logs" / target.name, target)
        return pin


def arm_ids(token: str, pairs: int) -> list[str]:
    if not re.fullmatch("[a-z0-9]{8,24}", token) or type(pairs) is not int or not 1 <= pairs <= 9999:
        raise ValueError("invalid reservation")
    order = (("baseline", "pooled"), ("pooled", "baseline"))
    return [f"{arm}-{token}{index:04d}" for index in range(pairs) for arm in order[index % 2]]


def _payload(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 16 * 1024**2:
        raise ValueError("invalid arm artifact")
    return path.read_bytes()


def arm_seal(output: Path) -> str:
    """Bind the two consumer inputs at handoff before the next guest starts."""
    directory(output.name)
    if output.is_symlink():
        raise ValueError("aliased arm")
    return _digest(output.name, _payload(output / "report.json"), _payload(output / "clock.json"))


def _digest(name: str, report: bytes, clock: bytes) -> str:
    digest = sha256(name.encode())
    digest.update(sha256(report).digest())
    digest.update(sha256(clock).digest())
    return digest.hexdigest()


def _clock_bounds(rows: object) -> list[tuple[int, int]]:
    if not isinstance(rows, list) or len(rows) != 3:
        raise ValueError("missing clock probes")
    bounds = []
    for row in rows:
        if not isinstance(row, list) or len(row) != 2 or any(type(n) is not int for n in row) or row[0] > row[1]:
            raise ValueError("invalid clock bracket")
        bounds.append((row[0], row[1]))
    return bounds


def _read_arm(output: Path, pin: str) -> dict[str, Any]:
    if output.is_symlink():
        raise ValueError("aliased arm")
    raw = _payload(output / "report.json")
    witness = _payload(output / "clock.json")
    if _digest(output.name, raw, witness) != pin:
        raise ValueError("arm seal mismatch")
    report, clock = json.loads(raw), json.loads(witness)
    if report["run_id"] != output.name or clock["run_id"] != output.name:
        raise ValueError("wrong reserved arm")
    probes = _clock_bounds(clock["start_ns"]) + _clock_bounds(clock["end_ns"])
    offset, gap = Transfer.estimate(probes)
    if type(report["clock_offset"]) not in (float, int) or offset != report["clock_offset"]:
        raise ValueError("clock offset mismatch")
    report["clock_gap_ns"] = gap
    return report


def check_readout(root: Path) -> None:
    if root.resolve() != root:
        raise ValueError("noncanonical readout root")
    for base in (root, root.parent):
        for name in ("HOLD", "READOUT.HOLD", "launcher.HOLD"):
            if os.path.lexists(base / name):
                raise ValueError("timing readout HOLD")


@dataclass(frozen=True)
class Window:
    pairs: int
    stage: bool = False
    prefix: list[dict[str, Any]] | None = None


def compare(
    root: Path, pins: dict[str, str], *, token: str, pairs: int | Window, policies: tuple[str, str],
) -> dict[str, Any]:
    """Consume only the unread suffix after authenticating the saved prefix."""
    window = pairs if isinstance(pairs, Window) else Window(pairs)
    expected = arm_ids(token, window.pairs)
    if set(pins) != set(expected):
        raise ValueError("incomplete or extra arms")
    prefix = window.prefix or []
    if policies[0] == policies[1] or len(prefix) % 4 or [r["run_id"] for r in prefix] != expected[:len(prefix)]:
        raise ValueError("wrong stage order or policies")
    reports = []
    for name in expected[len(prefix):]:
        check_readout(root)
        reports.append(_read_arm(root / name, pins[name]))
    check_readout(root)
    busy = import_module("c2_busy")
    reports = prefix + busy.reduce_reports(reports, baseline=policies[0], candidate=policies[1])
    result = busy.score_blocks(reports)
    if window.stage:
        return {"blocks": reports, "tails": result["tails"], "action": stage_action(reports, result)}
    result["clock_gap_ns"] = {r["run_id"]: r["clock_gap_ns"] for r in reports}
    return result


def stage_action(blocks: list[dict[str, Any]], result: dict[str, Any]) -> str:
    for phase in ("declare", "play", "bury"):
        for counts in result[phase + "_counts"].values():
            if counts["complete"] != sum(counts.values()):
                return "INVALID"
    mid = [block["samples"]["mid"] for block in blocks if block["pooled"]]
    if len(mid) != 6 or len(blocks) != 12:
        raise ValueError("wrong stage size")
    n = sum(map(len, mid))
    slow = [sum(t > 0.150 for t in arm) for arm in mid]
    if (n >= 100 and min(map(len, mid)) >= 10 and 20 * sum(slow) >= n
            and all(100 * count > len(arm) for count, arm in zip(slow, mid, strict=True))):
        return "FUTILITY"
    return "CONTINUE"


if __name__ == "__main__":
    (identity,) = sys.argv[1:]
    start(identity)
