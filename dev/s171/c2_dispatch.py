"""One-shot Mini supervisor for the isolated IAD timing app."""

import json
import os
import re
import socket
import subprocess
import sys
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from c2_cli import FlyCLI, elapsed
from c2_fly import Plan
from c2_remote import TimingStage
from c2_transfer import _payload, check_readout
import scripts
import shengji
from scripts import ladder_capacity_bench

NAME = "codex-s217-fly-v2"
BASE = Path.home() / "fleet" / NAME
QUEUE = Path.home() / ".claude/jobs/68f9c8bd/tmp/fl-pilot/tools/fleet_queue.json"
SCRIPT = Path(__file__).resolve()
DOCKER = Path("/usr/local/bin/docker").resolve()
SOCKET = Path.home() / ".docker/run/docker.sock"


def target(app: str, image: str) -> tuple[str, str]:
    repo, _, digest = image.partition("@")
    if (
        not re.fullmatch("shengji-c2-load-[a-z0-9]{8,16}", app)
        or repo != "registry.fly.io/" + app
        or not re.fullmatch("sha256:[0-9a-f]{64}", digest)
    ):
        raise ValueError("timing registry mismatch")
    return repo + ":guest-" + digest[7:], digest


def docker_identity() -> str:
    with DOCKER.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def local_image(tag: str, digest: str, pin: str) -> None:
    if docker_identity() != pin or not SOCKET.is_socket():
        raise ValueError("wrong Docker executable or socket")
    result = subprocess.check_output(
        [str(DOCKER), "image", "inspect", tag, "--format", "{{json .Descriptor}}"],
        env={"HOME": str(Path.home()), "DOCKER_HOST": "unix://" + str(SOCKET)},
        timeout=15,
    )
    descriptor = json.loads(result)
    if descriptor["digest"] != digest or descriptor["mediaType"] != "application/vnd.oci.image.manifest.v1+json":
        raise ValueError("wrong local guest manifest")


def publish(cli: FlyCLI, image: str, pin: str, *, root: Path) -> None:
    """Only the freshly created timing app may receive this preloaded single-platform tag."""
    tag, digest = target(cli.app, image)
    check_readout(root)
    local_image(tag, digest, pin)
    # Reuse the CLI identity and working-directory checks without passing through ambient app settings.
    cli.check_identity()
    with TemporaryDirectory(dir=cli.directory) as conf:
        # A nonempty auth map keeps Docker from selecting the user's default credential store.
        config = Path(conf) / "config.json"
        config.write_text('{"auths":{"registry.fly.io":{}}}')
        env = {
            "HOME": str(Path.home()),
            "PATH": f"{DOCKER.parent}:/usr/bin:/bin",
            "DOCKER_CONFIG": conf,
            "DOCKER_HOST": "unix://" + str(SOCKET),
            "CI": "1",
        }
        subprocess.run(
            [str(cli.binary), "auth", "docker"], env=env, cwd=cli.directory, check=True, timeout=45,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        check_readout(root)
        output = subprocess.check_output(
            [str(DOCKER), "image", "push", "--platform", "linux/amd64", tag],
            env=env, cwd=cli.directory, timeout=240, stdin=subprocess.DEVNULL, text=True,
        )
        if re.findall(r"digest: (sha256:[a-f0-9]{64})", output) != [digest]:
            raise ValueError("unconfirmed registry digest")


def admission(base: Path, queue: Path, token: str) -> None:
    if socket.gethostname() != "Jerrys-Mac-mini.local" or base != BASE or base.resolve() != base:
        raise ValueError("wrong timing host or directory")
    check_readout(base / "run")
    if os.path.lexists(base / "run") or os.path.lexists(base / "supervisor.HOLD"):
        raise ValueError("timing run occupied or held")
    if any(os.path.lexists(base.parent / name) for name in ("codex_s217.HOLD", "claude_screen.HOLD", ".claude-host.lock")):
        raise ValueError("host busy or held")
    if _payload(base / "launcher.RELEASE").decode().split()[0] != token:
        raise ValueError("wrong RELEASE")
    hosts = json.loads(_payload(queue))["hosts"]
    rows = hosts.get("fly", [])
    expected = {"id": NAME, "state": "released", "sha": token, "kind": "benchmark", "launcher": str(SCRIPT)}
    if not rows or rows[0].get("blocked_on") or rows[0].get("filler"):
        raise ValueError("timing queue unavailable")
    if (
        any(rows[0].get(k) != v for k, v in expected.items())
        or any(r["state"] == "running" for r in rows)
        or any(r["id"] == NAME or r.get("sha") == token for r in rows[1:])
    ):
        raise ValueError("timing queue unavailable")


def check_imports() -> None:

    server = SCRIPT.parents[2] / "server"
    for package in (scripts, shengji):
        if {Path(path).resolve() for path in package.__path__} != {server / package.__name__}:
            raise ValueError("foreign timing package: " + package.__name__)
    if Path(ladder_capacity_bench.__file__).resolve() != server / "scripts/ladder_capacity_bench.py":
        raise ValueError("foreign timing benchmark")


def main(action: str) -> None:
    check_imports()
    os.umask(0o077)
    raw = _payload(BASE / "inputs.json")
    cfg = json.loads(raw)
    stage = TimingStage(
        Plan(cfg["token"], cfg["image"]), BASE / "run", BASE / "models", Path(cfg["cli"]), cfg["cli_sha256"],
        Path(cfg["archive"]), cfg["guest_revision"], cfg["controller_revision"],
    )
    tag, digest = target("shengji-c2-load-" + stage.plan.token, stage.plan.image)
    pin = cfg["docker_sha256"]
    local_image(tag, digest, pin)
    packet = BASE / "reservation.json"
    if action == "freeze":
        stage.freeze(BASE / "review-cli", packet)
    seal = sha256(_payload(packet)).hexdigest()
    token = sha256(raw + bytes.fromhex(seal) + SCRIPT.read_bytes()).hexdigest()
    print(token, seal, flush=True)
    if action == "freeze":
        return
    if action != "execute":
        raise ValueError("unknown timing action")
    admission(BASE, QUEUE, token)
    (BASE / "attempt").mkdir()
    with (BASE / "supervisor.log").open("xb") as log:
        os.dup2(log.fileno(), 1)
        os.dup2(log.fileno(), 2)
    link = stage.bind(BASE / "dispatch-cli")
    session = link.session
    session.publisher = lambda: publish(session.transport, stage.plan.image, pin, root=stage.root)
    admission(BASE, QUEUE, token)
    print("LANE START", token, elapsed(), flush=True)
    terminal = link.measure(reservation=(packet, seal))
    check_readout(stage.root)
    print("LANE DONE", terminal, flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
