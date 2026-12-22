from pathlib import Path
import json
import subprocess
import sys
from collections import Counter

import c2_screen as lane
import pytest


@pytest.fixture
def smoke(tmp_path, monkeypatch):
    root = tmp_path / "codex-s217-smoke-v3"
    root.mkdir()
    monkeypatch.setattr(lane.smoke, "ROOT", root)
    return root


def plan_pin(root):
    return lane.smoke.digest(root / "reservation.json")


def publish(root, *, side="def", change=None, reader="codex", drift=None):
    packet = lane.packet
    modules = (packet, packet.strength, packet.strength.room, packet.strength.room.srv)
    plan = lane.smoke.smoke_plan("a" * 40, [Path(m.__file__) for m in modules])
    plan.update(drift or {})
    (root / "reservation.json").write_text(json.dumps(plan))
    path = root / "terminal.json"
    path.write_text(json.dumps({"status": "LANE DONE", "rooms": 32, "reservation_sha256": plan_pin(root)}))
    terminal = lane.smoke.digest(path)
    library = Path(__file__).resolve().parents[2] / "server/scripts/lanes/lane_lib.sh"
    subprocess.run(
        [
            "/bin/bash",
            "-ec",
            'source "$1"; LANE_NAME=$2; LANE_STATUS=launcher.status; '
            'lane_done "smoke $(lane_sha terminal.json)"; lane_say UNLOCKED lock',
            "fixture",
            str(library),
            root.name,
        ],
        cwd=root,
        env={"PATH": "/usr/bin:/bin"},
        check=True,
        timeout=10,
    )
    identity = {
        "root": str(root),
        "terminal_sha256": terminal,
        "reservation_sha256": plan_pin(root),
        "reader": {
            "name": reader,
            "path": str(root / "source/dev/s171/rt5_udv_strength_packet.py"),
            "sha256": plan["reader"]["sha256"],
        },
    }
    sides = lane.packet.strength.room.dev.readout.SIDES
    result = lane.packet.strength._smoke_report(
        {team: Counter(played_turns=32, bury_belief_observed=16) for team in sides},
        {team: [1.75] * 32 for team in sides},
        [50] * 32,
    )
    result["work"][side].update(change or {})
    lane.packet.run_once(root / "readout", identity, lambda: result)
    return lane.smoke.digest(root / "readout/receipt.json")


@pytest.mark.parametrize("side", ["ex", "def"])
@pytest.mark.parametrize(
    "change",
    [
        {"play_fallbacks": 1},
        {"belief_fallbacks": 1},
        {"belief_unobserved": 1},
        {"bury_belief_fallbacks": 1},
        {"bury_belief_unobserved": 1},
        {"bury_belief_observed": 15},
        {"bury_belief_observed": 17},
        {"bury_belief_observed": True},
        {"belief_observed": 31},
        {"play_elapsed_s": {"max": 1.750001, "p999": 1}},
    ],
)
def test_stop_before_any_capture(smoke, side, change, monkeypatch):
    pin = publish(smoke, side=side, change=change)
    plan = {
        "direct_release": 57,
        "workers": 16,
        "shards": [10] * 392,
        "shard_seconds": 2120,
        "lane_seconds": 53480,
        "rooms_per_worker_minute": 1.2,
        "smoke_reservation_sha256": plan_pin(smoke),
        "smoke_receipt_sha256": pin,
    }
    monkeypatch.setattr(lane.packet, "_reservation", lambda *_: plan)
    monkeypatch.setattr(lane, "supervise", lambda *_a, **_k: pytest.fail("started"))
    with pytest.raises(ValueError, match="smoke"):
        lane.capture(smoke.parent, "fixture")


@pytest.mark.parametrize("fault", ["reader", "receipt", "result", "terminal", "hold", "paused", "none"])
def test_saved_result_only(smoke, fault):
    pin = publish(smoke, reader="other" if fault == "reader" else "codex")
    if fault == "none":
        lane.require_smoke(pin, plan_pin(smoke))
        return
    if fault == "hold":
        (smoke / "READOUT.HOLD").touch()
    if fault == "paused":
        with (smoke / "launcher.status").open("a") as out:
            print("LANE PAUSED fixture", file=out)
    if fault in ("receipt", "result", "terminal"):
        target = smoke if fault == "terminal" else smoke / "readout"
        path = target / f"{fault}.json"
        path.chmod(0o600)
        path.write_text("{}")
    with pytest.raises((ValueError, RuntimeError)):
        lane.require_smoke(pin, plan_pin(smoke))


def test_refill_and_ordered_seals(smoke, monkeypatch):
    root = smoke.parent
    monkeypatch.setattr(lane, "SHARDS", 18)
    script = """import sys,time,pathlib
root=pathlib.Path(sys.argv[1])
if sys.argv[2]=='--capture':
    i=int(sys.argv[-1])
    (root/f'ready-{i}').touch(exist_ok=False)
    while len(list(root.glob('ready-*'))) < (18 if i == 0 else 16):
        time.sleep(0.01)
    print(f'{i:064x}')
else:
    assert sys.argv[2]=='--seal-shards' and sys.argv[3:]==[f'{i:064x}' for i in range(18)]
    (root/'sealed').touch()
"""
    lane.supervise(root, [sys.executable, "-c", script, str(root)], shard_seconds=15)
    assert json.loads((root / "progress.jsonl").read_text().splitlines()[0])["sealed"] == 0
    assert (root / "sealed").exists()


@pytest.mark.parametrize("fault", ["exit", "timeout", "hold"])
def test_pool_stops_without_refill_or_seal(smoke, fault):
    root = smoke.parent
    if fault == "hold":
        (root / "HOLD").touch()
    code = "raise SystemExit(2)" if fault == "exit" else "import time;time.sleep(20)"
    with pytest.raises(TimeoutError if fault == "timeout" else RuntimeError):
        lane.supervise(root, [sys.executable, "-c", code], shard_seconds=0 if fault == "timeout" else 10)
    assert len(list(root.glob("child-*.log"))) == (0 if fault == "hold" else 16)


def test_registered_screen_from_saved_smoke_to_worker_limit(smoke, monkeypatch):
    root = smoke.parent
    packet = lane.packet
    reader = Path(packet.__file__).resolve()
    plan = {
        "root": str(root),
        "direct_release": 57,
        "seed0": 3217000000,
        "deals": 3920,
        "workers": 16,
        "shards": [10] * 392,
        "deal_delay_seconds": 0.2,
        "window": "s217-c2-3217000000",
        "reader": {"name": "codex", "path": str(reader), "sha256": packet._sha(reader)},
        "bar": {"lb95_min": -0.010, "max_play_fault_share": 0.0001},
        "lower_bound": "lb95_one_sided",
        "smoke_receipt_sha256": publish(smoke),
        "smoke_reservation_sha256": plan_pin(smoke),
        "shard_seconds": 2120,
        "lane_seconds": 53480,
        "rooms_per_worker_minute": 1.2,
    }
    for field, module in (
        ("producer", packet.strength),
        ("room", packet.strength.room),
        ("runtime", packet.strength.room.srv),
    ):
        plan[field + "_sha256"] = packet._sha(Path(module.__file__))
    reservation = root / "reservation.json"
    reservation.write_text(json.dumps(plan))
    pin = packet._sha(reservation)
    command = [sys.executable, "-B", str(reader), str(root), "--reservation-sha256", pin]
    live = set()
    peaks = []
    sealed = []

    class Child:
        def __init__(self, args, stdout):
            self.index = int(args[-1])
            assert args[:-1] == [*command, "--capture", "--shard-index"]
            live.add(self.index)
            peaks.append(len(live))
            stdout.write(f"{self.index:064x}\n".encode())

        def poll(self):
            live.remove(self.index)
            return 0

    def seal(args, *, check, timeout):
        assert check and timeout == 180 and not live
        assert args == [*command, "--seal-shards", *[f"{i:064x}" for i in range(392)]]
        sealed.append(True)

    monkeypatch.setattr(lane.subprocess, "Popen", Child)
    monkeypatch.setattr(lane.subprocess, "run", seal)
    monkeypatch.setattr(lane.time, "sleep", lambda _: None)
    lane.capture(root, pin)
    assert max(peaks) == 16 and len(peaks) == 392 and sealed == [True]


@pytest.mark.parametrize("replacement", ["", " rc=1", " rc=0 extra", " rc=00"])
def test_refuse_inexact_completion(smoke, replacement):
    pin = publish(smoke)
    status = smoke / "launcher.status"
    status.write_text(status.read_text().replace(" rc=0", replacement))
    with pytest.raises(ValueError, match="completed smoke"):
        lane.require_smoke(pin, plan_pin(smoke))


def test_refuse_duplicate_completion(smoke):
    pin = publish(smoke)
    status = smoke / "launcher.status"
    status.write_text(status.read_text() * 2)
    with pytest.raises(ValueError, match="completed smoke"):
        lane.require_smoke(pin, plan_pin(smoke))


@pytest.mark.parametrize(
    "field,value",
    [
        ("room_wall_s", [50] * 31),
        ("room_wall_s", [True] * 32),
        ("room_wall_s", [0] * 32),
        ("room_wall_s", [float("inf")] * 32),
        ("rooms_per_worker_minute", 1.5),
    ],
)
def test_deadlines_reject_bad_throughput(field, value):
    sample = {"rooms_per_worker_minute": 1.2, "room_wall_s": [50] * 32}
    with pytest.raises(ValueError, match="smoke"):
        lane.deadlines({**sample, field: value})


def test_freeze_through_registered_packet(smoke, monkeypatch):
    import c2_freeze as freeze

    root = smoke.parent
    monkeypatch.setattr(freeze, "ROOT", root)
    monkeypatch.setattr(freeze, "TREE", Path(__file__).resolve().parents[2])
    monkeypatch.setattr(freeze, "NATIVE_MODULES", ())
    monkeypatch.setattr(freeze.packet, "_sides", lambda _: None)
    receipt = publish(smoke)
    inputs = {}
    for name in freeze.INPUTS:
        path = root / name
        path.write_text(name)
        inputs[name] = lane.smoke.digest(path)
    monkeypatch.setattr(freeze, "INPUTS", inputs)
    (root / "models").mkdir()
    manifest = json.loads((freeze.TREE / "server/releases/r57.json").read_bytes())
    for item in manifest["packages"].values():
        (root / "models" / item["basename"]).touch()
    plan, paths = freeze.reservation("fixture", receipt, plan_pin(smoke))
    assert plan["shard_seconds"] == 2120
    assert plan["lane_seconds"] == 53480
    assert Path(lane.packet.__file__).resolve() in paths
    assert Path(lane.smoke.c2_witness.__file__).resolve() in paths
    path = root / "reservation.json"
    path.write_text(json.dumps(plan))
    assert lane.packet._reservation(root, lane.smoke.digest(path)) == plan
    monkeypatch.setattr(lane, "supervise", lambda *_a, **_k: pytest.fail("started"))
    path.write_text(json.dumps({**plan, "shard_seconds": 4000}))
    with pytest.raises(ValueError, match="deadlines"):
        lane.capture(root, lane.smoke.digest(path))
    (root / "exposure.json").write_text("other population")
    with pytest.raises(ValueError, match="clearance"):
        freeze.reservation("fixture", receipt, plan_pin(smoke))


@pytest.mark.parametrize("field", ["room_sha256", "producer_sha256", "runtime_sha256", "reader", "deal_delay_seconds"])
def test_self_consistent_stale_smoke(smoke, field):
    value = "0" * 64
    if field == "reader":
        value = {"path": str(smoke / "source/dev/s171/rt5_udv_strength_packet.py"), "name": "codex", "sha256": value}
    if field == "deal_delay_seconds":
        value = 0.1
    receipt = publish(smoke, drift={field: value})
    with pytest.raises(ValueError, match="workload or source"):
        lane.require_smoke(receipt, plan_pin(smoke))


@pytest.mark.parametrize(
    "marker", ["HOLD", "READOUT.HOLD", "launcher.HOLD", "attempt", "supervisor.claim", "launcher.RELEASE"]
)
def test_old_attempt_or_hold_prevents_new_smoke(smoke, marker):
    prior = smoke.with_name("codex-s217-smoke-v1")
    prior.mkdir()
    (prior / marker).mkdir()
    with pytest.raises(RuntimeError, match="prior smoke"):
        lane.smoke.guard(smoke)


def test_smoke_reservation_must_match_both_review_and_disk(smoke):
    receipt = publish(smoke)
    pin = plan_pin(smoke)
    with pytest.raises(ValueError, match="wrong smoke terminal"):
        lane.require_smoke(receipt, "0" * 64)
    (smoke / "reservation.json").write_text("{}")
    with pytest.raises(ValueError):
        lane.require_smoke(receipt, pin)


def test_completed_smoke_cannot_qualify_fresh_window(smoke):
    old = smoke.with_name("codex-s217-smoke-v2")
    old.mkdir()
    (old / "attempt").mkdir()
    lane.smoke.guard(smoke)
    receipt = publish(smoke, drift={"root": str(old), "window": "s217-c2-3217010000", "seed0": 3217010000})
    with pytest.raises(ValueError, match="workload or source"):
        lane.require_smoke(receipt, plan_pin(smoke))
    (old / "READOUT.HOLD").touch()
    with pytest.raises(RuntimeError, match="held"):
        lane.smoke.guard(smoke)
