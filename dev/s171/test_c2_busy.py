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
