"""Run the reviewed CLI outside the repository so no production app config is discovered."""

import os
import re
import subprocess
from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path
from typing import BinaryIO


@dataclass(frozen=True)
class FlyCLI:
    binary: Path
    directory: Path
    app: str
    identity: tuple[int, int, int, int]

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
        return cls(binary, directory.resolve(), app, identity)

    def _command(self, args: tuple[str, ...]) -> list[str]:
        if _identity(self.binary) != self.identity or self.directory.resolve() != self.directory:
            raise RuntimeError("CLI or directory changed")
        if os.path.lexists(self.directory / "fly.toml"):
            raise RuntimeError("unexpected app config")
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
        if not 0 < timeout <= 60 or args[:1] == ("proxy",):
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
