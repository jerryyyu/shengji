"""Machine-bound connection for the isolated C2 timing guest."""

import json
import os
import shlex
import socket
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
from http.client import HTTPConnection
from pathlib import Path

from c2_fly import Session
from c2_image import R57
from c2_transfer import ROOT, Transfer, directory

PYTHON = "/app/server/.venv/bin/python"
GUEST = "/app/dev/s171/c2_transfer.py"


def packages(models: Path) -> dict[Path, str]:
    raw = (Path(__file__).resolve().parents[2] / "server/releases/r57.json").read_bytes()
    if sha256(raw).hexdigest() != R57:
        raise ValueError("wrong guest manifest")
    pins = {models / item["basename"]: item["sha256"] for item in json.loads(raw)["packages"].values()}
    for path, pin in pins.items():
        if path.is_symlink() or not path.is_file() or sha256(path.read_bytes()).hexdigest() != pin:
            raise ValueError("wrong local model")
    return pins


def check_health(port: int, policy: str) -> None:
    http = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        http.request("GET", "/healthz")
        response = http.getresponse()
        if response.status != 200:
            raise ValueError("unexpected guest status")
        info = json.loads(response.read())
    finally:
        http.close()
    if info["ok"] is not True or info["fast"] is not True or info["rooms"] != 0:
        raise ValueError("guest not clean and native")
    if info["bot"] != policy or info["ladder"]["enabled"] is not False:
        raise ValueError("unexpected guest policy or ladder")


class PrivateLink:
    def __init__(self, session: Session, models: Path, policies: tuple[str, str]) -> None:
        self.session = session
        self.pins = packages(models)
        self.policies = policies
        self.uploaded = False
        self.end = 0.0

    def measure(self) -> str:
        return self.session.measure(self.connect, self.policies)

    def run(self, *args: str) -> str:
        timeout = min(60, self.end - time.monotonic(), self.session.remaining())
        if timeout <= 0:
            raise TimeoutError("arm deadline")
        return self.session.transport(
            "ssh", *args, "-a", self.session.app, "--machine", self.session.machine, timeout=timeout
        )

    def command(self, *args: str) -> str:
        return self.run("console", "-C", shlex.join(args))

    def get(self, source: Path, target: Path) -> None:
        if os.path.lexists(target):
            raise ValueError("repeated local transfer")
        self.run("sftp", "get", str(source), str(target))

    def upload(self) -> None:
        identity = self.command("printenv", "FLY_APP_NAME", "FLY_MACHINE_ID")
        if identity.splitlines() != [self.session.app, self.session.machine]:
            raise ValueError("wrong upload destination")
        # The same model manifest can accompany different timing instrumentation.
        repo = Path(__file__).resolve().parents[2]
        expected = {"/app/server/releases/r57.json": R57}
        for source in (
            "dev/s171/c2_busy.py",
            "dev/s171/c2_pace.py",
            "dev/s171/c2_transfer.py",
            "server/shengji/api/server.py",
            "server/shengji/eval/served_config.py",
            "server/shengji/train/policy_value_search.py",
            "server/shengji/train/pv_exact_follow.py",
            "server/shengji/train/pv_search_policy.py",
            "server/shengji/train/optional_stage.py",
        ):
            expected["/app/" + source] = sha256((repo / source).read_bytes()).hexdigest()
        lines = self.command("sha256sum", *expected).splitlines()
        if [line.split() for line in lines] != [[pin, path] for path, pin in expected.items()]:
            raise ValueError("wrong guest source or release manifest")
        self.command("mkdir", "-m", "700", str(ROOT))
        self.command("mkdir", "-m", "700", str(ROOT / "models"))
        for path, pin in self.pins.items():
            remote = str(ROOT / "models" / path.name)
            self.run("sftp", "put", str(path), remote, "--mode", "0600")
            if self.command("sha256sum", remote).split() != [pin, remote]:
                raise ValueError("wrong transferred package")
        self.uploaded = True

    def start(self, name: str) -> None:
        directory(name)
        # Only the supervisor is detached. Its watchdog bounds an abandoned guest.
        script = (
            'set -eu; test "$FLY_MACHINE_ID" = "$1"; test "$FLY_APP_NAME" = "$2"; '
            'test ! -e "$3/$4"; nohup "$5" "$6" "$4" >"$3/$4.out" 2>&1 </dev/null &'
        )
        self.command(
            "/bin/sh", "-c", script, "sh", self.session.machine, self.session.app, str(ROOT), name, PYTHON, GUEST
        )

    def wait_ready(self, proxy: subprocess.Popen, name: str, port: int) -> Transfer:
        deadline = min(self.end, time.monotonic() + 45)
        policy = self.policies[int(name.startswith("pooled-"))]
        while time.monotonic() < deadline:
            self.session.remaining()
            if proxy.poll() is not None:
                raise RuntimeError("private proxy exited")
            try:
                check_health(port, policy)
            except OSError:
                time.sleep(0.25)
                continue
            return Transfer(name, self.command, self.get, url=f"http://127.0.0.1:{port}")
        raise TimeoutError("guest startup deadline")

    @contextmanager
    def connect(self, machine: str, name: str, timeout: float) -> Iterator[Transfer]:
        self.end = time.monotonic() + timeout
        if not machine or machine != self.session.machine or self.session.inventory("ips"):
            raise ValueError("wrong machine or public IP")
        directory(name)
        if not self.uploaded:
            self.upload()
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        app = self.session.app
        args = ["proxy", f"{port}:8080", f"{machine}.vm.{app}.internal", "--bind-addr", "127.0.0.1", "-a", app]
        with (self.session.root / f"{name}.proxy").open("xb") as log:
            proxy = self.session.transport.proxy(args, log)
            try:
                self.start(name)
                yield self.wait_ready(proxy, name, port)
                if proxy.poll() is not None:
                    raise RuntimeError("private proxy lost")
            finally:
                stop_proxy(proxy)


def stop_proxy(proxy: subprocess.Popen) -> None:
    if proxy.poll() is not None:
        return
    proxy.terminate()
    try:
        proxy.wait(5)
    except subprocess.TimeoutExpired:
        proxy.kill()
        proxy.wait(5)
