import json
from types import SimpleNamespace

import c2_busy
import pytest
from scripts import ladder_capacity_bench as bench
from shengji.api import server


@pytest.mark.parametrize("pooled", [False, True])
def test_guest_work_joins_queue_inclusive_three_room_timings(tmp_path, pooled):
    report = {"elapsed_s": 10, "per_room": []}
    bot = SimpleNamespace(last_declare_record=None)
    for name in ("ABC", "DEF", "GHI"):
        rows = []

        def log(kind, rows=rows, name=name, **fields):
            rows.append(dict(e=kind, room=name, t=100 + fields["elapsed_seconds"], **fields))

        emit = c2_busy.observe(server._declare_logger)(SimpleNamespace(log_event=log), 1, bot, final=False)
        emit("queued", elapsed_seconds=0)
        emit("running", elapsed_seconds=0.04)
        bot.last_declare_record = {
            "model_ids": {"value": "d87eed7e" if pooled else "f4f4127e"},
            "evaluated": True,
            "fallback_reason": None,
            "worlds": 64,
            "worlds_completed": 64,
            "world_pool_reused": pooled,
        }
        emit("completed", elapsed_seconds=0.14)
        rows.append({"e": "bot_timing", "acted": True, "phase": "play", "t": 102, "compute_seconds": 0.1})
        path = tmp_path / f"{name}.jsonl"
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        room = bench.room_timings(tmp_path, name, 99, elapsed=10)
        assert room["declarations"][0]["queue_s"] == 0.04
        assert room["declarations"][0]["elapsed_s"] == 0.14
        report["per_room"].append(dict(room=name, **room))
    c2_busy.check_work(tmp_path, report, pooled=pooled, since=99)
    for field, value in (("pool", not pooled), ("complete", False), ("model", "wrong")):
        changed = json.loads(json.dumps(rows))
        changed[2]["declare_work"][field] = value
        path.write_text("".join(json.dumps(row) + "\n" for row in changed))
        with pytest.raises(ValueError, match="wrong declaration"):
            c2_busy.check_work(tmp_path, report, pooled=pooled, since=99)
    report["per_room"].pop()
    with pytest.raises(ValueError, match="three distinct"):
        c2_busy.check_work(tmp_path, report, pooled=pooled, since=99)


@pytest.mark.parametrize("corrupt", [False, True])
def test_three_clients_share_one_drain_and_verified_clock(monkeypatch, tmp_path, corrupt):
    import asyncio
    import hashlib

    calls = []

    def drain():
        calls.append("stop")
        return 1.0

    def transfer(name, path):
        calls.append(name)
        terminal = {
            "e": "model_search",
            "phase": "declare",
            "event": "completed",
            "t": 102,
            "elapsed_seconds": 0.14,
            "queue_seconds": 0.02,
            "room": name,
            "final": False,
            "declare_work": {"pool": True, "complete": True, "model": "d87eed7e"},
        }
        play = {"e": "bot_timing", "phase": "play", "acted": True, "compute_seconds": 0.04, "t": 102}
        body = (json.dumps(terminal) + "\n" + json.dumps(play) + "\n").encode()
        path.write_bytes(body)
        return "0" * 64 if corrupt else hashlib.sha256(body).hexdigest()

    async def run(args):
        assert args.rooms == 3 and args.arm == "off" and args.seconds == 600
        rooms = [
            dict(room=name, **bench.room_timings(tmp_path / "logs", name, 100, elapsed=600))
            for name in ("ABCD", "DEFG", "HIJK")
        ]
        return bench.finish({"per_room": rooms, "elapsed_s": 600, "run_id": "arm", "expect_bot": "policy"}, None, None)

    monkeypatch.setattr(bench, "run", run)
    monkeypatch.setattr(bench, "finish", lambda report, *_: report["guest_start"])
    task = c2_busy.drive(
        "http://localhost", tmp_path, arm=c2_busy.Arm(True, "policy", "arm"), drain_guest=drain, fetch_log=transfer
    )
    if corrupt:
        with pytest.raises(ValueError, match="seal"):
            asyncio.run(task)
        assert calls == ["stop", "ABCD"]
    else:
        assert asyncio.run(task) == 101
        assert calls == ["stop", "ABCD", "DEFG", "HIJK"]
