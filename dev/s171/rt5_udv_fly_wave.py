"""Run one reviewed wave of the isolated student timing cohort."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import shlex
import subprocess
import tarfile
from time import sleep, time

from fly_declare_admission import APP, MAX_STUDENT_GUESTS, STUDENT_WAVE, admit
import rt5_udv_cohort as cohort
import rt5_udv_cpu as cpu

GUEST = "/tmp/shengji-udv"
IMAGE_BUNDLE = "/opt/shengji-udv/bundle.tgz"
LAUNCHER = "dev/s171/run_fly_udv.sh"
SAMPLER = """#!/bin/sh
while [ ! -e /tmp/shengji-udv/producer.done ]; do
    date -u +%s
    head -n 1 /proc/stat
    sleep 5
done
date -u +%s
head -n 1 /proc/stat
"""


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def write(path, text):
    with path.open("x") as stream:
        stream.write(text)


def command(*args, timeout=90):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=timeout).stdout.strip()


def fly(*args, timeout=90):
    return command("fly", *args, "-a", APP, timeout=timeout)


def inventory():
    return json.loads(fly("machine", "list", "--json"))


def remote(machine, script, *, timeout=90):
    return fly("ssh", "console", "--machine", machine, "-C", "/bin/sh -c " + shlex.quote(script),
               timeout=timeout)


def upload(machine, local, target, *, timeout=90):
    fly("ssh", "sftp", "put", str(local), target, "--machine", machine, timeout=timeout)


def download(machine, target, local):
    fly("ssh", "sftp", "get", target, str(local), "--machine", machine, timeout=180)


def wave_slots(plan, start, width):
    expected = plan["expected_shards"]
    if not 1 <= width <= MAX_STUDENT_GUESTS or (start == 0 and width != 1):
        raise ValueError("use one capacity guest, then at most eight guests per wave")
    for i, slot in enumerate(expected):
        if slot["start"] == start and i + width <= len(expected):
            return expected[i:i + width]
    raise ValueError("wave is outside the exact preflight slot layout")


class Wave:
    def __init__(self, root, preflight_sha, image, start, width):
        self.root = root
        self.plan = json.loads(cohort._sealed(root / "fly-preflight.json", cohort.META_BYTES, preflight_sha))
        if (self.plan["app"] != APP or self.plan["mode"] != "student"
                or re.fullmatch(r"sha256:[a-f0-9]{64}", image) is None):
            raise ValueError("expected the isolated student packet and exact image digest")
        self.transport = self.plan.get("bundle_transport", "sftp")
        if self.transport not in ("sftp", "image"):
            raise ValueError("unrecognized Fly bundle transport")
        self.supervisor_revision = self.plan.get("supervisor_revision", self.plan["revision"])
        if not re.fullmatch(r"[a-f0-9]{40}", self.supervisor_revision):
            raise ValueError("expected an exact supervisor revision")
        self.image = image
        self.preflight_sha = preflight_sha
        self.slots = wave_slots(self.plan, start, width)
        self.directory = root / f"wave-{start:04d}"
        self.release = self.directory.with_suffix(".RELEASE")
        self.release_line = f"{digest(Path(__file__))} {preflight_sha} {image} {start} {width}"
        self.bundle = root / "bundle.tgz"

    def guard(self):
        cohort._hold(self.root)
        cohort._hold(self.directory)
        if cohort._bytes(self.release, 512).decode().strip() != self.release_line:
            raise ValueError("wave RELEASE must match supervisor, preflight, image and slots")

    def preflight(self):
        cohort._hold(self.root)
        cohort._hold(self.directory)
        if self.directory.exists() or self.directory.is_symlink():
            raise ValueError("wave attempt already exists")
        if digest(self.bundle) != self.plan["bundle_sha256"]:
            raise ValueError("Fly bundle seal differs")
        with tarfile.open(self.bundle, "r:gz") as bundle:
            source = bundle.extractfile("source-head").read().decode().strip()
            launcher = bundle.extractfile(LAUNCHER).read()
        root = Path(__file__).resolve().parents[2]
        if (source != self.plan["revision"] or command("git", "-C", str(root), "rev-parse", "HEAD") != self.supervisor_revision
                or command("git", "-C", str(root), "status", "--porcelain")):
            raise ValueError("supervisor checkout differs from the sealed source")
        launcher_sha = sha256(launcher).hexdigest()
        self.launcher_id = sha256(f"{launcher_sha}  run_fly_udv.sh\n".encode()).hexdigest()
        if self.slots[0]["start"] != 0:
            capacity = json.loads(cohort._bytes(self.root / "wave-0000" / "wave.done", cohort.META_BYTES))
            if (capacity.get("preflight_sha256") != self.preflight_sha or capacity.get("image") != self.image
                    or capacity.get("launcher_id") != self.launcher_id or len(capacity.get("machines", [])) != 1):
                raise ValueError("capacity must have sealed against the same Fly source, bundle and image")
        return self.launcher_id

    def create(self, slot):
        self.guard()
        output = fly("machine", "run", f"registry.fly.io/{APP}@{self.image}", "/bin/sleep", "3600",
                     "--region", "ewr", "--vm-cpu-kind", "performance", "--vm-cpus", "1",
                     "--vm-memory", "2048", "--name", f"udv-student-{slot['start']:04d}",
                     "--rm", "--restart", "no", "--skip-dns-registration", "--detach", timeout=180)
        ids = re.findall(r"(?m)^\s*Machine ID: ([a-f0-9]+)\s*$", output)
        write(self.directory / f"create-{slot['start']:04d}.log", output + "\n")
        if len(ids) != 1:
            raise ValueError("ambiguous create response")
        return ids[0]

    def snapshot(self, ids):
        machines = inventory()
        snapshot = dict(schema=STUDENT_WAVE, owned_ids=sorted(ids),
                        machines=sorted(machines, key=lambda row: row["id"]))
        admit(snapshot, ids[0], self.image, student_wave=True)
        return snapshot

    def stage(self, machine, snapshot, sampler):
        directory = self.root / machine
        directory.mkdir()
        pin = directory / "inventory.json"
        write(pin, json.dumps(snapshot, sort_keys=True) + "\n")
        remote(machine, f"mkdir {GUEST}")
        if self.transport == "image":
            remote(machine, f"cp {IMAGE_BUNDLE} {GUEST}/bundle.tgz")
        else:
            upload(machine, self.bundle, f"{GUEST}/bundle.tgz", timeout=240)
        upload(machine, pin, f"{GUEST}/inventory.json")
        upload(machine, sampler, "/tmp/udv-cpu.sh")
        expected = f"{self.plan['bundle_sha256']}  bundle.tgz\n{digest(pin)}  inventory.json\n{digest(sampler)}  /tmp/udv-cpu.sh"
        actual = remote(machine, f"cd {GUEST} && sha256sum bundle.tgz inventory.json /tmp/udv-cpu.sh")
        if actual != expected:
            raise ValueError(f"{machine}: staged bytes differ")
        remote(machine, f"cd {GUEST} && tar -xzf bundle.tgz && sha256sum --quiet --strict --check SHA256SUMS")

    def launch(self, machine, slot, created):
        self.guard()
        directory = self.root / machine
        args = [self.plan["bundle_sha256"], self.image, digest(directory / "inventory.json"),
                self.plan["window"], str(self.plan["seed0"]), str(slot["start"]), str(slot["count"]), "student"]
        line = " ".join([self.launcher_id, *args[:3], machine, *args[3:]])
        if not 0 <= time() - created < 300:
            raise ValueError(f"{machine}: too little guest lifetime remains to launch")
        path = directory / "launcher.RELEASE"
        write(path, line + "\n")
        upload(machine, path, f"{GUEST}/launcher.RELEASE")
        self.guard()
        if not 0 <= time() - created < 300:
            raise ValueError(f"{machine}: guest aged out before dispatch")
        remote(machine, "nohup setsid sh /tmp/udv-cpu.sh > /tmp/udv-cpu.txt 2>&1 < /dev/null &")
        for _ in range(3):
            if remote(machine, "test ! -s /tmp/udv-cpu.txt || echo ready") == "ready":
                break
            sleep(2)
        else:
            raise ValueError(f"{machine}: guest CPU sampler did not start")
        self.guard()
        if not 0 <= time() - created < 300:
            raise ValueError(f"{machine}: guest aged out before worker start")
        remote(machine, f"cd {GUEST} && nohup setsid bash {LAUNCHER} {shlex.join(args)} > supervisor.log 2>&1 < /dev/null &")
        for _ in range(3):
            self.guard()
            started = remote(machine, f"cd {GUEST} && if test -f started; then cat started; fi")
            if started:
                if started != line:
                    raise ValueError(f"{machine}: worker started with a different RELEASE")
                return line
            sleep(5)
        raise ValueError(f"{machine}: worker start was not confirmed; guest untouched")

    def collect(self, machine, line, created):
        directory = self.root / machine
        deadline = created + 3300
        failures = 0
        while (remaining := deadline - time()) > 0:
            self.guard()
            try:
                signal = remote(machine, f"cd {GUEST} && if test -f producer.done; then cat producer.done; fi",
                                timeout=min(90, remaining))
            except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
                failures += 1
                if failures == 3:
                    raise ValueError(f"{machine}: terminal poll failed three times; guest untouched") from exc
                signal = None
            else:
                failures = 0
            if signal:
                break
            sleep(min(15, max(0, deadline - time())))
        else:
            raise ValueError(f"{machine}: observation elapsed before a terminal; guest untouched")
        receipt_sha, status = signal.split()[-2:]
        if signal != f"{line} {receipt_sha} rc=0" or status != "rc=0":
            raise ValueError(f"{machine}: unexpected guest terminal")
        for name in ("producer.done", "receipt.json", "tape.jsonl"):
            download(machine, f"{GUEST}/{name}", directory / name)
        receipt = json.loads(cohort._sealed(directory / "receipt.json", cohort.META_BYTES, receipt_sha))
        tape = directory / "tape.jsonl"
        terminal = directory / "producer.done"
        if (terminal.read_text().strip() != signal or tape.stat().st_size != receipt["bytes"]
                or digest(tape) != receipt["sha256"]):
            raise ValueError(f"{machine}: transferred terminal or tape differs")
        # Allow the sampler to observe producer.done and emit its final tick.
        sleep(6)
        sampler = directory / "cpu.txt"
        download(machine, "/tmp/udv-cpu.txt", sampler)
        cpu.seal(directory, machine, sampler)
        self.guard()
        write(directory / "transport.done", digest(terminal) + "\n")

    def run(self):
        self.guard()
        if inventory() != [] or json.loads(fly("ips", "list", "--json")) != []:
            raise ValueError("isolated Fly app is not empty")
        self.preflight()
        self.directory.mkdir()
        sampler = self.directory / "cpu_sampler.sh"
        write(sampler, SAMPLER)
        with ThreadPoolExecutor(max_workers=len(self.slots)) as workers:
            ids = list(workers.map(self.create, self.slots))
            snapshot = self.snapshot(ids)
            list(workers.map(lambda machine: self.stage(machine, snapshot, sampler), ids))
            if self.snapshot(ids) != snapshot:
                raise ValueError("live guest inventory changed before dispatch")
            self.guard()
            dispatch = self.directory / "dispatch.md"
            write(dispatch, "S208 Fly student wave dispatch.\n\n"
                  f"Image `{self.image}`. Bundle `{self.plan['bundle_sha256']}`. "
                  f"Bundle transport `{self.transport}`. Supervisor binding `{self.release_line}`.\n\n"
                  + "\n".join(f"- `{machine}`: slot {slot['start']}, {slot['count']} deals, "
                              f"inventory `{digest(self.root / machine / 'inventory.json')}`."
                              for machine, slot in zip(ids, self.slots, strict=True))
                  + "\n\nCodex\n")
            url = command("gh", "issue", "comment", "2202", "-R", "jerryyyu/shengji", "--body-file", str(dispatch))
            if re.fullmatch(r"https://github.com/jerryyyu/shengji/issues/2202#issuecomment-[0-9]+", url) is None:
                raise ValueError("dispatch digest publication was not confirmed")
            write(self.directory / "dispatch.url", url + "\n")
            if self.snapshot(ids) != snapshot:
                raise ValueError("live guest inventory changed after dispatch publication")
            by_id = {row["id"]: datetime.fromisoformat(row["created_at"].replace("Z", "+00:00")).timestamp()
                     for row in snapshot["machines"]}
            created = [by_id[machine] for machine in ids]
            lines = list(workers.map(self.launch, ids, self.slots, created))
            list(workers.map(self.collect, ids, lines, created))
        self.guard()
        write(self.directory / "wave.done", json.dumps(
            dict(preflight_sha256=self.preflight_sha, image=self.image,
                 launcher_id=self.launcher_id, machines=ids), sort_keys=True) + "\n")
        # All owned guests have a verified terminal and transported witness.
        for machine in ids:
            fly("machine", "destroy", machine, "--force", timeout=120)
        if inventory() != []:
            raise ValueError("wave sealed but Fly teardown is unconfirmed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=lambda value: Path(value).absolute())
    parser.add_argument("preflight_sha")
    parser.add_argument("image")
    parser.add_argument("start", type=int)
    parser.add_argument("width", type=int)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.root.resolve() != args.root or not args.root.is_dir():
        raise ValueError("expected canonical cohort directory")
    wave = Wave(args.root, args.preflight_sha, args.image, args.start, args.width)
    if args.check:
        print(wave.preflight())
        return
    lock = Path.home() / "fleet/claude-fly-s171-timing-app.lock"
    lock.mkdir()
    try:
        wave.run()
    finally:
        lock.rmdir()


if __name__ == "__main__":
    main()
