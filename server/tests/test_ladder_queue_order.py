"""The line for a ladder table: who is seated first, what sends a bot to the
end, and what lets it keep its place."""
from __future__ import annotations

from shengji.ladder.matchmaker import KEEP_PLACE_S
from tests.ladder_routes_helpers import ONE_TABLE, TWO_TABLES, Env, answer_until
from tests.ladder_table_helpers import settle
from tests.test_ladder_matchmaker import _mm, _queue
from tests.test_ladder_routes import run

IPS = {name: f"198.51.{i}.1" for i, name in enumerate(("Ann", "Bob", "Cat", "Dan", "Eve", "Fay"))}


async def _line(env: Env) -> dict[str, int | None]:
    return {name: (await env.call("GET", "/bots/me", bot=name, ip=IPS[name])).json()["queue"]["position"]
            for name in env.keys}


def test_the_longest_waiting_new_bots_are_seated_first(tmp_path):
    for seed in range(20):
        mm = _mm(tmp_path, seed, max_tables=2)
        _queue(mm, {f"b{i}": {f"n{i}"} for i in range(12)})
        for i in range(12):
            entry = mm.queue[f"b{i}"]
            entry.since, entry.played = 100.0 - i, i >= 9      # b8 waited longest of the new, b11 of all
        assert [mm.position(f"b{i}") for i in (8, 0, 11, 9)] == [1, 9, 10, 12]
        plans = mm.plan()
        assert sorted(b for p in plans for b in p.remote) == [f"b{i}" for i in range(1, 9)]
        assert {len(p.remote) for p in plans} == {4}
        assert mm.position("b0") == 1 and mm.position("b8") is None


def test_a_finished_bot_goes_behind_the_ones_that_have_not_played(tmp_path):
    async def body(env: Env) -> None:
        await env.queued("Ann", IPS["Ann"])
        assert await _line(env) == {"Ann": 1}
        [table] = await env.ladder.mm.tick()
        await answer_until(env, table, lambda: table.game.round_no == 2)
        for name in ("Bob", "Cat", "Dan", "Eve", "Fay"):
            env.clock.t += 1
            await env.queued(name, IPS[name])
        assert await _line(env) == {"Ann": None, "Bob": 1, "Cat": 2, "Dan": 3, "Eve": 4, "Fay": 5}
        await env.drive(lambda: table.status != "active")      # Ann goes silent and forfeits
        await settle()
        for name in env.keys:
            await env.call("GET", "/games/active", bot=name, ip=IPS[name])
        assert await _line(env) == {"Ann": 6, "Bob": 1, "Cat": 2, "Dan": 3, "Eve": 4, "Fay": 5}
        [table] = await env.ladder.mm.tick()
        assert {s.name for s in table.seats} == {"Bob", "Cat", "Dan", "Eve"}
        assert await _line(env) == {"Ann": 2, "Bob": None, "Cat": None, "Dan": None, "Eve": None, "Fay": 1}

    run(tmp_path, body, ONE_TABLE)


def test_a_forfeit_sends_the_others_straight_back_without_a_strike(tmp_path):
    async def body(env: Env) -> None:
        mm = env.ladder.mm
        for name in ("Ann", "Bob"):
            await env.queued(name, IPS[name])
        [table] = await mm.tick()
        silent = next(s for s, info in enumerate(table.seats) if info.name == "Bob")
        for at in range(1, 400):      # Ann keeps polling, Bob has closed its laptop
            if table.status != "active":
                break
            await answer_until(env, table, lambda at=at: env.clock.t >= at * 20, lambda s, _v: s == silent)
            await env.call("GET", "/games/active", bot="Ann", ip=IPS["Ann"])
        await settle()
        assert table.status == "finished" and table.forfeited == {silent} and table.rounds_done == 0
        ann, bob = env.ids["Ann"], env.ids["Bob"]
        assert env.store.forfeits(ann) == (0, None) and env.store.strike_count(ann, 0) == 0
        assert env.store.forfeits(bob)[0] == 1
        # its game never counted, so Ann keeps the place it had; Bob is silent and is not in line
        assert not mm.queue[ann].played and mm.queue[bob].played
        assert await _line(env) == {"Ann": 1, "Bob": None}
        [again] = await mm.tick()
        assert again.game_id != table.game_id and [s.name for s in again.seats if not s.house] == ["Ann"]

    run(tmp_path, body, ONE_TABLE)


def test_a_place_in_line_survives_a_restart_and_a_short_absence_only(tmp_path):
    async def body(env: Env) -> None:
        for name in ("Ann", "Bob", "Cat"):
            env.clock.t += 5
            await env.queued(name, IPS[name])
        env.clock.t += KEEP_PLACE_S - 20
        await env.stop()
        await env.start()
        mm = env.ladder.mm
        for name in ("Cat", "Bob"):
            await env.call("GET", "/games/active", bot=name, ip=IPS[name])
        assert await _line(env) == {"Ann": None, "Bob": 1, "Cat": 2}
        env.clock.t += KEEP_PLACE_S + 1
        for name in ("Cat", "Ann", "Bob"):
            env.clock.t += 5
            await env.call("GET", "/games/active", bot=name, ip=IPS[name])
        assert await _line(env) == {"Cat": 1, "Ann": 2, "Bob": 3}
        mm.paused = True
        assert mm.position(env.ids["Cat"]) is None

    run(tmp_path, body, ONE_TABLE)


def test_a_failed_table_still_counts_as_taken(tmp_path, monkeypatch):
    async def body(env: Env) -> None:
        def refuse(_row):
            raise OSError("round write failed")

        mm = env.ladder.mm
        await env.queued("Ann", IPS["Ann"])
        [failed] = await mm.tick()
        with monkeypatch.context() as patch:
            patch.setattr(env.store, "record_round", refuse)
            await answer_until(env, failed, lambda: False)
        assert failed.status == "failed" and failed._task is not None and failed._task.exception() is not None
        for name in ("Ann", "Bob", "Cat", "Dan"):
            await env.queued(name, IPS[name])
        # one of the two tables is held, and Ann with it, so the other three share the one left
        assert await _line(env) == {"Ann": None, "Bob": 1, "Cat": 2, "Dan": 3}
        [table] = await mm.tick()
        assert sorted(s.name for s in table.seats if not s.house) == ["Bob", "Cat", "Dan"]
        # the stored game turns out to have ended: Ann is seated again
        env.store.finish_game(failed.game_id, status="void", result=None, rated=False)
        await env.call("GET", "/games/active", bot="Ann", ip=IPS["Ann"])
        [again] = await mm.tick()
        assert "Ann" in {s.name for s in again.seats} and not mm._failed

    run(tmp_path, body, TWO_TABLES)
