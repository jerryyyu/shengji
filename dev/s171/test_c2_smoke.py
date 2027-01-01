import json
import sys

import pytest

import c2_smoke as lane


@pytest.mark.parametrize("hold", ["HOLD", "READOUT.HOLD", "launcher.HOLD"])
def test_hold_before_any_child(tmp_path, hold):
    (tmp_path / hold).touch()
    with pytest.raises(RuntimeError, match="held"):
        lane.supervise(tmp_path, ["never"], 1)
    assert not list(tmp_path.glob("child*"))


def test_forced_child_fault_and_watchdog(tmp_path):
    for case, code, error, seconds in (
        ("fault", "raise SystemExit(7)", RuntimeError, 10),
        ("hung", "import time;time.sleep(30)", TimeoutError, 0),
    ):
        root = tmp_path / case
        root.mkdir()
        with pytest.raises(error):
            lane.supervise(root, [sys.executable, "-c", code], seconds)
        assert not (root / "terminal.json").exists()
        assert len(list(root.glob("child-*.log"))) == 16


def test_one_wave_with_ordered_seals(tmp_path):
    script = """import sys,time,pathlib
root=pathlib.Path(sys.argv[1])
if sys.argv[2]=='--capture':
    (root/('ready-'+sys.argv[-1])).touch()
    while len(list(root.glob('ready-*')))<16:
        time.sleep(0.02)
    print(sys.argv[-1])
else:
    assert sys.argv[2]=='--seal-shards' and sys.argv[3:]==list(map(str,range(16)))
    (root/'terminal.json').touch()
"""
    cmd = [sys.executable, "-c", script, str(tmp_path)]
    lane.supervise(tmp_path, cmd, 20)
    assert (tmp_path / "terminal.json").exists()
    with pytest.raises(FileExistsError):
        lane.supervise(tmp_path, cmd, 20)


def test_queue_tied_to_exact_first_entry(tmp_path):
    path = tmp_path / "queue.json"
    entry = {
        "id": lane.ROOT.name,
        "sha": "exact",
        "state": "released",
        "launcher": str(lane.TREE / "dev/s171/c2_smoke.sh"),
    }
    path.write_text(json.dumps({"hosts": {"ultra": [entry]}}))
    lane.queue(path, "exact")
    with pytest.raises(ValueError):
        lane.queue(path, "wrong")
    path.write_text(json.dumps({"hosts": {"ultra": [entry, {"state": "running"}]}}))
    with pytest.raises(ValueError):
        lane.queue(path, "exact")


@pytest.mark.parametrize("host, alias", [("ultra", False), ("mini", False), ("ultra", True)])
@pytest.mark.parametrize("name", ["codex-s217-smoke-v1", "codex-s217-smoke-v2"])
def test_smoke_requires_prior_retirement(tmp_path, host, alias, name):
    path = tmp_path / "queue.json"
    launch = lane.TREE / "dev/s171/c2_smoke.sh"
    current = {"id": lane.ROOT.name, "state": "released", "sha": "exact", "launcher": str(launch)}
    prior = {
        "id": "other" if alias else name,
        "state": "prepared",
        "blocked_on": "pending retirement",
        "filler": alias,
    }
    if alias:
        prior["launcher"] = str(lane.ROOT.parent / name / "source/dev/s171/c2_smoke.sh")
    hosts = {"ultra": [current], "mini": []}
    hosts[host].append(prior)
    path.write_text(json.dumps({"hosts": hosts}))
    with pytest.raises(ValueError, match="prior smoke still queued"):
        lane.queue(path, "exact")
    hosts[host].remove(prior)
    path.write_text(json.dumps({"hosts": hosts, "history": [prior]}))
    lane.queue(path, "exact")


@pytest.fixture
def admitted(tmp_path, monkeypatch):
    root = tmp_path.resolve() / lane.ROOT.name
    root.mkdir()
    monkeypatch.chdir(root)
    monkeypatch.setattr(lane, "ROOT", root)
    monkeypatch.setattr(sys, "argv", ["c2_smoke.py", "guard"])
    monkeypatch.setattr(lane.socket, "gethostname", lambda: "Jerrys-Mac-Studio.local")
    monkeypatch.delenv("SHENGJI_ALLOW_PURE", raising=False)
    monkeypatch.setattr(lane, "require_all_native", lambda _: None)
    monkeypatch.setattr(
        lane.subprocess,
        "check_output",
        lambda cmd, **kwargs: f"1 0 launchd\n{lane.os.getpid()} 0 python" if cmd[0] == "/bin/ps" else "fixture",
    )
    (root / "reservation.json").write_text(json.dumps({"head": "fixture", "smoke": True}))
    monkeypatch.setenv("LANE_ARMED_ID", "exact")
    entry = {"id": root.name, "sha": "exact", "state": "released", "launcher": str(lane.TREE / "dev/s171/c2_smoke.sh")}
    (root / "queue.json").write_text(json.dumps({"hosts": {"ultra": [entry]}}))
    monkeypatch.setenv("C2_PLAN_SHA", lane.digest(root / "reservation.json"))
    monkeypatch.setenv("C2_OWNER", "42")
    monkeypatch.setattr(lane.os, "getpriority", lambda *_: 19)
    monkeypatch.setattr(lane.os, "getloadavg", lambda: (1, 1, 1))
    lock = root.parent / ".claude-host.lock"
    lock.mkdir()
    (lock / "owner").write_text(f"42 {root.name} extra")
    (root / "launcher.RELEASE").write_text("exact")
    (root / "attempt").mkdir()
    return root


@pytest.mark.parametrize("change", ["reservation", "owner", "release", "queue", "load", "priority", "repeat"])
def test_capture_admission(admitted, monkeypatch, change):
    root = admitted
    calls = []
    monkeypatch.setattr(sys, "argv", ["c2_smoke.py", "capture"])
    monkeypatch.setattr(lane, "supervise", lambda _, command, seconds: calls.append(command))
    if change == "reservation":
        (root / "reservation.json").write_text(json.dumps({"head": "fixture", "smoke": True, "workers": 1}))
    elif change == "owner":
        (root.parent / ".claude-host.lock/owner").write_text(f"99 {root.name}")
    elif change == "release":
        (root / "launcher.RELEASE").write_text("other")
    elif change == "queue":
        lane.os.utime(root / "queue.json", (1, 1))
    elif change == "load":
        monkeypatch.setattr(lane.os, "getloadavg", lambda: (9, 1, 1))
    elif change == "priority":
        monkeypatch.setattr(lane.os, "getpriority", lambda *_: 18)
    else:
        lane.main()
        (command,) = calls
        assert command[command.index("--reservation-sha256") + 1] == lane.os.environ["C2_PLAN_SHA"]
        calls.clear()
    with pytest.raises((ValueError, FileExistsError)):
        lane.main()
    assert not calls


@pytest.mark.parametrize("load", [(8.01, 1, 1), (1, 8.01, 1), (8, 8, 50)])
def test_smoke_guard_load(admitted, monkeypatch, load):
    monkeypatch.setattr(lane.os, "getloadavg", lambda: load)
    if load == (8, 8, 50):
        lane.main()
    else:
        with pytest.raises(ValueError, match="Ultra load ceiling"):
            lane.main()


@pytest.mark.parametrize("action", ["stage", "guard", "capture"])
def test_light_ladder_load_blocks_before_writes(admitted, monkeypatch, action):
    sample = f"1 0 launchd\n{lane.os.getpid()} 0 python\n73 0.1 python humans_seeded.py --url https://shengji-ladder-load-1222.fly.dev"
    monkeypatch.setattr(lane.subprocess, "check_output", lambda cmd, **kw: sample if cmd[0] == "/bin/ps" else "fixture")
    monkeypatch.setattr(sys, "argv", ["c2_smoke.py", action])
    calls = []
    monkeypatch.setattr(lane, "stage", lambda *_: calls.append("stage"))
    monkeypatch.setattr(lane, "supervise", lambda *_: calls.append("capture"))
    with pytest.raises(ValueError, match="Ultra"):
        lane.main()
    assert not calls and not (admitted / "attempt/capture").exists()
