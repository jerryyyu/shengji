"""Keep the private proxy and teardown in the parent while bounding the arm client."""

import asyncio
import multiprocessing
import os
import signal
from collections.abc import Callable
from contextlib import redirect_stdout
from multiprocessing.connection import Connection
from pathlib import Path

from c2_cli import elapsed
from c2_transfer import Transfer


def _cancel(*_args: object) -> None:
    # Unwind any subprocess.run so it can reap the CLI it started.
    raise SystemExit(124)


def _client(guest: Transfer, root: Path, policy: str, *, writer: Connection) -> None:
    signal.signal(signal.SIGTERM, _cancel)
    # The benchmark prints unsealed percentiles even on refusal. Only the seal goes to the parent.
    with writer, open(os.devnull, "w") as sink, redirect_stdout(sink):
        pin = asyncio.run(guest.collect(root, policy))
        writer.send_bytes(pin.encode("ascii"))


def check_launch_hold(root: Path) -> None:
    for folder in (root, root.parent):
        for marker in ("HOLD", "launcher.HOLD"):
            if os.path.lexists(folder / marker):
                raise RuntimeError(f"timing arm blocked by {marker}")


def check(root: Path, deadline: float, poll: Callable[[], float] | None) -> float:
    if poll is not None:
        poll()
    check_launch_hold(root)
    left = deadline - elapsed()
    if left <= 0:
        raise TimeoutError("arm deadline")
    return left


def guarded(
    guest: Transfer, root: Path, policy: str, *, deadline: float, poll: Callable[[], float] | None = None
) -> str:
    check(root, deadline, poll)
    ctx = multiprocessing.get_context("spawn")
    reader, writer = ctx.Pipe(duplex=False)
    with reader, writer:
        child = ctx.Process(target=_client, args=(guest, root, policy), kwargs={"writer": writer})
        child.start()
        writer.close()
        try:
            while child.is_alive():
                child.join(min(0.25, check(root, deadline, poll)))
            check(root, deadline, poll)
            if child.exitcode != 0 or not reader.poll():
                raise RuntimeError(f"arm client stopped without success ({child.exitcode})")
            return reader.recv_bytes(64).decode("ascii")
        finally:
            if child.is_alive():
                child.terminate()
                child.join(5)
            if child.is_alive():
                child.kill()
                child.join(5)
            child.close()
