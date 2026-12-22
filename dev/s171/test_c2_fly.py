import asyncio
import json
from hashlib import sha256
from contextlib import contextmanager

import c2_fly as fly
import pytest

PLAN = fly.Plan("fixture1", "registry.fly.io/fixture@sha256:" + "a" * 64)


class Fake:
    def __init__(self):
        self.calls = []
        self.arms = []
        self.machine = {
            "name": "shengji-c2-load-fixture1",
            "id": "abc123456789",
            "region": "iad",
            "state": "started",
            "image_ref": {"digest": PLAN.image.split("@")[1]},
            "config": {"guest": fly.GUEST.copy(), "auto_destroy": True, "restart": {"policy": "no"}},
        }
        self.names = []
        self.regions = [{"code": "iad", "deprecated": False}]
        self.fail = None

    def __call__(self, *args, timeout):
        assert 0 < timeout <= 60
        action = args[:2]
        self.calls.append(action)
        if action == self.fail:
            raise TimeoutError
        if action == ("platform", "regions"):
            assert args == ("platform", "regions", "--json")
            return json.dumps(self.regions)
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
    budget = json.loads((root / "intent.json").read_text())["guest_sleep_budget"]
    assert budget["machine_seconds_upper"] == 86580
    assert budget["estimated_usd_upper"] == 86580 * 12732 / 10**9
    assert proof["rate_usd_hour"] == 0.0458352
    assert proof["estimated_usd_upper"] == proof["machine_seconds_upper"] * 12732 / 10**9
    terminal = json.loads((root / "terminal.json").read_text())
    assert len(terminal["pins"]) == 108
    assert fly._machine_evidence(terminal, PLAN)["arms_verified"] == 108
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


def _check_scorer_drift(root, pin, policies, monkeypatch):
    from importlib import import_module
    from pathlib import Path

    original = Path.read_bytes
    for name in ("c2_busy", "c2_transfer", "c2_pace", "c2_phase", "scripts.ladder_capacity_bench"):
        source = Path(import_module(name).__file__).resolve()

        def changed(path, target=source):
            raw = original(path)
            return raw + b"\n" if path == target else raw

        with monkeypatch.context() as scoped:
            scoped.setattr(Path, "read_bytes", changed)
            scoped.setattr(fly, "compare", lambda *_a, **_kw: pytest.fail("opened arm"))
            with pytest.raises(ValueError, match="scoring"):
                fly.read_timing(root, PLAN, pin, reservation_pin="a" * 64, policies=policies)
        assert not (root / "readout").exists()


@pytest.mark.parametrize("interrupt", [False, True])
def test_private_guest_to_sealed_comparison(tmp_path, monkeypatch, interrupt):
    import c2_transfer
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
        report.update(run_id=self.dest.name, clock_offset=0.020)
        (output / "report.json").write_text(json.dumps(report))
        self.stopped = True
        self.end = [(26_000_000, 40_000_000)] * 3
        return 0

    monkeypatch.setattr(fly.Transfer, "clock", lambda self: [(0, 14_000_000)] * 3)
    monkeypatch.setattr(c2_busy, "drive", drive)
    policies = ("served", "pooled")
    session = fly.Session(PLAN, root, fake)
    session.reservation_pin = "a" * 64
    pin = session.measure(connect, policies)
    with pytest.raises(ValueError, match="reviewed reservation"):
        fly.read_timing(root, PLAN, pin, reservation_pin="b" * 64, policies=policies)
    assert not (root / "readout").exists()
    marker = root / "READOUT.HOLD"
    marker.touch()
    with pytest.raises(ValueError, match="HOLD"):
        fly.read_timing(root, PLAN, pin, reservation_pin="a" * 64, policies=policies)
    assert not (root / "readout").exists()
    marker.rename(root / "lifted")
    with pytest.raises(ValueError, match="binding"):
        fly.read_timing(root, PLAN, pin, reservation_pin="a" * 64, policies=policies[::-1])
    assert not (root / "readout").exists()
    _check_scorer_drift(root, pin, policies, monkeypatch)
    if interrupt:
        calls = []
        original = c2_transfer._read_arm

        def stop_after_first(output, seal):
            calls.append(output.name)
            data = original(output, seal)
            marker.touch()
            return data

        monkeypatch.setattr(c2_transfer, "_read_arm", stop_after_first)
        with pytest.raises(ValueError, match="HOLD"):
            fly.read_timing(root, PLAN, pin, reservation_pin="a" * 64, policies=policies)
        marker.rename(root / "released")
        with pytest.raises(ValueError, match="incomplete timing claim"):
            fly.read_timing(root, PLAN, pin, reservation_pin="a" * 64, policies=policies)
        assert calls == ["baseline-fixture10000"]
        assert (root / "readout/refusal.json").is_file()
        assert not (root / "readout/result.json").exists()
        return
    result = fly.read_timing(root, PLAN, pin, reservation_pin="a" * 64, policies=policies)
    assert result["timing_bars_met"]
    assert result["clock_gap_ns"] == dict.fromkeys(fly.arm_ids(PLAN.token, fly.PAIRS), -12_000_000)
    assert result["guest"] == {
        "machine": fake.machine["id"],
        "region": fake.machine["region"],
        "image": fake.machine["image_ref"]["digest"],
        "shape": fake.machine["config"]["guest"],
        "arms_verified": 2,
    }
    monkeypatch.setattr(fly, "compare", lambda *_a, **_kw: pytest.fail("reopened arm"))
    monkeypatch.setattr(fly, "_scoring_sources", lambda: pytest.fail("reloaded scoring code"))
    assert fly.read_timing(root, PLAN, pin, reservation_pin="a" * 64, policies=policies) == result
    saved = root / "readout/result.json"
    saved.rename(root / "original")
    saved.write_text("{}")
    with pytest.raises(ValueError, match="saved"):
        fly.read_timing(root, PLAN, pin, reservation_pin="a" * 64, policies=policies)
    with pytest.raises(ValueError, match="terminal seal"):
        fly.read_timing(root, PLAN, "0" * 64, reservation_pin="a" * 64, policies=policies)
    (root / "teardown.json").write_text("{}")
    with pytest.raises(ValueError, match="teardown"):
        fly.read_timing(root, PLAN, pin, reservation_pin="a" * 64, policies=policies)


@pytest.mark.parametrize("phase", ["create", "destroy", "ambiguous"])
def test_controller_signal_preserves_ownership_boundary(tmp_path, phase):
    import signal

    class Interrupted(Fake):
        def __call__(self, *args, timeout):
            result = super().__call__(*args, timeout=timeout)
            if args[:2] == ("apps", "create") and phase != "destroy":
                signal.raise_signal(signal.SIGHUP)
                if phase == "ambiguous":
                    raise TimeoutError
            if args[:2] == ("apps", "destroy"):
                signal.raise_signal(signal.SIGTERM)
                signal.raise_signal(signal.SIGINT)
            return result

    fake = Interrupted()
    root = tmp_path / "run"
    handlers = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM)}
    with pytest.raises(TimeoutError if phase == "ambiguous" else InterruptedError):
        fly.Session(PLAN, root, fake).run(fake.collect)
    assert all(signal.getsignal(s) == old for s, old in handlers.items())
    assert fake.calls.count(("machine", "run")) == int(phase == "destroy")
    assert fake.calls.count(("apps", "destroy")) == int(phase != "ambiguous")
    assert (root / "teardown.json").exists() == (phase != "ambiguous")
    assert not (root / "terminal.json").exists()


@pytest.mark.parametrize("stop", ["signal", "launcher.HOLD"])
def test_controller_stop_during_blocked_arm(tmp_path, stop):
    import multiprocessing
    import signal
    from test_c2_watch import Guest

    class Controller(fly.Session):
        def remaining(self):
            if list(self.root.glob("baseline-*/report.json")):
                if stop == "signal":
                    signal.raise_signal(signal.SIGTERM)
                else:
                    (self.root.parent / stop).touch()
            return super().remaining()

    closed = []

    @contextmanager
    def connect(machine, name, timeout):
        try:
            yield Guest(name, None, None, url="http://127.0.0.1:8888")
        finally:
            closed.append(name)

    fake = Fake()
    root = tmp_path / "run"
    session = Controller(PLAN, root, fake)
    prior = set(multiprocessing.active_children())
    session.deadline = fly.elapsed() + 12
    error = InterruptedError if stop == "signal" else RuntimeError
    with pytest.raises(error, match="controller signal" if stop == "signal" else "HOLD"):
        session.measure(connect, ("block", "pooled"))
    assert set(multiprocessing.active_children()) <= prior
    assert closed == fly.arm_ids(PLAN.token, 54)[:1]
    assert (root / closed[0] / "report.json").exists()
    assert fake.calls[-2:] == [("apps", "destroy"), ("apps", "list")]
    assert (root / "teardown.json").exists()
    assert not (root / "terminal.json").exists()


def test_reject_arbitrary_rate():
    with pytest.raises(ValueError, match="compute rate"):
        fly.Plan(PLAN.token, PLAN.image, 0.1)


@pytest.mark.parametrize(
    "field,value",
    [
        ("region", "ewr"),
        ("shape", {}),
        ("rate_usd_hour", 0.01),
        ("machine_seconds_upper", True),
        ("machine_seconds_upper", -1),
        ("estimated_usd_upper", 0),
    ],
)
def test_cost_checked_before_reading_arms(tmp_path, monkeypatch, field, value):
    monkeypatch.setattr(fly, "PAIRS", 1)
    fake = Fake()
    root = tmp_path / "run"
    session = fly.Session(PLAN, root, fake)
    session.reservation_pin = "a" * 64
    session.run(fake.collect)
    proof = root / "teardown.json"
    data = json.loads(proof.read_text())
    data[field] = value
    proof.write_text(json.dumps(data))
    terminal = root / "terminal.json"
    record = json.loads(terminal.read_text())
    record["teardown"] = sha256(proof.read_bytes()).hexdigest()
    terminal.write_text(json.dumps(record))
    pin = sha256(terminal.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match=r"compute cost|machine seconds"):
        fly.read_timing(root, PLAN, pin, reservation_pin="a" * 64, policies=("served", "pooled"))


def test_launcher_hold_after_collection_stops_before_second_arm(tmp_path):
    fake = Fake()
    root = tmp_path / "run"

    def collect(*args):
        pin = fake.collect(*args)
        (root / "launcher.HOLD").touch()
        return pin

    with pytest.raises(RuntimeError, match="HOLD"):
        fly.Session(PLAN, root, fake).run(collect)
    assert fake.arms == fly.arm_ids(PLAN.token, 54)[:1]
    assert fake.calls[-2:] == [("apps", "destroy"), ("apps", "list")]
    assert (root / "teardown.json").exists()
    assert not (root / "terminal.json").exists()


@pytest.mark.parametrize(
    "regions",
    [
        None,
        [],
        ["iad"],
        [{"code": "ewr", "deprecated": False}],
        [{"code": "iad"}],
        [{"code": "iad", "deprecated": True}],
        [{"code": "iad", "deprecated": False}] * 2,
    ],
)
def test_unavailable_region_stops_before_reservation(tmp_path, regions):
    fake = Fake()
    fake.regions = regions
    root = tmp_path / "run"
    with pytest.raises(ValueError, match="region"):
        fly.Session(PLAN, root, fake).run(fake.collect)
    assert fake.calls == [("platform", "regions")]
    assert not root.exists()


@pytest.mark.parametrize("fault", ["missing", "swapped", "cpu", "machine", "region", "image"])
def test_machine_observations_required_before_any_arm_read(tmp_path, monkeypatch, fault):
    monkeypatch.setattr(fly, "PAIRS", 1)
    root = tmp_path / "run"
    fake = Fake()
    session = fly.Session(PLAN, root, fake)
    policies = ("served", "pooled")
    session.reservation_pin = "a" * 64
    session.binding = {**fly._binding(root, policies), "scoring": fly._scoring_sources()}
    session.run(fake.collect)
    path = root / "terminal.json"
    terminal = json.loads(path.read_text())
    if fault == "missing":
        terminal.pop("observations", None)
    elif fault == "swapped":
        terminal["observations"].reverse()
    elif fault == "cpu":
        terminal["observations"][0]["before"]["shape"]["cpus"] = True
    else:
        terminal["observations"][1]["after"][fault] = "different"
    path.write_text(json.dumps(terminal))
    pin = sha256(path.read_bytes()).hexdigest()
    monkeypatch.setattr(fly, "compare", lambda *_a, **_kw: pytest.fail("opened arm"))
    with pytest.raises(ValueError, match="machine evidence"):
        fly.read_timing(root, PLAN, pin, reservation_pin="a" * 64, policies=policies)
    assert not (root / "readout").exists()


@pytest.mark.parametrize("state", ["absent", "present", "unknown"])
def test_destroy_timeout_checks_inventory_once_without_certifying_cleanup(tmp_path, state):
    import subprocess

    failure = subprocess.TimeoutExpired("destroy", 60)

    class LostReply(Fake):
        def __call__(self, *args, timeout):
            result = super().__call__(*args, timeout=timeout)
            if args[:2] == ("apps", "destroy"):
                raise failure
            if args[:2] == ("apps", "list") and ("apps", "destroy") in self.calls:
                assert timeout == 30
                if state == "unknown":
                    raise TimeoutError
                if state == "present":
                    return json.dumps([{"Name": self.machine["name"]}])
            return result

    fake = LostReply()
    root = tmp_path / "run"
    with pytest.raises(subprocess.TimeoutExpired) as caught:
        fly.Session(PLAN, root, fake).run(fake.collect)
    assert caught.value is failure
    assert fake.calls[fake.calls.index(("apps", "destroy")) :] == [("apps", "destroy"), ("apps", "list")]
    assert json.loads((root / "cleanup-observation.json").read_text()) == {
        "app": fake.machine["name"],
        "state": state,
    }
    assert not (root / "teardown.json").exists()
    assert not (root / "terminal.json").exists()


def test_lifetime_over_cap_refused_before_creation(tmp_path, monkeypatch):
    monkeypatch.setattr(fly, "GUEST_SECONDS", fly.CAP_NANO_USD // fly.NANO_USD_SECOND + 1)
    fake = Fake()
    root = tmp_path / "run"
    with pytest.raises(ValueError, match="compute cap"):
        fly.Session(PLAN, root, fake).run(fake.collect)
    assert not root.exists()


@pytest.mark.parametrize("fault", ["transient", "deadline", "hold"])
def test_inventory_retry_stops_at_arm_deadline_or_hold(tmp_path, monkeypatch, capsys, fault):
    import subprocess

    now = 100.0
    monkeypatch.setattr(fly, "elapsed", lambda: now)
    monkeypatch.setattr(fly, "PAIRS", 1)
    root = tmp_path / "run"

    class FlakyInventory(Fake):
        broke = False

        def __call__(self, *args, timeout):
            nonlocal now
            result = super().__call__(*args, timeout=timeout)
            if args[:2] == ("machine", "list") and len(self.arms) == 1 and not self.broke:
                self.broke = True
                if fault == "deadline":
                    now += 811
                if fault == "hold":
                    (root / "HOLD").touch()
                raise subprocess.TimeoutExpired("machine list", timeout)
            return result

    fake = FlakyInventory()
    session = fly.Session(PLAN, root, fake)
    if fault == "transient":
        session.run(fake.collect)
        assert fake.arms == fly.arm_ids(PLAN.token, 1)
        assert "machine list attempt 2/3: success" in capsys.readouterr().err
    else:
        match = "arm deadline" if fault == "deadline" else "HOLD"
        with pytest.raises((RuntimeError, TimeoutError), match=match):
            session.run(fake.collect)
        assert fake.arms == fly.arm_ids(PLAN.token, 1)[:1]
        assert "machine list attempt 2/3" not in capsys.readouterr().err
    assert fake.calls.count(("apps", "destroy")) == fake.calls.count(("machine", "run")) == 1
