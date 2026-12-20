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
import sys, signal, uvicorn
from pathlib import Path
root = Path(sys.argv[1])
async def app(scope, receive, send):
    assert scope['type'] == 'lifespan'
    await receive()
    await send({'type': 'lifespan.startup.complete'})
    (root/'ready').touch()
    await receive()
    for room in ('ABCD','DEFG','HIJK'):
        (root/'logs'/(room+'.jsonl')).write_text(room+'\\n')
    await send({'type': 'lifespan.shutdown.complete'})
signal.signal(signal.SIGINT, lambda *_: None)
uvicorn.run(app,host='127.0.0.1',port=0)
"""


def local(*args):
    cmd = [sys.executable, *args[1:]] if args[0] == transfer.PYTHON else args
    return subprocess.check_output(cmd, text=True, timeout=30)


def test_shutdown_flushes_three_sealed_logs_before_transfer(tmp_path, monkeypatch):
    monkeypatch.setattr(transfer, "ROOT", tmp_path.resolve())
    run_id = "pooled-12345678"
    dest = transfer.directory(run_id)
    with ThreadPoolExecutor(1) as pool:
        command = [sys.executable, "-c", SERVER, str(dest)]
        handle = pool.submit(transfer.supervise, dest, command, os.environ.copy(), seconds=15)
        deadline = time.monotonic() + 8
        while not (dest / "ready").exists():
            assert not handle.done() and time.monotonic() < deadline
            time.sleep(0.05)
        handoff = transfer.Transfer(run_id, local, shutil.copyfile)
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
    for bounds in ([(0, 200_000_001)], [(0, 1), (2, 3)]):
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
    handoff = transfer.Transfer(run_id, local, shutil.copyfile)
    with pytest.raises(ValueError, match="wrong guest"):
        handoff.drain_guest()


def test_controller_binds_arm_and_refuses_incomplete_handoff(monkeypatch, tmp_path):
    import asyncio

    async def incomplete(url, output, *, arm, drain_guest, fetch_log):
        assert arm == c2_busy.Arm(True, "candidate", "pooled-12345678")
        return 0

    monkeypatch.setattr(c2_busy, "drive", incomplete)
    handoff = transfer.Transfer("pooled-12345678", local, shutil.copyfile)
    with pytest.raises(ValueError, match="incomplete handoff"):
        asyncio.run(handoff.drive("http://localhost", tmp_path, "candidate"))
