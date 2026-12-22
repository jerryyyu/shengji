"""Run the reviewed CLI outside the repository so no production app config is discovered."""

import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path
from typing import BinaryIO

UPLOAD_SECONDS = 240
READ_ATTEMPTS = 3
READ_DELAY_SECONDS = 3
READ_ERRORS = (subprocess.CalledProcessError, subprocess.TimeoutExpired)


def elapsed() -> float:
    """Use a clock shared by the controller and watchdog that includes suspend."""
    if sys.platform == "darwin":
        return time.clock_gettime(time.CLOCK_MONOTONIC_RAW)
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def retry_read[T](operation: str, read: Callable[[], T]) -> T:
    for attempt in range(1, READ_ATTEMPTS + 1):
        label = f"Fly {operation} attempt {attempt}/{READ_ATTEMPTS}"
        try:
            value = read()
        except READ_ERRORS as error:
            print(f"{label}: {type(error).__name__}", file=sys.stderr, flush=True)
            if attempt == READ_ATTEMPTS:
                raise
            time.sleep(READ_DELAY_SECONDS)
        else:
            print(f"{label}: success", file=sys.stderr, flush=True)
            return value
    raise AssertionError("unreachable retry limit")


@dataclass(frozen=True)
class FlyCLI:
    binary: Path
    directory: Path
    app: str
    identity: tuple[int, int, int, int]

    pin: str = ""

    @classmethod
    def bind(cls, binary: Path, directory: Path, app: str, *, pin: str) -> "FlyCLI":
        if not re.fullmatch("shengji-c2-load-[a-z0-9]{8,16}", app):
            raise ValueError("not an isolated app")
        binary = binary.resolve(strict=True)
        identity = _identity(binary)
        with binary.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != pin or _identity(binary) != identity:
                raise ValueError("wrong CLI identity")
        directory.mkdir(mode=0o700)
        return cls(binary, directory.resolve(), app, identity, pin)

    def check_identity(self) -> None:
        if _identity(self.binary) != self.identity or self.directory.resolve() != self.directory:
            raise RuntimeError("CLI or directory changed")
        if os.path.lexists(self.directory / "fly.toml"):
            raise RuntimeError("unexpected app config")

    def _command(self, args: tuple[str, ...]) -> list[str]:
        self.check_identity()
        if args[:1] == ("apps",):
            if args not in (
                ("apps", "list", "--org", "personal", "--json"),
                ("apps", "create", self.app, "--org", "personal"),
                ("apps", "destroy", self.app, "--yes"),
            ):
                raise ValueError("wrong app operation")
        elif args != ("platform", "regions", "--json"):
            targets = [args[i + 1] for i, arg in enumerate(args[:-1]) if arg in ("-a", "--app")]
            if targets != [self.app]:
                raise ValueError("wrong CLI target")
        return [str(self.binary), *args]

    def __call__(self, *args: str, timeout: float) -> str:
        upload = (
            len(args) == 11
            and args[:3] == ("ssh", "sftp", "put")
            and args[5:10] == ("--mode", "0600", "-a", self.app, "--machine")
            and re.fullmatch("[a-f0-9]{10,24}", args[10])
        )
        if not 0 < timeout <= (UPLOAD_SECONDS if upload else 60) or args[:1] == ("proxy",):
            raise ValueError("invalid bounded command")
        result = subprocess.run(
            self._command(args),
            cwd=self.directory,
            env=_env(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=True,
        )
        return result.stdout

    def proxy(self, args: list[str], log: BinaryIO) -> subprocess.Popen:
        if args[:1] != ["proxy"] or args[3:5] != ["--bind-addr", "127.0.0.1"]:
            raise ValueError("expected loopback proxy")
        return subprocess.Popen(
            self._command(tuple(args)),
            cwd=self.directory,
            env=_env(),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
        )


def _identity(path: Path) -> tuple[int, int, int, int]:
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_ctime_ns


def _env() -> dict[str, str]:
    return {"HOME": os.environ["HOME"], "PATH": "/usr/bin:/bin", "NO_COLOR": "1", "CI": "1"}
