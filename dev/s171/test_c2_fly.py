import asyncio
import json
from contextlib import contextmanager

import c2_fly as fly
import pytest

PLAN = fly.Plan("fixture1", "registry.fly.io/fixture@sha256:" + "a" * 64, 0.1)


class Fake:
    def __init__(self):
        self.calls = []
        self.arms = []
        self.machine = {
            "name": "shengji-c2-load-fixture1",
            "id": "abc123456789",
            "region": "ewr",
            "state": "started",
            "image_ref": {"digest": PLAN.image.split("@")[1]},
            "config": {"guest": fly.GUEST.copy(), "auto_destroy": True, "restart": {"policy": "no"}},
        }
        self.names = []
        self.fail = None

    def __call__(self, *args, timeout):
        assert 0 < timeout <= 60
        action = args[:2]
        self.calls.append(action)
        if action == self.fail:
            raise TimeoutError
        if action == ("apps", "list"):
            return json.dumps(self.names)
        if action == ("machine", "list") and ("machine", "run") in self.calls:
            return json.dumps([self.machine])
        return "[]"

    def collect(self, machine, name, timeout):
        assert machine == self.machine["id"] and 0 < timeout <= 810
        self.arms.append(name)
        return "b" * 64


def test_frozen_pairs_one_guest_with_teardown(tmp_path):
    fake = Fake()
    root = tmp_path / "run"
    session = fly.Session(PLAN, root, fake)
    session.run(fake.collect)
    assert fake.arms == fly.arm_ids("fixture1", 54)
    assert fake.calls.count(("machine", "run")) == 1
    assert fake.calls[-2:] == [("apps", "destroy"), ("apps", "list")]
    proof = json.loads((root / "teardown.json").read_text())
    assert proof["estimated_usd_upper"] == proof["machine_seconds_upper"] * 0.1 / 3600
    assert len(json.loads((root / "terminal.json").read_text())["pins"]) == 108
    with pytest.raises(FileExistsError):
        session.run(fake.collect)


def inject(fake, session, fault):
    if fault == "collision":
        fake.names = [{"Name": session.app}]
    if fault in {"create", "run", "destroy"}:
        fake.fail = ("machine" if fault == "run" else "apps", fault)
    if fault == "cpu":
        fake.machine["config"]["guest"]["cpus"] = 2
    if fault == "volume":
        fake.machine["config"]["mounts"] = [{}]
    if fault == "digest":
        fake.machine["image_ref"]["digest"] = "other"


@pytest.mark.parametrize(
    "fault", ["collision", "create", "run", "cpu", "volume", "digest", "destroy", "hold", "swap", "deadline", "remains"]
)
def test_refusal_never_publishes_or_restarts(tmp_path, fault):
    fake = Fake()
    root = tmp_path / "run"
    session = fly.Session(PLAN, root, fake)
    inject(fake, session, fault)

    def collect(*args):
        pin = fake.collect(*args)
        if fault == "hold":
            (root / "HOLD").touch()
        if fault == "swap":
            fake.machine["id"] = "bcdef1234567"
        if fault == "deadline":
            session.deadline = 0
        if fault == "remains":
            fake.names = [{"Name": session.app}]
        return pin

    with pytest.raises((ValueError, RuntimeError, TimeoutError)):
        session.run(collect)
    assert not (root / "terminal.json").exists()
    assert fake.calls.count(("apps", "destroy")) == int(fault not in {"collision", "create"})
    assert fake.calls.count(("machine", "run")) <= 1
    if fault not in {"destroy", "remains"}:
        assert len(fake.arms) <= 1


def test_private_guest_to_sealed_comparison(tmp_path, monkeypatch):
    import c2_busy
    from test_c2_busy import _busy_report

    monkeypatch.setattr(fly, "PAIRS", 1)
    monkeypatch.setattr(fly, "guarded", lambda guest, root, policy, **kw: asyncio.run(guest.collect(root, policy)))
    root = tmp_path / "run"
    fake = Fake()

    @contextmanager
    def connect(machine, name, timeout):
        assert machine == fake.machine["id"] and timeout > 0
        yield fly.Transfer(name, None, None, url="http://127.0.0.1:8888")

    async def drive(url, output, *, arm, drain_guest, fetch_log):
        self = drain_guest.__self__
        policy = arm.policy
        report = _busy_report(policy == "pooled")
        report.update(run_id=self.dest.name, clock_offset=0)
        (output / "report.json").write_text(json.dumps(report))
        self.stopped = True
        self.end = self.start
        return 0

    monkeypatch.setattr(fly.Transfer, "clock", lambda self: [(-100, 100)] * 3)
    monkeypatch.setattr(c2_busy, "drive", drive)
    policies = ("served", "pooled")
    pin = fly.Session(PLAN, root, fake).measure(connect, policies)
    assert fly.read_timing(root, PLAN, pin, policies=policies)["timing_bars_met"]
    with pytest.raises(ValueError, match="terminal seal"):
        fly.read_timing(root, PLAN, "0" * 64, policies=policies)
    (root / "teardown.json").write_text("{}")
    with pytest.raises(ValueError, match="teardown"):
        fly.read_timing(root, PLAN, pin, policies=policies)
