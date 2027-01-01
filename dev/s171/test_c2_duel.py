import json
import os
import socket
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import c2_duel as duel
import pytest


def test_queue(tmp_path, monkeypatch):
    monkeypatch.setattr(duel.screen.smoke.c2_witness, "processes", lambda: {"producer": [42]})
    path = tmp_path.resolve() / "queue.json"
    monkeypatch.setattr(os, "getloadavg", lambda: (8, 8, 50))
    row = {"id": duel.ROOT.name, "launcher": str(duel.SCRIPT), "sha": "token", "state": "released", "kind": "screen"}

    def write(*rows):
        path.write_text(json.dumps({"hosts": {"ultra": rows}}))

    write(row)
    duel.admission(path, "token")
    os.utime(path, (1, 1))
    with pytest.raises(ValueError):
        duel.admission(path, "token")
    for rows in [
        [row, row],
        [dict(row, state="prepared")],
        [dict(row, blocked_on="hold")],
        [dict(row, id="other")],
        [dict(row, sha="other")],
        [dict(row, launcher="other")],
        [row, {"state": "running", "filler": True}],
    ]:
        write(*rows)
        with pytest.raises(ValueError):
            duel.admission(path, "token")
    write(row)
    for load in ((8.01, 1, 1), (1, 8.01, 1)):
        monkeypatch.setattr(os, "getloadavg", lambda load=load: load)
        with pytest.raises(ValueError, match="busy Ultra"):
            duel.admission(path, "token")


def test_attempt(tmp_path, monkeypatch):
    root = tmp_path.resolve() / duel.ROOT.name
    (root / "attempt").mkdir(parents=True)
    lock = root.parent / ".claude-host.lock"
    lock.mkdir()
    (lock / "owner").write_text(f"42 {root.name} now")
    (root / "launcher.RELEASE").write_text("token")
    monkeypatch.setenv("C2_OWNER", "43")
    monkeypatch.setattr(os, "getpriority", lambda *_: 19)
    with pytest.raises(ValueError):
        duel.check_attempt(root, "token")
    monkeypatch.setenv("C2_OWNER", "42")
    with pytest.raises(ValueError):
        duel.check_attempt(root, "wrong")
    duel.check_attempt(root, "token")
    with pytest.raises(FileExistsError):
        duel.check_attempt(root, "token")


def test_ceiling(monkeypatch):
    result = {"room_wall_s": [10] * 32, "rooms_per_worker_minute": 6}
    monkeypatch.setattr(duel.screen, "require_smoke", lambda *_: result)
    plan = dict(duel.screen.deadlines(result), smoke_receipt_sha256="pin", smoke_reservation_sha256="plan")
    assert duel.ceiling(plan) == 25 * 520 + 480
    plan["lane_seconds"] += 1
    with pytest.raises(ValueError):
        duel.ceiling(plan)


@pytest.mark.parametrize("gate", ["ok", "hold", "wrong", "inherited", "unsupported"])
@pytest.mark.parametrize("wrapper", ["duel", "smoke"])
def test_wrapper(tmp_path, gate, wrapper):
    fleet = tmp_path.resolve() / "fleet"
    root = fleet / (duel.ROOT if wrapper == "duel" else duel.screen.smoke.ROOT).name
    source = root / "source"
    local = Path(__file__).resolve().parent
    script = source / f"dev/s171/c2_{wrapper}.sh"
    script.parent.mkdir(parents=True)
    lib = Path("server/scripts/lanes/lane_lib.sh")
    (source / lib).parent.mkdir(parents=True)
    (source / lib).write_bytes((local.parents[1] / lib).read_bytes())
    text = (
        (local / script.name)
        .read_text()
        .replace(str(duel.ROOT.parent), str(fleet))
        .replace("/Users/jeryyu/Projects/shengji/server/.venv/bin/python", sys.executable)
        .replace(duel.HOST, socket.gethostname())
    )
    script.write_text(
        text.replace("clean_source() {", "clean_source() { return 0;")
        .replace("guard lane_require_registered_seeds 3217000000 3920", ":")
        .replace("guard lane_require_registered_seeds 3217020000 16", ":")
        .replace("LANE_MIN_FREE_GIB=40", "LANE_MIN_FREE_GIB=1")
    )
    script.with_suffix(".py").write_text("""import sys,os,pathlib
if sys.argv[1]=='ceiling': print(15)
if sys.argv[1]=='capture':
    priority = os.getpriority(os.PRIO_PROCESS,0)
    pathlib.Path('worker.nice').write_text(str(priority))
    assert priority == 19
    owner = pathlib.Path('../.claude-host.lock/owner').read_text().split()
    assert owner[1] == pathlib.Path.cwd().name
    import hashlib
    assert owner[0] == os.environ['C2_OWNER']
    assert os.environ['C2_PLAN_SHA'] == hashlib.sha256(pathlib.Path('reservation.json').read_bytes()).hexdigest()
    assert os.environ['LANE_ARMED_ID']==pathlib.Path('launcher.RELEASE').read_text().strip()
    pathlib.Path('terminal.json').write_text('{}')
""")
    (root / "reservation.json").write_bytes(b"{}")
    (root / "pins").write_text(f"{sha256(b'{}').hexdigest()}  {root}/reservation.json\n")

    if gate == "unsupported":
        script.write_text(script.read_text().replace("print(os.getpriority(os.PRIO_PROCESS, 0))", "print(20)"))

    def run(mode):
        command = ["/bin/bash", str(script), mode]
        if gate == "inherited":
            setup = "import os,sys; os.setpriority(os.PRIO_PROCESS,0,19); os.execv(sys.argv[1],sys.argv[1:])"
            command = [sys.executable, "-I", "-c", setup, *command]
        return subprocess.run(
            check=False,
            args=command,
            env={"HOME": str(tmp_path)},
            text=True,
            capture_output=True,
            timeout=25,
        )

    identity = run("identity")
    assert identity.returncode == 0, identity
    (root / "launcher.RELEASE").write_text("wrong" if gate == "wrong" else identity.stdout)
    if gate == "hold":
        (root / "HOLD").touch()
    if gate == "unsupported":
        for mode in ("detach", "execute"):
            refused = run(mode)
            assert refused.returncode == 6 and "unsupported parent" in refused.stderr
        assert all(not (root / name).exists() for name in ("supervisor.log", "supervisor.claim", "attempt"))
        return
    result = run("execute")
    success = gate in ("ok", "inherited")
    if success:
        assert (root / "worker.nice").read_text() == "19"
    assert (result.returncode == 0) == success, result
    assert (root / "terminal.json").exists() == success
    assert not (fleet / ".claude-host.lock").exists()


def test_dispatch(tmp_path, monkeypatch):
    root = tmp_path.resolve() / duel.ROOT.name
    root.mkdir()
    monkeypatch.chdir(root)
    monkeypatch.setattr(duel, "ROOT", root)
    monkeypatch.setattr(duel.socket, "gethostname", lambda: duel.HOST)
    monkeypatch.setattr(duel, "require_all_native", lambda _: None)
    monkeypatch.setattr(duel.screen.smoke, "ROOT", tmp_path / "smoke")
    monkeypatch.setattr(
        duel.subprocess,
        "check_output",
        lambda cmd, **kw: f"1 0 launchd\n{os.getpid()} 0 python" if cmd[0] == "/bin/ps" else "head",
    )
    monkeypatch.delenv("SHENGJI_ALLOW_PURE", raising=False)
    monkeypatch.setenv("C2_PLAN_SHA", "plan")
    monkeypatch.setenv("LANE_ARMED_ID", "token")
    monkeypatch.setenv("C2_OWNER", "42")
    monkeypatch.setattr(os, "getpriority", lambda *_: 19)
    monkeypatch.setattr(os, "getloadavg", lambda: (1, 1, 1))
    result = {"room_wall_s": [10] * 32, "rooms_per_worker_minute": 6}
    monkeypatch.setattr(duel.screen, "require_smoke", lambda *_: result)
    plan = {
        "host": duel.HOST,
        "reader": {"name": "codex"},
        "head": "head",
        "smoke_receipt_sha256": "pin",
        "smoke_reservation_sha256": "plan",
        **duel.screen.deadlines(result),
    }
    monkeypatch.setattr(duel.screen.packet, "_reservation", lambda *_: plan)
    calls = []
    monkeypatch.setattr(duel.screen, "capture", lambda *args: calls.append(args))
    row = {"id": root.name, "launcher": str(duel.SCRIPT), "sha": "token", "state": "released", "kind": "screen"}
    (root / "queue.json").write_text(json.dumps({"hosts": {"ultra": [row]}}))
    (root / "attempt").mkdir()
    lock = root.parent / ".claude-host.lock"
    lock.mkdir()
    (lock / "owner").write_text(f"42 {root.name} now")
    (root / "launcher.RELEASE").write_text("token")
    monkeypatch.setenv("LANE_MAX_SECONDS", "1")
    with pytest.raises(ValueError, match="deadline"):
        duel.main("capture")
    monkeypatch.setenv("LANE_MAX_SECONDS", str(plan["lane_seconds"]))
    duel.main("guard")
    assert not calls
    with monkeypatch.context() as conflict:
        sample = f"1 0 launchd\n{os.getpid()} 0 python\n73 0.2 python bots.py https://shengji-ladder-load-1222.fly.dev/api/ladder"
        conflict.setattr(subprocess, "check_output", lambda cmd, **kw: sample if cmd[0] == "/bin/ps" else "head")
        with pytest.raises(ValueError, match="busy Ultra"):
            duel.main("capture")
        assert not calls
    duel.main("capture")
    assert calls == [(root, "plan")]
