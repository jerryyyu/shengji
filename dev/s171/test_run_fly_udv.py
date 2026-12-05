"""Exercise the Fly wrapper with a local guest process and real admission guards."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(params=("async", "student", "joint"))
def guest(tmp_path, request):
    directory = tmp_path.resolve() / "guest"
    app = tmp_path.resolve() / "app"
    tools = app / "server/.venv/bin"
    tools.mkdir(parents=True)
    meminfo = tmp_path.resolve() / "meminfo"
    meminfo.write_text("MemAvailable: 900000 kB\n")
    (app / "runtime").write_text("fixture\n")

    runner = "dev/s171/run_fly_udv.sh"
    policy = "dev/s171/fly_declare_admission.py"
    library = "server/scripts/lanes/lane_lib.sh"
    producer = "dev/s171/rt5_udv_guest.py"
    launcher = (ROOT / runner).read_text().replace("/tmp/shengji-udv", str(directory))
    launcher = launcher.replace("/app", str(app)).replace("/proc/meminfo", str(meminfo))
    files = {runner: launcher, policy: (ROOT / policy).read_text(), library: (ROOT / library).read_text(),
             producer: '''from pathlib import Path
import sys
assert sys.argv[sys.argv.index("--window") + 1] == "fixture-window"
assert ("--async-deal" in sys.argv) != ("--student-report" in sys.argv)
assert ("--joint-artifacts" in sys.argv) == Path("joint-declare-head.json").is_file()
if "--joint-artifacts" in sys.argv:
    paths = sys.argv[sys.argv.index("--joint-artifacts") + 1:]
    assert [Path(path).read_text() for path in paths] == ["package", "head"]
Path("tape.jsonl").write_text("fixture record\\n")
Path("receipt.json").write_text("fixture receipt\\n")
''',
             "image-source.sha256": sha256((app / "runtime").read_bytes()).hexdigest() + "  runtime\n"}
    mode = "student" if request.param == "joint" else request.param
    if mode == "student":
        files["student-report.json"] = "{}"
    if request.param == "joint":
        files.update({"dev/bd_declare_speed/joint_candidate.py": "fixture",
                      "models/joint-declare.npz": "package", "joint-declare-head.json": "head"})
    for path, content in files.items():
        destination = directory / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(content)
    (tools / "python").symlink_to(sys.executable)
    (directory / "SHA256SUMS").write_text("".join(
        f"{sha256((directory / path).read_bytes()).hexdigest()}  {path}\n" for path in files))
    bundle = directory / "bundle.tgz"
    with tarfile.open(bundle, "w:gz") as out:
        out.add(directory / "SHA256SUMS", arcname="SHA256SUMS")

    machine = "0012"
    image = "sha256:" + "a" * 64
    inventory = [{"id": machine, "state": "started", "region": "ewr", "image_ref": {"digest": image},
                  "config": {"guest": {"cpu_kind": "performance", "cpus": 1, "memory_mb": 2048},
                             "auto_destroy": True, "restart": {"policy": "no"},
                             "init": {"cmd": ["/bin/sleep", "3600"]}}}]
    inventory_path = directory / "inventory.json"
    if mode == "student":
        peer = dict(inventory[0], id="0013")
        inventory = dict(schema="udv-student-wave-v1", owned_ids=[machine, peer["id"]],
                         machines=[*inventory, peer])
    inventory_path.write_text(json.dumps(inventory))
    bundle_sha = sha256(bundle.read_bytes()).hexdigest()
    inventory_sha = sha256(inventory_path.read_bytes()).hexdigest()
    identity = sha256((sha256((directory / runner).read_bytes()).hexdigest()
                       + "  run_fly_udv.sh\n").encode()).hexdigest()
    args = [bundle_sha, image, inventory_sha, "fixture-window", "5", "0", "1", mode]
    release = " ".join([identity, bundle_sha, image, inventory_sha, machine, *args[3:]])
    env = {**os.environ, "FLY_MACHINE_ID": machine, "FLY_APP_NAME": "shengji-s171-timing"}
    return directory, ["bash", str(directory / runner), *args], env, release


def test_supervisor_requires_exact_release_and_publishes_the_receipt_digest(guest):
    directory, command, env, release = guest
    marker = directory / "launcher.RELEASE"
    marker.write_text(release.replace("fixture-window", "wrong-window") + "\n")
    refused = subprocess.run(command, env=env, capture_output=True, text=True)
    assert refused.returncode == 6, refused
    assert not (directory / "tape.jsonl").exists()
    assert not (directory / "producer.done").exists()

    marker.write_text(release + "\n")
    subprocess.run(command, env=env, check=True, capture_output=True)
    digest = sha256((directory / "receipt.json").read_bytes()).hexdigest()
    terminal = f"{release} {digest} rc=0\n"
    assert (directory / "producer.done").read_text() == terminal
    again = subprocess.run(command, env=env)
    assert again.returncode == 6
    assert (directory / "producer.done").read_text() == terminal
