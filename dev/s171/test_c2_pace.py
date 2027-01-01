import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import c2_busy
import c2_pace
import pytest
from shengji.api.server import Room
from shengji.engine.round import Round
from test_c2_busy import _bury, _busy_report, _play, _timed


@pytest.mark.parametrize("stall", [0.0, 0.6])
def test_publications_to_three_room_report(tmp_path, monkeypatch, stall):
    observer = c2_pace.Pace()
    publish = observer.observe(AsyncMock())
    log = observer.attach(Room.log_event)
    clock = iter([i / 5 + (stall if i >= 50 else 0) for i in range(100)] + [22.8 + stall])
    monkeypatch.setattr(c2_pace, "time", SimpleNamespace(monotonic=lambda: next(clock)))

    async def deal(room):
        for _ in range(100):
            room.round.deal_next()
            await publish(room)
            await publish(room)

    room = Room(code="ABCD", bot=object(), log_dir=tmp_path)
    room.game = SimpleNamespace(round=Round("2", None), round_no=1)
    asyncio.run(deal(room))
    log(room, "trump", deal_seconds=19.8 + stall)
    row = json.loads((tmp_path / "ABCD.jsonl").read_text())
    assert row["last_card_to_trump_s"] == pytest.approx(3.0)
    assert row["publication_gaps"] == pytest.approx([0.2] * 49 + [0.2 + stall] + [0.2] * 49)
    reports = [_busy_report(False), _busy_report(True)]
    report = reports[1]
    for index, item in enumerate(report["per_room"]):
        name = item["room"]
        rows = [dict(row, room=name, t=t) for t in (0, 100, 601)]
        if index:
            rows[1].update(last_card_to_trump_s=1.0, publication_gaps=[0.2] * 99, deal_seconds=19.8)
        rows.append(dict(row, room=name, t=101, publication_gaps=[1]))
        rows.append(
            {
                "e": "bot_timing",
                "phase": "bury",
                "acted": True,
                "t": 105,
                "compute_seconds": 0.4,
                **_bury(),
            }
        )

        rows.extend(
            [
                _play(name),
                {"e": "bot_timing", "phase": "play", "acted": True, "t": 105, "compute_seconds": 0.11, **_timed(name)},
            ]
            * 100
        )
        for call in item["declarations"]:
            call["elapsed_s"] = 0.125
            rows.append(
                {
                    "e": "model_search",
                    "phase": "declare",
                    "event": "completed",
                    "room": name,
                    "t": 2.125,
                    "elapsed_seconds": 0.125,
                    "queue_seconds": call["queue_s"],
                    "final": False,
                    "declare_work": {
                        "model": "d87eed7e",
                        "pool": True,
                        "pool_enabled": True,
                        "target": 64,
                        "completed": 64,
                        "evaluated": True,
                        "reason": None,
                    },
                }
            )
        (tmp_path / f"{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    c2_busy.check_work(tmp_path, report, pooled=True, since=1)
    result = c2_busy.busy_tails(reports, baseline="served", candidate="pooled")
    assert result["timing_bars_met"]
    pace = result["pace_at_trump"]
    assert pace["baseline"]["card_gap_p99_s"] is None
    assert pace["baseline"]["longest_card_gap_p99_s"] is None
    assert pace["baseline"]["last_card_to_trump_p99_s"] is None
    assert pace["candidate"]["last_card_to_trump_n"] == 3
    assert pace["candidate"]["last_card_to_trump_p99_s"] == pytest.approx(2.96)
    assert pace["candidate"]["card_gaps"] == 297
    assert pace["candidate"]["missing_deals"] == 3
    assert pace["candidate"]["card_gap_p99_s"] == pytest.approx(0.2)
    assert pace["candidate"]["longest_card_gap_p99_s"] == pytest.approx(0.2 + 0.98 * stall)
    assert pace["candidate"]["first_to_last_card_p99_s"] == pytest.approx(19.8 + 0.98 * stall)


def test_bury_projection_only_uses_committed_search_and_omits_private_fields():
    ids = _bury()["bury_model_ids"]
    record = {"model_ids": ids, "wide_value": {"k": 64, "worlds": 32, "chosen_index": 7}, "candidates": [[1]]}
    room = SimpleNamespace(bot=SimpleNamespace(last_bury_record=record), closing=False)
    emit = c2_pace.Pace().attach(lambda room, kind, **fields: fields)
    timing = {"phase": "bury", "acted": True}
    assert emit(room, "bot_timing", **timing) == dict(timing, bury_model_ids=ids, bury_wide_k=64, bury_worlds=32)
    stale = dict(timing, acted=False)
    assert emit(room, "bot_timing", **stale) == stale
    room.closing = True
    assert emit(room, "bot_timing", **timing) == timing


@pytest.mark.parametrize("pooled", [False, True])
def test_final_wave_delay_after_last_publication(monkeypatch, tmp_path, pooled):
    import random

    from shengji.api import server
    from shengji.engine.game import Game

    room = Room(code="DECL", game=Game(random.Random(91)), log_dir=tmp_path)
    room.game.start_round()
    room.seats = [server.Seat(str(i), is_bot=True) for i in range(4)]
    observer = c2_pace.Pace()
    now = 0.0

    async def publish(room):
        nonlocal now
        if room.round.phase == "deal" or room.round.phase == "declare":
            now += 0.2

    async def declare(room, seats, *, final=False):
        nonlocal now
        if final:
            now += 1.5
        return True

    monkeypatch.setattr(c2_pace, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(server, "DEAL_DELAY", 0)
    monkeypatch.setattr(server, "ASYNC_DEAL_DECLARES", pooled)
    monkeypatch.setattr(server, "_schedule_async_mid_deal_declare", AsyncMock())
    monkeypatch.setattr(server, "_bot_declares", declare)
    monkeypatch.setattr(server, "broadcast", observer.observe(publish))
    monkeypatch.setattr(server, "kick_bots", lambda _: None)
    monkeypatch.setattr(Room, "log_event", observer.attach(Room.log_event))
    asyncio.run(server.run_deal(room))
    rows = [json.loads(line) for line in (tmp_path / "DECL.jsonl").read_text().splitlines()]
    (trump,) = [row for row in rows if row["e"] == "trump"]
    assert trump["publication_gaps"] == pytest.approx([0.2] * 99)
    assert trump["last_card_to_trump_s"] == pytest.approx(1.7)
