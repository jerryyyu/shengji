"""A ladder match rebuilt from its action log: killed anywhere, even
between a log write and its apply, it goes on exactly as if never stopped;
a lost acknowledgement is answered again; a final write that failed is
retried; and a log that does not fit the game is refused."""
from __future__ import annotations

import asyncio
import random
import sqlite3
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from shengji.ladder.house import house_bot
from shengji.ladder.store import ActionRow
from shengji.ladder.table import AUTO_FORFEIT, AUTO_TIMEOUT, LadderError, LadderTable, Runtime, TableConfig
from tests.ladder_table_helpers import (VirtualClock, _final_turn, _log, _new, _play_out, _state, drive, inline_db,
                                        seeded_policy, settle, _resume)

# ----------------------------------------------------------------- resume
def _uninterrupted(tmp: Path, remote: tuple[int, ...], start: str) -> tuple[list[ActionRow], tuple[object, ...]]:
    table, clock = _new(tmp, remote=remote, config=TableConfig(start_level=start))

    async def main() -> None:
        await _play_out(table, clock)

    asyncio.run(main())
    return _log(table), _state(table)


def _killed_and_resumed(tmp: Path, remote: tuple[int, ...], start: str, *, kill_at: int,
                        run_db: Any = inline_db) -> tuple[list[ActionRow], tuple[object, ...], int]:
    table, clock = _new(tmp, remote=remote, config=TableConfig(start_level=start), run_db=run_db)

    async def first() -> None:
        await _play_out(table, clock, until=lambda: table.rev >= kill_at or table.status != "active")

    asyncio.run(first())
    killed_rev = table.rev
    store = table._rt.store
    row = store.game(table.game_id)
    assert row is not None and row.status == "active"
    clock2 = VirtualClock()
    again = LadderTable.resume(Runtime(store, clock2, inline_db), table.game_id, house_bot)
    assert again.replaying or not store.actions(table.game_id)

    async def second() -> None:
        await _play_out(again, clock2)

    asyncio.run(second())
    return _log(again), _state(again), killed_rev


@pytest.mark.parametrize("remote", [(0, 1, 2, 3), (1, 2)])
def test_a_game_killed_anywhere_resumes_bit_identically(tmp_path, remote):
    want_log, want_state = _uninterrupted(tmp_path / "whole", remote, "K")
    assert want_state[1] == "finished"
    rng = random.Random(7)
    # the last few revs can pass without a pause to stop at
    points = sorted(rng.sample(range(2, int(want_state[0] * 0.9)), 6))
    for kill_at in points:
        got_log, got_state, killed = _killed_and_resumed(tmp_path / f"k{kill_at}", remote, "K", kill_at=kill_at)
        assert killed >= kill_at
        assert got_log == want_log, kill_at
        assert got_state == want_state, kill_at


def test_a_kill_after_the_write_and_before_the_apply_resumes_from_the_log(tmp_path):
    want_log, want_state = _uninterrupted(tmp_path / "whole", (0, 2), "K")
    # a write of a remote seat's answer, then of a house seat's move
    for n, seat in ((len(want_log) // 2, 0), (len(want_log) // 3, 1)):
        nth = next(i for i, r in enumerate(want_log) if i >= n and r.seat == seat)
        died: list[int] = []

        async def dies_after_write[T](fn: Callable[[], T], nth: int = nth, died: list[int] = died) -> T:
            out = fn()
            args = getattr(fn, "args", ())
            if args and isinstance(args[0], ActionRow) and args[0].seq == nth and not died:
                died.append(nth)
                raise asyncio.CancelledError
            return out

        got_log, got_state, _ = _killed_and_resumed(tmp_path / f"k{seat}", (0, 2), "K", kill_at=10**9,
                                                    run_db=dies_after_write)
        assert died == [nth]
        assert got_log == want_log
        assert got_state == want_state


def test_a_deadline_open_at_the_kill_starts_afresh_on_resume(tmp_path):
    table, clock = _new(tmp_path, remote=(2,))

    def waiting(t: LadderTable) -> bool:
        return t.game.round is not None and t.deadline_ms(2) is not None

    async def first() -> None:
        table.start()
        await drive(clock, lambda: waiting(table))
        await table.stop()

    asyncio.run(first())
    assert [r for r in _log(table) if r.seat == 2] == []
    clock2 = VirtualClock()
    clock2.t = 1000.0
    again = LadderTable.resume(Runtime(table._rt.store, clock2, inline_db), table.game_id, house_bot)

    async def second() -> None:
        again.start()
        await drive(clock2, lambda: waiting(again))
        assert again.deadline_ms(2) == 30_000
        await drive(clock2, lambda: any(r.seat == 2 for r in _log(again)))
        await again.stop()

    asyncio.run(second())
    row = next(r for r in _log(again) if r.seat == 2)
    assert row.auto == AUTO_TIMEOUT
    assert clock2.t == 1030.0
    assert again.rev > table.rev


def test_an_acknowledgement_lost_at_a_restart_is_answered_again(tmp_path):
    table, clock = _new(tmp_path, remote=(0, 1))

    async def first() -> tuple[int, dict[str, Any]]:
        table.start()
        await drive(clock, lambda: _final_turn(table, 0))
        rev = table.rev
        reply = await table.submit(0, rev, {"type": "pass"})
        await table.stop()
        return rev, reply

    rev, reply = asyncio.run(first())
    again, clock2 = _resume(table)

    async def second() -> None:
        again.start()
        await drive(clock2, lambda: _final_turn(again, 1))
        assert await again.submit(0, rev, {"type": "pass"}) == {**reply, "duplicate": True}
        with pytest.raises(LadderError):
            await again.submit(0, rev, {"type": "declare", "cards": ["BJ", "BJ"]})
        await again.stop()

    asyncio.run(second())


def test_a_mid_deal_declaration_at_an_older_rev_is_answered_again_after_a_restart(tmp_path):
    for secret in range(40):
        table, clock = _new(tmp_path / str(secret), remote=(0, 1, 2, 3), secret=bytes([secret]) * 32)

        def holder(t: LadderTable = table) -> int | None:
            rnd = t.game.round
            if rnd is None or rnd.phase != "deal" or t.rev <= t._declare_rev + 1:
                return None
            return next((s for s in range(4) if rnd.declare_options(s)), None)

        async def first(t: LadderTable = table, c: VirtualClock = clock,
                        holder: Callable[[], int | None] = holder) -> tuple[int, int, dict[str, Any]] | None:
            t.start()
            await drive(c, lambda: holder() is not None or t.game.round_no > 1)
            seat = holder()
            if seat is None:
                await t.stop()
                return None
            old = t._declare_rev
            assert old < t.rev
            reply = await t.submit(seat, old, {"type": "declare", "cards": t.game.round.declare_options(seat)[0]})
            await t.stop()
            return seat, old, reply

        got = asyncio.run(first())
        if got is not None:
            break
    else:
        pytest.fail("no seed gave a seat a declaration during the deal")
    seat, old, reply = got
    row = next(r for r in _log(table) if r.kind == "declare")
    assert row.req_rev == old < row.rev
    action = {"type": "declare", "cards": list(row.cards)}
    again, clock2 = _resume(table)

    async def second() -> None:
        again.start()
        await drive(clock2, lambda: not again.replaying)
        assert await again.submit(seat, old, action) == {**reply, "duplicate": True}
        await again.stop()

    asyncio.run(second())


def _fails_on(name: str) -> Any:
    async def run_db[T](fn: Callable[[], T]) -> T:
        if getattr(getattr(fn, "func", None), "__name__", "") == name:
            raise sqlite3.OperationalError("disk I/O error")
        return fn()

    return run_db


def _finish_fails(tmp: Path) -> LadderTable:
    table, clock = _new(tmp, config=TableConfig(start_level="K"), run_db=_fails_on("finish_game"))

    async def main() -> None:
        task = table.start()
        await drive(clock, task.done)
        with pytest.raises(sqlite3.OperationalError):
            task.result()

    asyncio.run(main())
    assert table.status == "failed"
    row = table._rt.store.game(table.game_id)
    assert row is not None and row.status == "active" and row.result is None
    return table


def test_a_failed_final_write_leaves_the_game_active_and_resume_finishes_it(tmp_path):
    want_log, want_state = _uninterrupted(tmp_path / "whole", (), "K")
    table = _finish_fails(tmp_path / "f")
    assert _log(table) == want_log
    again, clock2 = _resume(table)

    async def second() -> None:
        await _play_out(again, clock2)

    asyncio.run(second())
    assert _log(again) == want_log
    assert _state(again) == want_state
    row = again._rt.store.game(again.game_id)
    assert row is not None and row.status == "finished" and row.rated


def test_a_log_row_past_the_end_of_the_game_is_refused(tmp_path):
    table = _finish_fails(tmp_path)
    log = _log(table)
    table._rt.store.append_action(replace(log[-1], seq=len(log), rev=table.rev + 5, req_rev=None))
    again, clock2 = _resume(table)

    async def second() -> None:
        task = again.start()
        await drive(clock2, task.done)
        with pytest.raises(Exception, match="follows the end"):
            task.result()

    asyncio.run(second())
    assert again.status == "failed"
    row = again._rt.store.game(again.game_id)
    assert row is not None and row.status == "void" and not row.rated


def test_resume_refuses_a_log_that_does_not_fit(tmp_path):
    table, clock = _new(tmp_path, remote=(0, 1, 2, 3))

    async def first() -> None:
        await _play_out(table, clock, until=lambda: len(_log(table)) >= 12)

    asyncio.run(first())
    store = table._rt.store
    conn = sqlite3.connect(store.path)
    conn.execute("UPDATE ladder_actions SET rev = rev + 1000 WHERE seq = 3")
    conn.commit()
    conn.close()
    again = LadderTable.resume(Runtime(store, VirtualClock(), inline_db), table.game_id, house_bot)

    async def second() -> None:
        task = again.start()
        await settle()
        assert task.done()
        with pytest.raises(Exception, match="log entry"):
            task.result()

    asyncio.run(second())
    assert again.status == "failed"
    row = store.game(again.game_id)
    assert row is not None and row.status == "void" and not row.rated


def test_a_crash_between_a_forfeit_and_the_result_ends_the_game_on_resume(tmp_path, monkeypatch):
    async def main() -> None:
        whole, clock = _new(tmp_path / "whole", remote=(1, 2))
        await _play_out(whole, clock, lambda _s, _v: None)
        first, start = _new(tmp_path / "split", remote=(1, 2))
        with monkeypatch.context() as patch:
            patch.setattr(first._rt.store, "finish_game", _refuse)
            with pytest.raises(sqlite3.OperationalError):
                await _play_out(first, start, lambda _s, _v: None)
        row = first._rt.store.game(first.game_id)
        assert row is not None and row.status == "active" and first.forfeited
        again, rest = _resume(first)
        await _play_out(again, rest)
        assert _state(again) == _state(whole) and _log(again) == _log(whole) and rest.t == 0
        ended, reference = again._rt.store.game(again.game_id), whole._rt.store.game(whole.game_id)
        assert ended is not None and reference is not None and ended.result == reference.result

    asyncio.run(main())


def _refuse(*_args, **_kwargs):
    raise sqlite3.OperationalError("disk I/O error")


def test_a_forfeit_whose_result_is_briefly_unwritable_still_ends_finished(tmp_path, monkeypatch):
    table, clock = _new(tmp_path, remote=(2,))
    store, tries = table._rt.store, []
    write = store.finish_game

    def flaky(*args, **kwargs):
        tries.append(clock.t)
        if len(tries) < 3:
            raise sqlite3.OperationalError("database is locked")
        write(*args, **kwargs)

    monkeypatch.setattr(store, "finish_game", flaky)
    asyncio.run(_play_out(table, clock, lambda _s, _v: None))
    row = store.game(table.game_id)
    assert table.status == "finished" and len(tries) == 3 and row is not None and row.status == "finished"


def test_a_game_that_played_on_past_a_forfeit_ends_where_its_log_does(tmp_path, monkeypatch):
    """The logs of games that ran before a forfeit ended them."""
    async def main() -> None:
        first, start = _new(tmp_path, remote=(2,))
        remote = first._remote

        async def play_on(seat, kind):
            if seat in first.forfeited:
                await first._shield(first._locked_auto(seat, kind, AUTO_FORFEIT))
            else:
                await remote(seat, kind)

        with monkeypatch.context() as patch:
            patch.setattr(first, "_stop_at_forfeit", lambda: None)
            patch.setattr(first, "_remote", play_on)
            await _play_out(first, start, lambda s, v: seeded_policy(s, v) if v["match"]["round_no"] < 2 else None,
                            until=lambda: first.game.round_no == 4)
        # while it waits to resume, the rounds after the forfeit are not counted
        assert first._rt.store.live_exposure()["b_r2"] == (1, 1)
        again, rest = _resume(first)
        await _play_out(again, rest)
        store = again._rt.store
        row = store.game(again.game_id)
        assert rest.t == 0 and row is not None and row.status == "finished" and row.result is not None
        assert (row.result["rounds"], row.result["winner_team"], row.result["forfeited"]) == (3, None, [2])
        assert [r.round_no for _, r in store.rated_rounds()] == [1]

    asyncio.run(main())
