"""Bind each measured deal to physical host load and the admitted load workers."""
import hashlib
import math
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

LEGACY_SCHEMA = "s179-host-load-v1"
SCHEMA = "s179-host-load-v2"
WORKER_COUNT = 4
WORKER_COMMAND = "/usr/bin/yes"
_TOKEN = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
_CPU_TIME = re.compile(r"(?:(\d+)-)?(?:(\d+):)?(\d+):(\d+)(?:\.(\d{1,2}))?")
_HEX = re.compile(r"[0-9a-f]{64}")


def _boot_id():
    if sys.platform == "darwin":
        return subprocess.check_output(["/usr/sbin/sysctl", "-n", "kern.bootsessionuuid"], text=True).strip()
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def describe(host, arm, pids, token):
    actual = socket.gethostname()
    if actual != host:
        raise ValueError(f"expected load host {host}, found {actual}")
    cpus = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.sysconf("SC_NPROCESSORS_ONLN")
    scope = dict(schema=SCHEMA, host=actual, boot=_boot_id(), cpus=cpus, uid=os.getuid(),
                 worker_pids=sorted(pids), worker_token=token)
    check_scope(scope, host, arm)
    return scope


def check_scope(scope, host, arm):
    if (not isinstance(scope, dict) or scope.get("schema") not in (LEGACY_SCHEMA, SCHEMA) or scope.get("host") != host
            or not isinstance(scope.get("boot"), str) or not scope["boot"]
            or type(scope.get("cpus")) is not int or scope["cpus"] < 1
            or type(scope.get("uid")) is not int or scope["uid"] < 0):
        raise ValueError("missing or wrong host load scope")
    pids, token = scope.get("worker_pids"), scope.get("worker_token")
    if (not isinstance(pids, list) or any(type(pid) is not int or pid < 1 for pid in pids)
            or sorted(set(pids)) != pids):
        raise ValueError("load worker PIDs must be sorted, distinct and positive")
    if arm == "idle":
        if pids or token is not None:
            raise ValueError("the idle capture cannot name load workers")
    else:
        if arm != "loaded" or not isinstance(token, str) or not _TOKEN.fullmatch(token):
            raise ValueError("loaded capture needs a valid worker token")
        if scope["schema"] == SCHEMA and len(pids) != WORKER_COUNT:
            raise ValueError(f"loaded capture needs exactly {WORKER_COUNT} load workers")
        if scope["schema"] == LEGACY_SCHEMA and len(pids) <= scope["cpus"]:
            raise ValueError("legacy capture needs more load workers than available CPUs")


def _centiseconds(value):
    match = _CPU_TIME.fullmatch(value)
    if not match:
        raise ValueError("ps returned an invalid CPU time")
    days, hours, minutes, seconds, fraction = match.groups()
    whole_seconds = 86400 * int(days or 0) + 3600 * int(hours or 0) + 60 * int(minutes) + int(seconds)
    return 100 * whole_seconds + int((fraction or "").ljust(2, "0"))


def _worker_rows(stdout, scope):
    rows = []
    for line in stdout.splitlines():
        pid, uid, state, weekday, month, day, instant, year, elapsed, command = line.split(maxsplit=9)
        args = command.split()
        if scope["schema"] == SCHEMA:
            command_matches = args == [WORKER_COMMAND, scope["worker_token"]]
        else:
            command_matches = scope["worker_token"] in args[1:]
        if int(uid) != scope["uid"] or not command_matches:
            raise ValueError(f"PID {pid} is outside the admitted load crew")
        rows.append(dict(pid=int(pid), started=f"{weekday} {month} {day} {instant} {year}",
                         command_sha256=hashlib.sha256(command.encode()).hexdigest(),
                         cpu_cs=_centiseconds(elapsed), runnable=state.startswith("R")))
    return sorted(rows, key=lambda row: row["pid"])


def sample(scope):
    pids = scope["worker_pids"]
    workers = []
    if pids:
        env = {**os.environ, "LC_ALL": "C"}
        stdout = subprocess.check_output(
            ["/bin/ps", "-ww", "-p", ",".join(map(str, pids)), "-o", "pid=,uid=,state=,lstart=,time=,command="],
            text=True, env=env,
        )
        workers = _worker_rows(stdout, scope)
    load1, load5, _ = os.getloadavg()
    return dict(monotonic_ns=time.monotonic_ns(), load1=load1, load5=load5, workers=workers)


def _check_sample(raw, scope, arm):
    if (not isinstance(raw, dict) or type(raw.get("monotonic_ns")) is not int or raw["monotonic_ns"] < 1
            or type(raw.get("load1")) not in (int, float) or not math.isfinite(raw["load1"]) or raw["load1"] < 0
            or not isinstance(raw.get("workers"), list)):
        raise ValueError("invalid host load sample")
    if scope["schema"] == SCHEMA:
        load5 = raw.get("load5")
        if type(load5) not in (int, float) or not math.isfinite(load5) or load5 < 0:
            raise ValueError("invalid five-minute host load sample")
    workers = raw["workers"]
    for row in workers:
        if (not isinstance(row, dict) or type(row.get("pid")) is not int
                or not isinstance(row.get("started"), str) or not row["started"]
                or not isinstance(row.get("command_sha256"), str) or not _HEX.fullmatch(row["command_sha256"])
                or type(row.get("cpu_cs")) is not int or row["cpu_cs"] < 0
                or type(row.get("runnable")) is not bool):
            raise ValueError("invalid host load worker sample")
    if [row["pid"] for row in workers] != scope["worker_pids"]:
        raise ValueError("a named worker is absent from the host load sample")
    cpus = scope["cpus"]
    if arm == "idle":
        if raw["load1"] >= cpus:
            raise ValueError("idle capture has no measured CPU headroom")
    elif scope["schema"] == SCHEMA:
        expected_command = f"{WORKER_COMMAND} {scope['worker_token']}"
        expected_digest = hashlib.sha256(expected_command.encode()).hexdigest()
        if any(row["command_sha256"] != expected_digest for row in workers):
            raise ValueError("a worker command differs from the admitted load crew")
        if not all(row["runnable"] for row in workers):
            raise ValueError("the four load workers were not all runnable")
    elif raw["load1"] < cpus or sum(row["runnable"] for row in workers) <= cpus:
        raise ValueError("legacy loaded capture did not sample CPU oversubscription")


def check_window(window, scope, arm, last=None):
    if not isinstance(window, dict) or set(window) != {"before", "after"}:
        raise ValueError("measured deal is missing its host load window")
    before, after = window["before"], window["after"]
    for raw in (before, after):
        _check_sample(raw, scope, arm)
    start, end = before["monotonic_ns"], after["monotonic_ns"]
    if end <= start or (last is not None and start <= last["monotonic_ns"]):
        raise ValueError("host load windows must be ordered and nonoverlapping")
    if arm == "loaded":
        for phase, baseline in ((after, before), (before, last)):
            if baseline is None:
                continue
            for a, b in zip(baseline["workers"], phase["workers"], strict=True):
                if (a["started"], a["command_sha256"]) != (b["started"], b["command_sha256"]):
                    raise ValueError("a named load worker changed identity")
                if b["cpu_cs"] < a["cpu_cs"] or (phase is after and b["cpu_cs"] == a["cpu_cs"]):
                    raise ValueError("a named load worker did not advance CPU time during the deal")
    return after
