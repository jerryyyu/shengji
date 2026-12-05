"""Exercise the real wave supervisor against an in-memory Fly boundary."""

from datetime import datetime, timezone
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import tarfile

import pytest

from fly_declare_admission import GUEST
import rt5_udv_fly_wave as supervisor


@pytest.fixture(params=("sftp", "image"))
def packet(tmp_path, request):
    root = tmp_path.resolve()
    head, image = "c" * 40, "sha256:" + "a" * 64
    bundle = root / "bundle.tgz"
    with tarfile.open(bundle, "w:gz") as archive:
        for name, raw in (("source-head", head.encode()), (supervisor.LAUNCHER, b"guest launcher")):
            member = tarfile.TarInfo(name)
            member.size = len(raw)
            archive.addfile(member, io.BytesIO(raw))
    plan = dict(app=supervisor.APP, mode="student", revision=head, bundle_sha256=supervisor.digest(bundle),
                seed0=5, window="fixture", expected_shards=[dict(start=i, count=10) for i in range(0, 100, 10)])
    if request.param == "image":
        head = "d" * 40
        plan.update(bundle_transport="image", supervisor_revision=head)
    preflight = root / "fly-preflight.json"
    preflight.write_text(json.dumps(plan))
    pin = supervisor.digest(preflight)
    capacity = supervisor.Wave(root, pin, image, 0, 1)
    parallel = supervisor.Wave(root, pin, image, 10, 8)
    return root, head, image, capacity, parallel


def test_wave_requires_exact_slots_and_release(packet, monkeypatch):
    root, head, image, capacity, parallel = packet
    with pytest.raises(ValueError, match="one capacity guest"):
        supervisor.wave_slots(capacity.plan, 0, 2)
    with pytest.raises(ValueError, match="slot layout"):
        supervisor.wave_slots(capacity.plan, 13, 1)
    with pytest.raises(ValueError, match="one capacity guest"):
        supervisor.wave_slots(capacity.plan, 10, 9)
    with pytest.raises(ValueError, match="canonical regular file"):
        capacity.guard()
    capacity.release.write_text(parallel.release_line)
    with pytest.raises(ValueError, match="RELEASE"):
        capacity.guard()
    capacity.release.write_text(capacity.release_line)
    capacity.guard()
    (root / "HOLD").touch()
    with pytest.raises(ValueError, match="HOLD"):
        capacity.guard()


@pytest.mark.parametrize("fault", [None, "dispatch", "bundle", "poll"])
def test_capacity_and_parallel_wave_use_exact_owned_inventory(packet, monkeypatch, fault):
    root, head, image, capacity, parallel = packet
    guests, files = {}, {}
    calls, launches = [], []
    polls = {}
    now = 1000
    created = datetime.fromtimestamp(now - 10, tz=timezone.utc).isoformat()
    monkeypatch.setattr(supervisor, "time", lambda: now)
    monkeypatch.setattr(supervisor, "sleep", lambda _: None)

    def fly(cmd, action, *args, **kwargs):
        if (cmd, action) == ("ips", "list"):
            return "[]"
        if (cmd, action) == ("machine", "run"):
            slot = int(args[args.index("--name") + 1].rsplit("-", 1)[-1])
            machine = f"{slot + 1:04x}"
            guests[machine] = dict(id=machine, created_at=created, state="started", region="ewr",
                                   image_ref=dict(digest=image), config=dict(guest=GUEST, auto_destroy=True,
                                   restart={"policy":"no"}, init={"cmd":["/bin/sleep","3600"]}))
            files[machine] = {}
            calls.append(("create", machine))
            return f"Machine ID: {machine}"
        assert (cmd, action) == ("machine", "destroy")
        calls.append(("destroy", args[0]))
        del guests[args[0]]

    def run(*args, **kwargs):
        if args[0] == "git":
            return head if args[-2:] == ("rev-parse", "HEAD") else ""
        assert args[0] == "gh"
        calls.append(("publish", len(guests)))
        return "unconfirmed" if fault == "dispatch" else "https://github.com/jerryyyu/shengji/issues/2202#issuecomment-1"

    def upload(machine, local, target, **kwargs):
        if target.endswith("/bundle.tgz"):
            calls.append(("upload-bundle", machine))
        files[machine][target] = b"altered" if fault == "bundle" and target.endswith("/bundle.tgz") else local.read_bytes()

    def download(machine, target, local):
        local.write_bytes(files[machine][target])

    def remote(machine, script, *, timeout=90):
        fs = files[machine]
        if script.startswith(f"cp {supervisor.IMAGE_BUNDLE} "):
            calls.append(("copy-bundle", machine))
            fs[f"{supervisor.GUEST}/bundle.tgz"] = b"altered" if fault == "bundle" else capacity.bundle.read_bytes()
        if "sha256sum bundle.tgz inventory.json" in script:
            paths = [f"{supervisor.GUEST}/bundle.tgz", f"{supervisor.GUEST}/inventory.json", "/tmp/udv-cpu.sh"]
            return "\n".join(f"{sha256(fs[path]).hexdigest()}  {name}"
                             for path, name in zip(paths, ("bundle.tgz","inventory.json","/tmp/udv-cpu.sh")))
        if "setsid sh /tmp/udv-cpu.sh" in script:
            fs["/tmp/udv-cpu.txt"] = b"992\ncpu 0 0 0 8 0 0 0 0\n1004\ncpu 0 0 0 12 0 0 0 0\n"
        if script.startswith("test ! -s"):
            return "ready" if fs.get("/tmp/udv-cpu.txt") else ""
        if f"setsid bash {supervisor.LAUNCHER}" in script:
            calls.append(("launch", machine))
            launches.append(machine)
            tape = b"opaque timing tape\n"
            receipt = (json.dumps(dict(machine=machine, started_epoch=993, finished_epoch=1002,
                            bytes=len(tape), sha256=sha256(tape).hexdigest())) + "\n").encode()
            release = fs[f"{supervisor.GUEST}/launcher.RELEASE"].strip()
            fs[f"{supervisor.GUEST}/receipt.json"] = receipt
            fs[f"{supervisor.GUEST}/tape.jsonl"] = tape
            fs[f"{supervisor.GUEST}/producer.done"] = release + b" " + sha256(receipt).hexdigest().encode() + b" rc=0\n"
        if "cat started" in script:
            return fs[f"{supervisor.GUEST}/launcher.RELEASE"].decode().strip()
        if "cat producer.done" in script:
            polls[machine] = polls.get(machine, 0) + 1
            if fault == "poll" and polls[machine] == 1:
                raise subprocess.TimeoutExpired("fly ssh console", timeout)
            if fault == "poll" and polls[machine] == 2:
                raise subprocess.CalledProcessError(1, "fly ssh console")
            return fs[f"{supervisor.GUEST}/producer.done"].decode().strip()
        return ""

    for name, fake in (("fly",fly), ("command", run), ("upload", upload), ("download", download), ("remote", remote)):
        monkeypatch.setattr(supervisor, name, fake)
    monkeypatch.setattr(supervisor, "inventory", lambda: list(guests.values()))
    capacity.release.write_text(capacity.release_line)
    with pytest.raises(ValueError, match="canonical regular file"):
        parallel.preflight()
    if fault in ("dispatch", "bundle"):
        with pytest.raises(ValueError, match="publication" if fault == "dispatch" else "staged bytes differ"):
            capacity.run()
        assert not launches
        assert not any(call[0] == "destroy" for call in calls)
        return
    capacity.run()
    parallel.release.write_text(parallel.release_line)
    parallel.run()
    assert not guests and len(launches) == 9
    if fault == "poll":
        assert set(polls.values()) == {3}
    transfer = "copy-bundle" if capacity.transport == "image" else "upload-bundle"
    assert sorted(machine for verb, machine in calls if verb == transfer) == sorted(launches)
    wrong = "upload-bundle" if capacity.transport == "image" else "copy-bundle"
    assert not any(verb == wrong for verb, _ in calls)
    first, *peers = launches
    assert len(json.loads((root / first / "inventory.json").read_text())["owned_ids"]) == 1
    assert len({supervisor.digest(root / member / "inventory.json") for member in peers}) == 1
    for machine in launches:
        assert (root / machine / "transport.done").is_file()
        assert calls.index(("launch", machine)) < calls.index(("destroy", machine))
    assert calls.index(("publish", 1)) < calls.index(("launch", first))
    assert calls.index(("publish", 8)) < min(calls.index(("launch", member)) for member in peers)



def test_observation_failure_is_bounded_by_original_guest_lifetime(packet, monkeypatch):
    root, _, _, capacity, _ = packet
    now = 3293
    timeouts = []
    capacity.release.write_text(capacity.release_line)

    def failed_poll(machine, script, *, timeout):
        timeouts.append(timeout)
        raise subprocess.TimeoutExpired("fly ssh console", timeout)

    def advance(seconds):
        nonlocal now
        now += seconds

    monkeypatch.setattr(supervisor, "time", lambda: now)
    monkeypatch.setattr(supervisor, "sleep", advance)
    monkeypatch.setattr(supervisor, "remote", failed_poll)
    with pytest.raises(ValueError, match="observation elapsed"):
        capacity.collect("ab", "release", 0)
    assert timeouts == [7] and now == 3300
    assert not (root / "ab").exists()



def test_three_failed_terminal_polls_leave_guest_untouched(packet, monkeypatch):
    root, _, _, capacity, _ = packet
    polls = []
    capacity.release.write_text(capacity.release_line)

    def failed_poll(machine, script, *, timeout):
        polls.append(machine)
        raise subprocess.TimeoutExpired("fly ssh console", timeout)

    monkeypatch.setattr(supervisor, "time", lambda: 10)
    monkeypatch.setattr(supervisor, "sleep", lambda _: None)
    monkeypatch.setattr(supervisor, "remote", failed_poll)
    with pytest.raises(ValueError, match="terminal poll failed three times"):
        capacity.collect("ab", "release", 0)
    assert polls == ["ab", "ab", "ab"]
    assert not (root / "ab").exists()
