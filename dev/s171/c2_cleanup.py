"""Independent deadline for the verified temporary machine, even if its controller exits."""

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from c2_cli import FlyCLI, elapsed


def _write(path: Path, **fields: object) -> None:
    with path.open("x") as stream:
        json.dump(fields, stream)


def _watch(cli: FlyCLI, root: Path, machine: str, *, deadline: float) -> None:
    if not re.fullmatch("shengji-c2-load-[a-z0-9]{8,16}", cli.app) or not re.fullmatch("[a-f0-9]{10,24}", machine):
        raise ValueError("invalid cleanup target")
    if root.resolve() != root:
        raise ValueError("noncanonical cleanup root")
    _write(root / "cleanup-ready.json", pid=os.getpid(), app=cli.app, machine=machine, deadline=deadline)
    while True:
        if (root / "teardown.json").is_file():
            try:
                proof = json.loads((root / "teardown.json").read_bytes())
            except json.JSONDecodeError:
                proof = {}
            if isinstance(proof, dict) and proof.get("absent") == cli.app:
                return
        left = deadline - elapsed()
        if left <= 0:
            break
        time.sleep(min(5, left))
    _destroy_verified(cli, machine)
    _write(root / "cleanup-ended.json", absent_machine=machine)


def _destroy_verified(cli: FlyCLI, machine: str) -> None:
    # Never target a replacement machine or a reused application name alone.
    args = ("machine", "list", "-a", cli.app, "--json")
    rows = json.loads(cli(*args, timeout=15))
    if not isinstance(rows, list):
        raise ValueError("unknown machine inventory")
    targets = [row for row in rows if row["id"] == machine]
    if targets:
        if len(targets) != 1 or targets[0]["name"] != cli.app:
            raise ValueError("unexpected machine identity")
        cli("machine", "destroy", machine, "--force", "-a", cli.app, timeout=30)
        rows = json.loads(cli(*args, timeout=15))
        if not isinstance(rows, list) or any(row["id"] == machine for row in rows):
            raise RuntimeError("guest disappearance unconfirmed")


def arm_cleanup(cli: FlyCLI, root: Path, machine: str, *, deadline: float) -> None:
    """Require a live detached watcher before the first measured arm."""
    payload = json.dumps([str(cli.binary), str(cli.directory), cli.app, cli.identity, str(root), machine, deadline])
    with (root / "cleanup.log").open("xb") as log:
        child = subprocess.Popen(
            [sys.executable, "-E", "-s", "-B", str(Path(__file__).resolve()), payload],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    stop = time.monotonic() + 10
    ready = root / "cleanup-ready.json"
    while child.poll() is None and time.monotonic() < stop:
        if ready.is_file():
            try:
                row = json.loads(ready.read_bytes())
            except json.JSONDecodeError:
                continue
            if row == {"pid": child.pid, "app": cli.app, "machine": machine, "deadline": deadline}:
                return
            break
        time.sleep(0.05)
    raise RuntimeError("independent cleanup not armed")


if __name__ == "__main__":
    binary, directory, app, identity, root, machine, deadline = json.loads(sys.argv[1])
    _watch(FlyCLI(Path(binary), Path(directory), app, tuple(identity)), Path(root), machine, deadline=deadline)
