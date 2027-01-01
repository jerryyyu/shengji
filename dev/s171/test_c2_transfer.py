import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import c2_busy
import c2_transfer as transfer
import pytest

SERVER = """
import sys, signal, uvicorn, socket
sys.path.insert(0,sys.argv[2])
from c2_transfer import clocked
from pathlib import Path
root = Path(sys.argv[1])
async def app(scope, receive, send):
    if scope['type'] == 'http':
        await send(dict(type='http.response.start',status=200,headers=[]))
        await send(dict(type='http.response.body',body=b'{"ok":true}'))
        return
    assert scope['type'] == 'lifespan'
    await receive()
    await send({'type': 'lifespan.startup.complete'})
    (root/'port').write_text(str(sock.getsockname()[1]))
    await receive()
    for room in ('ABCD','DEFG','HIJK'):
        (root/'logs'/(room+'.jsonl')).write_text(room+'\\n')
    await send({'type': 'lifespan.shutdown.complete'})
signal.signal(signal.SIGINT, lambda *_: None)
sock = socket.socket()
sock.bind(('127.0.0.1',0))
class Server(uvicorn.Server):
    async def startup(self,sockets=None):
        await super().startup(sockets=sockets)
        (root/'port').rename(root/'ready')
Server(uvicorn.Config(clocked(app,root.name))).run(sockets=[sock])
"""


def local(*args):
    return subprocess.check_output(args, text=True, timeout=30)


def test_shutdown_flushes_three_sealed_logs_before_transfer(tmp_path, monkeypatch):
    monkeypatch.setattr(transfer, "ROOT", tmp_path.resolve())
    run_id = "pooled-12345678"
    dest = transfer.directory(run_id)
    with ThreadPoolExecutor(1) as pool:
        command = [sys.executable, "-c", SERVER, str(dest), os.path.dirname(transfer.__file__)]
        handle = pool.submit(transfer.supervise, dest, command, os.environ.copy(), seconds=15)
        deadline = time.monotonic() + 8
        while not (dest / "ready").exists():
            assert not handle.done() and time.monotonic() < deadline
            time.sleep(0.05)
        port = (dest / "ready").read_text()
        url = f"http://127.0.0.1:{port}"
        with pytest.raises(ValueError, match="clock identity"):
            transfer.Transfer("baseline-12345678", local, shutil.copyfile, url=url)
        handoff = transfer.Transfer(run_id, local, shutil.copyfile, url=url)
        assert not list((dest / "logs").iterdir())
        assert abs(handoff.drain_guest()) < 0.2
        handle.result(timeout=5)
    for room in ("ABCD", "DEFG", "HIJK"):
        target = tmp_path / f"{room}.jsonl"
        c2_busy.verify_log(target, handoff.fetch_log(room, target))
        assert target.read_text().strip() == room
    with pytest.raises(ValueError, match="already stopped"):
        handoff.drain_guest()
    with pytest.raises(ValueError, match="repeated"):
        handoff.fetch_log("ABCD", tmp_path / "ABCD.jsonl")
    with pytest.raises(FileExistsError):
        transfer.supervise(dest, command, {}, seconds=1)


@pytest.mark.parametrize(
    ("source", "error"), [("raise SystemExit(7)", RuntimeError), ("import time;time.sleep(10)", TimeoutError)]
)
def test_no_terminal_after_crash_or_timeout(tmp_path, source, error):
    dest = tmp_path / "fixture"
    with pytest.raises(error):
        transfer.supervise(dest, [sys.executable, "-c", source], {}, seconds=0.5)
    assert not (dest / "end.json").exists()


def test_refuse_ambiguous_or_changed_guest_clock():
    assert transfer.Transfer.estimate([(0, 0), (100_000_000, 100_000_000)]) == (0.05, -100_000_000)
    assert transfer.Transfer.estimate([(0, 200_000_000)]) == (0.1, 200_000_000)
    for bounds in ([(0, 200_000_001)], [(0, 1), (100_000_002, 100_000_003)]):
        with pytest.raises(ValueError, match="clock offset"):
            transfer.Transfer.offset(bounds)


def test_refuse_wrong_arm_and_partial_log(tmp_path, monkeypatch):
    monkeypatch.setattr(transfer, "ROOT", tmp_path.resolve())
    run_id = "baseline-12345678"
    dest = transfer.directory(run_id)
    dest.mkdir()
    path = dest / "ABCD.jsonl"
    path.write_bytes(b"unfinished")
    with pytest.raises(ValueError, match="incomplete"):
        transfer.seals(dest)
    (dest / "end.json").write_text(json.dumps({"run_id": "pooled-12345678", "logs": {}}))
    monkeypatch.setattr(transfer.Transfer, "clock", lambda self: [(0, 1)])
    handoff = transfer.Transfer(run_id, local, shutil.copyfile, url="http://127.0.0.1:8888")
    with pytest.raises(ValueError, match="wrong guest"):
        handoff.drain_guest()


def test_controller_binds_arm_and_refuses_incomplete_handoff(monkeypatch, tmp_path):
    import asyncio

    async def incomplete(url, output, *, arm, drain_guest, fetch_log):
        assert arm == c2_busy.Arm(True, "candidate", "pooled-12345678")
        return 0

    monkeypatch.setattr(c2_busy, "drive", incomplete)
    monkeypatch.setattr(transfer.Transfer, "clock", lambda self: [(0, 1)])
    handoff = transfer.Transfer("pooled-12345678", local, shutil.copyfile, url="http://127.0.0.1:8888")
    with pytest.raises(ValueError, match="incomplete handoff"):
        asyncio.run(handoff.drive(tmp_path, "candidate"))


@pytest.mark.parametrize("url", ["http://localhost:8080", "http://127.0.0.1:70000", "https://example.org:80"])
def test_clock_requires_private_proxy(url):
    with pytest.raises(ValueError, match="loopback"):
        transfer.Transfer("baseline-12345678", local, shutil.copyfile, url=url)


def test_collect_seals_only_successful_fresh_output(tmp_path, monkeypatch):
    import asyncio

    monkeypatch.setattr(transfer.Transfer, "clock", lambda self: [(0, 1)] * 3)
    guest = transfer.Transfer("baseline-12345678", local, shutil.copyfile, url="http://127.0.0.1:8888")

    async def drive(output, policy):
        (output / "report.json").write_text("{}")
        (output / "clock.json").write_text("{}")
        return int(policy != "served")

    monkeypatch.setattr(guest, "drive", drive)
    with pytest.raises(ValueError, match="invalid guest workload"):
        asyncio.run(guest.collect(tmp_path, "wrong"))
    with pytest.raises(FileExistsError):
        asyncio.run(guest.collect(tmp_path, "served"))
    root = tmp_path / "fresh"
    root.mkdir()
    assert asyncio.run(guest.collect(root, "served")) == transfer.arm_seal(root / guest.dest.name)


def _timing_log(room, fault):
    from test_c2_busy import _room_events

    rows = list(_room_events(room, True))
    for row in rows:
        if fault == "no_bury" and row.get("phase") == "bury":
            row["acted"] = False
        if row.get("phase") == "declare" and fault in {"final_only", "unknown_final"}:
            row["final"] = True if fault == "final_only" else None
    return "".join(json.dumps(row) + "\n" for row in rows).encode()


@pytest.mark.parametrize("fault", ["no_bury", "final_only", "unknown_final", None])
def test_capacity_success_must_cover_timing_before_arm_seal(tmp_path, monkeypatch, fault):
    import asyncio
    from hashlib import sha256

    from scripts import ladder_capacity_bench as bench
    from test_c2_busy import _busy_report

    name = "pooled-fixture10000"
    report = _busy_report(True)
    report.update(run_id=name, model={})
    logs = {room["room"]: _timing_log(room, fault) for room in report["per_room"]}

    async def run(args):
        for room in report["per_room"]:
            room.update(bench.room_timings(tmp_path / name / "logs", room["room"], 100, elapsed=600))
        return bench.finish(report, bench.Floors(), tmp_path / name / "report.json")

    monkeypatch.setattr(bench, "run", run)
    monkeypatch.setattr(transfer.Transfer, "clock", lambda self: [(0, 0)] * 3)
    arm = transfer.Transfer(name, None, None, url="http://127.0.0.1:8888")

    def drain():
        arm.stopped = True
        arm.end = arm.start
        return 0

    def fetch(room, path):
        path.write_bytes(logs[room])
        return sha256(logs[room]).hexdigest()

    monkeypatch.setattr(arm, "drain_guest", drain)
    monkeypatch.setattr(arm, "fetch_log", fetch)
    if fault:
        with pytest.raises(ValueError, match=r"incomplete phase coverage|invalid queue-inclusive timing"):
            asyncio.run(arm.collect(tmp_path, "pooled"))
        assert not (tmp_path / name / "clock.json").exists()
    else:
        assert asyncio.run(arm.collect(tmp_path, "pooled")) == transfer.arm_seal(tmp_path / name)
    assert json.loads((tmp_path / name / "report.json").read_text())["verdict"] == "VALID"
