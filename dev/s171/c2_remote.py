"""Machine-bound connection for the isolated C2 timing guest."""

import json
import os
import shlex
import socket
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from http.client import HTTPConnection
from pathlib import Path
from uuid import uuid4

from c2_busy import timing_env
from c2_cli import READ_ERRORS, UPLOAD_SECONDS, FlyCLI, elapsed, retry_read
from c2_fly import Plan, Session
from c2_image import R57
from c2_transfer import ROOT, Transfer, directory
from shengji import releases

PYTHON = "/app/server/.venv/bin/python"
GUEST = "/app/dev/s171/c2_transfer.py"


def arm_inputs(models: Path) -> tuple[dict[Path, str], tuple[str, str]]:
    raw = (Path(__file__).resolve().parents[2] / "server/releases/r57.json").read_bytes()
    if sha256(raw).hexdigest() != R57:
        raise ValueError("wrong guest manifest")
    manifest = json.loads(raw)
    # FlyCLI runs SFTP in an isolated directory, so anchor inputs before validation.
    paths = releases.package_paths(manifest, models.resolve())
    if paths.keys() != manifest["packages"].keys() or any(Path(path).is_symlink() for path in paths.values()):
        raise ValueError("incomplete or linked R57 packages")
    env = releases.local_env(manifest, paths)
    pins = {Path(path): manifest["packages"][name]["sha256"] for name, path in paths.items()}
    pooled = timing_env(env, pooled=True)
    policies = env["SHENGJI_BOT"], pooled["SHENGJI_BOT"]
    if policies[0] == policies[1]:
        raise ValueError("indistinguishable policy names")
    return pins, policies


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


@dataclass(frozen=True)
class TimingStage:
    """Build independent review and dispatch links without claiming the run root."""

    plan: Plan
    root: Path
    models: Path
    binary: Path
    cli_pin: str
    archive: Path
    guest_revision: str
    controller_revision: str

    def bind(self, directory: Path) -> "PrivateLink":
        repo = Path(__file__).resolve().parents[2]
        if directory.resolve() == self.root.resolve():
            raise ValueError("CLI directory would claim timing root")
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, timeout=10, text=True).strip()
        if head != self.controller_revision or subprocess.check_output(
            ["git", "status", "--porcelain", "--untracked-files=all"], cwd=repo, timeout=30
        ):
            raise ValueError("expected clean pinned timing controller")
        cli = FlyCLI.bind(self.binary, directory, "shengji-c2-load-" + self.plan.token, pin=self.cli_pin)
        guest = (self.archive.resolve(strict=True), self.guest_revision)
        return PrivateLink(Session(self.plan, self.root, cli, guest=guest), self.models)

    def freeze(self, directory: Path, packet: Path) -> tuple[Path, str]:
        """Write the reservation outside the one-shot root without executing the CLI."""
        if packet.resolve() == self.root.resolve():
            raise ValueError("packet would claim timing root")
        link = self.bind(directory)
        link.session.check_inputs()
        raw = link.session.proposal(link.policies)
        with packet.open("xb") as stream:
            stream.write(raw)
        return packet, sha256(raw).hexdigest()


class PrivateLink:
    def __init__(self, session: Session, models: Path, policies: tuple[str, str] | None = None) -> None:
        self.session = session
        self.pins, self.policies = arm_inputs(models)
        if policies is not None and policies != self.policies:
            raise ValueError("reserved policy order differs from R57 and pooled UDV")
        self.uploaded = False
        self.end = 0.0

    def measure(self, *, reservation: tuple[Path, str] | None = None) -> str:
        return self.session.measure(self.connect, self.policies, prepare=self.upload, reservation=reservation)

    def run(self, *args: str, limit: float = 60) -> str:
        timeout = min(limit, self.session.arm_remaining(self.end))
        result = self.session.transport(
            "ssh", *args, "-a", self.session.app, "--machine", self.session.machine, timeout=timeout
        )
        self.session.arm_remaining(self.end)
        return result

    def command(self, *args: str) -> str:
        return self.run("console", "-C", shlex.join(args))

    def read_end(self, *args: str) -> str:
        return retry_read("guest end.json", lambda: self.command(*args))

    def get(self, source: Path, target: Path) -> None:
        def fetch() -> None:
            if os.path.lexists(target):
                raise ValueError("repeated local transfer")
            try:
                self.run("sftp", "get", str(source), str(target))
            except READ_ERRORS:
                if os.path.lexists(target):
                    target.rename(target.with_name(f".{target.name}.partial-{uuid4().hex}"))
                raise

        retry_read("guest log fetch", fetch)

    def upload(self) -> None:
        if self.uploaded or not self.session.machine:
            raise ValueError("expected a provisioned machine and a fresh upload")
        self.end = elapsed() + UPLOAD_SECONDS
        if self.session.inventory("ips", deadline=self.end):
            raise ValueError("unexpected public IP")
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
            self.run("sftp", "put", str(path), remote, "--mode", "0600", limit=UPLOAD_SECONDS)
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
        deadline = min(self.end, elapsed() + 45)
        policy = self.policies[int(name.startswith("pooled-"))]
        while elapsed() < deadline:
            self.session.remaining()
            if proxy.poll() is not None:
                raise RuntimeError("private proxy exited")
            try:
                check_health(port, policy)
            except OSError:
                time.sleep(0.25)
                continue
            return Transfer(name, self.command, self.get, url=f"http://127.0.0.1:{port}", read_end=self.read_end)
        raise TimeoutError("guest startup deadline")

    @contextmanager
    def connect(self, machine: str, name: str, timeout: float) -> Iterator[Transfer]:
        self.end = elapsed() + timeout
        if not machine or machine != self.session.machine or self.session.inventory("ips", deadline=self.end):
            raise ValueError("wrong machine or public IP")
        directory(name)
        if not self.uploaded:
            raise ValueError("missing verified package upload")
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
