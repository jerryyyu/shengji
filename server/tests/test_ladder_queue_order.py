"""The line for a ladder table: who is seated first, what sends a bot to the
end, and what lets it keep its place. Then which bots meet: a short wait for
one another, exhibitions between bots of one network, and the model places
kept for bots that need partners."""
from __future__ import annotations

import asyncio
import json
import random
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast

import pytest

from shengji.ladder import TABLES, exposure
from shengji.ladder.config import R56_BOT
from shengji.ladder.matchmaker import MEET_WAIT_S
from shengji.ladder.seating import KEEP_PLACE_S, Plan
from shengji.ladder.store import GameRow, GameSpec, LadderStore, RoundRow
from tests.ladder_routes_helpers import ONE_TABLE, SETTINGS, TWO_TABLES, Env, answer_until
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
        # the stored game turns out to have ended: Ann waits a little for the others, then is seated again
        env.store.finish_game(failed.game_id, status="void", result=None, rated=False)
        assert await mm.tick() == [] and not mm._failed
        env.clock.t += MEET_WAIT_S
        await env.call("GET", "/games/active", bot="Ann", ip=IPS["Ann"])
        [again] = await mm.tick()
        assert "Ann" in {s.name for s in again.seats} and not mm._failed

    run(tmp_path, body, TWO_TABLES)


# ------------------------------------------------- which bots meet
NOW = 1000.0


def _ranked(mm, *names: str) -> None:
    for name in names:
        entry = mm.queue[name]
        entry.played, entry.rounds, entry.partners, entry.since = True, 100, 2, NOW - MEET_WAIT_S
        entry.stale = False


def _sit(mm, bot_id: str, house: str = "random") -> None:
    """A running table with the bot at seat 0."""
    seats = [SimpleNamespace(bot_id=bot_id, house=False)] + [SimpleNamespace(bot_id=f"h_{house}", house=True)] * 3
    TABLES[f"g_{bot_id}"] = cast(Any, SimpleNamespace(seats=seats))


@pytest.fixture
def no_tables():
    TABLES.clear()
    yield
    TABLES.clear()


def test_waiting_bots_meet_first_and_never_within_a_network(tmp_path):
    # two to three strangers share a table though more are free, and a house bot keeps a seat
    for n, sizes in ((2, [2]), (3, [3]), (4, [1, 3]), (6, [3, 3])):
        mm = _mm(tmp_path, n)
        _queue(mm, {f"b{i}": {f"n{i}"} for i in range(n)})
        plans = mm.plan()
        assert sorted(len(p.remote) for p in plans) == sizes and not any(p.exhibition for p in plans)

    # with no table left, the fourth takes the last seat
    mm = _mm(tmp_path, 1, max_tables=1)
    _queue(mm, {f"b{i}": {f"n{i}"} for i in range(4)})
    [plan] = mm.plan()
    assert not plan.house and sorted(plan.remote) == ["b0", "b1", "b2", "b3"]

    mm = _mm(tmp_path, 1)
    _queue(mm, {f"b{i}": {"same"} for i in range(4)})
    plans = mm.plan()
    assert len(plans) == 4 and all(len(p.remote) == 1 and len(p.house) == 3 for p in plans)


# ----------------------------------------------------------- the wait
@pytest.mark.usefixtures("no_tables")
def test_a_bot_waits_a_little_for_one_it_could_meet(tmp_path):
    mm = _mm(tmp_path, 1)
    _queue(mm, {"a": {"n1"}, "b": {"n2"}})
    a = mm.queue["a"]
    a.played, a.since = True, NOW - MEET_WAIT_S + 1
    _sit(mm, "b")
    assert mm.plan() == [] and not mm._reserved and mm.position("a") == 1
    # the other bot is free: they meet at once
    TABLES.clear()
    [plan] = mm.plan()
    assert sorted(plan.remote) == ["a", "b"] and not plan.exhibition


@pytest.mark.usefixtures("no_tables")
@pytest.mark.parametrize("case", ["waited", "new", "nobody", "silent", "own network"])
def test_a_bot_does_not_wait_when_waiting_could_not_help(tmp_path, case):
    mm = _mm(tmp_path, 1)
    _queue(mm, {"a": {"n1"}, "b": {"n1" if case == "own network" else "n2"}})
    a = mm.queue["a"]
    a.played, a.since = case != "new", NOW - (MEET_WAIT_S if case == "waited" else 1)
    _sit(mm, "b")
    if case == "nobody":
        del mm.queue["b"]
    if case == "silent":
        mm.queue["b"].seen = NOW - 61
    [plan] = mm.plan()
    assert plan.remote == ["a"]


@pytest.mark.usefixtures("no_tables")
def test_bots_that_just_met_look_for_someone_else_first(tmp_path):
    mm = _mm(tmp_path, 1)
    _queue(mm, {b: {f"n{b}"} for b in "abc"})
    for name in "ab":
        entry = mm.queue[name]
        entry.played, entry.last, entry.since = True, "g1", NOW - 1
    # c is free: one of the two meets it, and the other gets a table of its own
    plans = mm.plan()
    assert sorted(len(p.remote) for p in plans) == [1, 2] and not any({"a", "b"} <= set(p.remote) for p in plans)
    # c plays: both wait, then meet again
    mm._reserved.clear()
    mm._forming = 0
    _sit(mm, "c")
    assert mm.plan() == []
    for name in "ab":
        mm.queue[name].since = NOW - MEET_WAIT_S
    [plan] = mm.plan()
    assert sorted(plan.remote) == ["a", "b"]


@pytest.mark.usefixtures("no_tables")
def test_the_only_two_bots_there_meet_again_at_once(tmp_path):
    mm = _mm(tmp_path, 1)
    _queue(mm, {b: {f"n{b}"} for b in "ab"})
    for entry in mm.queue.values():
        entry.played, entry.last, entry.since = True, "g1", NOW - 1
    [plan] = mm.plan()
    assert sorted(plan.remote) == ["a", "b"]


# ------------------------------------------------------- exhibitions
@pytest.mark.usefixtures("no_tables")
def test_ranked_bots_of_one_network_meet_as_opponents_only(tmp_path):
    seats = set()
    for seed in range(60):
        mm = _mm(tmp_path, seed)
        _queue(mm, {"a": {"n1"}, "b": {"n1"}, "c": {"n1"}})
        _ranked(mm, "a", "b", "c")
        plans = mm.plan()
        [shown] = [p for p in plans if p.exhibition]
        assert len(shown.remote) == 2 and len(shown.house) == 2
        x, y = (i for i, s in enumerate(shown.seats) if not s.house)
        assert (y - x) % 2 == 1
        seats |= {x, y}
        # the third plays a rated game of its own
        assert sorted(len(p.remote) for p in plans) == [1, 2]
        assert mm.refusal(shown) is None
        assert mm.refusal(replace(shown, exhibition=False)) == "network"
    assert seats == {0, 1, 2, 3}


@pytest.mark.usefixtures("no_tables")
@pytest.mark.parametrize("change", [{"rounds": 99}, {"partners": 1}, {"exhibited": True}, {"stale": True}])
def test_an_exhibition_needs_both_placements_and_a_rated_game_since_the_last(tmp_path, change):
    mm = _mm(tmp_path, 1)
    _queue(mm, {"a": {"n1"}, "b": {"n1"}})
    _ranked(mm, "a", "b")
    for k, v in change.items():
        setattr(mm.queue["b"], k, v)
    plans = mm.plan()
    assert [len(p.remote) for p in plans] == [1, 1] and not any(p.exhibition for p in plans)


@pytest.mark.usefixtures("no_tables")
def test_a_rated_table_comes_before_an_exhibition(tmp_path):
    mm = _mm(tmp_path, 1)
    _queue(mm, {"a": {"n1"}, "b": {"n1"}, "x": {"n2"}, "y": {"n3"}})
    _ranked(mm, "a", "b")
    plans = mm.plan()
    assert not any(p.exhibition for p in plans)
    assert all(not {"a", "b"} <= set(p.remote) for p in plans)


def _game(store: LadderStore, gid: str) -> GameRow:
    row = store.game(gid)
    assert row is not None
    return row


def _finish(store: LadderStore, gid: str, seats: list[str], *, exhibition: bool = False, fallbacks: int = 0,
            rounds: int = 1) -> None:
    config = {"exhibition": True} if exhibition else {}
    before = store.live_exposure()
    store.create_pending_game(GameSpec(gid, b"s" * 32, config, seats, "test"))
    store.admit_game(gid)
    for round_no in range(1, rounds + 1):
        store.record_round(RoundRow(game_id=gid, round_no=round_no, banker=0, banker_declared=True, trump="S",
                                    attacker_points=0, kitty_points=0, winner_team=0, level_change=1))
    if exhibition:
        assert store.live_exposure() == before       # nor while it runs
    result = {"winner_team": 0, "rounds": 1, "forfeited": [], "house_fallbacks": fallbacks}
    for _ in range(2):      # a repeated write is the same result, not a conflict
        store.finish_game(gid, status="finished", result=result, rated=not fallbacks)


@pytest.mark.usefixtures("no_tables")
def test_an_exhibition_is_never_rated_and_is_named_on_its_card(tmp_path):
    clock = SimpleNamespace(t=1000)
    store = LadderStore(tmp_path / "ladder.db", clock=lambda: clock.t)
    seats = ["a", "b", "h1", "h2"]
    _finish(store, "g1", seats, exhibition=True)
    assert _game(store, "g1").rated is False and not store.rated_rounds() and not store.live_exposure()
    assert store.placement("a") == (0, 0, True) and store.record("a") == {"wins": 0, "losses": 0}
    [card] = store.recent_games("a")
    assert card["exhibition"] is True and card["rated"] is False
    clock.t += 1
    _finish(store, "g2", seats, exhibition=False)
    assert store.placement("a") == (1, 1, False) and _game(store, "g2").rated is True
    assert "exhibition" not in store.recent_games("a")[0]


@pytest.mark.usefixtures("no_tables")
def test_a_malformed_configuration_is_not_an_exhibition(tmp_path):
    store = LadderStore(tmp_path / "ladder.db")
    with store._open() as conn:
        for text, mark in (("{", 0), ("[1]", 0), ('{"exhibition": "1"}', 0), ('{"exhibition": false}', 0),
                           (json.dumps({"exhibition": True}), 1)):
            row = conn.execute(f"SELECT {exposure.EXHIBITION} FROM (SELECT ? AS config_json)", (text,)).fetchone()
            assert row[0] == mark, text


@pytest.mark.usefixtures("no_tables")
def test_an_exhibition_survives_a_restart_and_the_next_game_is_rated(tmp_path):
    async def main() -> None:
        env = await Env(tmp_path).start()
        try:
            await env.queued("Ann", "198.51.100.1")
            await env.queued("Bob", "198.51.100.2")
            mm = env.ladder.mm
            mm.rng = random.Random(3)
            for entry in mm.queue.values():
                entry.rounds, entry.partners, entry.stale = 100, 2, False
            [table] = await mm.tick()
            assert {env.ids["Ann"], env.ids["Bob"]} <= {s.bot_id for s in table.seats}
            await env.stop()
            await env.start()
            [table] = TABLES.values()
            await answer_until(env, table, lambda: table.status != "active")
            game = _game(env.store, table.game_id)
            assert table.status == "finished" and game.rated is False and game.config["exhibition"] is True
            mm = env.ladder.mm
            for name in ("Ann", "Bob"):
                await env.queued(name, "198.51.100.1")
            await mm._refresh_placement()
            assert all(e.exhibited and not e.may_exhibit for e in mm.queue.values())
        finally:
            await env.close()

    asyncio.run(main())


def test_only_a_counted_round_makes_room_for_the_next_exhibition(tmp_path):
    clock = SimpleNamespace(t=1000)
    store = LadderStore(tmp_path / "ladder.db", clock=lambda: clock.t)
    seats = ["a", "b", "h1", "h2"]
    games: list[tuple[str, dict[str, Any], bool]] = [
        ("g1", {}, False), ("g2", {"exhibition": True}, True), ("g3", {"fallbacks": 1}, True),
        ("g4", {"rounds": 0}, True), ("g5", {}, False), ("g6", {"exhibition": True}, True)]
    for gid, options, exhibited in games:
        _finish(store, gid, seats, **options)
        assert store.placement("a")[2] is exhibited, gid
        clock.t += gid != "g4"      # g5 ends in the same second as g4


def test_a_failed_placement_read_allows_no_exhibition_until_one_succeeds(tmp_path, monkeypatch):
    async def main() -> None:
        env = await Env(tmp_path).start()
        try:
            for i, name in enumerate(("Ann", "Bob")):
                await env.queued(name, f"198.51.100.{i + 1}")
            mm = env.ladder.mm
            for entry in mm.queue.values():
                entry.rounds, entry.partners, entry.stale = 100, 2, False
            assert all(e.may_exhibit for e in mm.queue.values())

            def broken(_bot_id: str) -> tuple[int, int, bool]:
                raise OSError("injected")

            for entry in mm.queue.values():
                entry.stale = True
            with monkeypatch.context() as patch:
                patch.setattr(env.store, "placement", broken)
                tables = await mm.tick()
            # both still play, each a rated game of its own
            assert [sum(not s.house for s in t.seats) for t in tables] == [1, 1]
            assert all(e.stale and not e.may_exhibit for e in mm.queue.values())
            await mm._refresh_placement()
            assert not any(e.stale for e in mm.queue.values())
        finally:
            await env.close()

    asyncio.run(main())


def test_a_ban_that_undoes_a_placement_stops_an_exhibition_already_planned(tmp_path):
    async def main() -> None:
        env = await Env(tmp_path).start()
        try:
            for i, name in enumerate(("Ann", "Bob")):
                await env.queued(name, f"198.51.100.{i + 1}")
            assert (await env.register("Cyd", "203.0.113.1")).status_code == 201
            mm, (ann, bob, cy) = env.ladder.mm, (env.ids[n] for n in ("Ann", "Bob", "Cyd"))
            for gid, seats in (("g1", [ann, bob, cy, "h1"]), ("g2", [ann, cy, bob, "h1"])):
                _finish(env.store, gid, seats, rounds=50)
            await mm._refresh_placement()
            assert all(e.may_exhibit for e in mm.queue.values())
            [plan] = mm.plan()
            assert plan.exhibition and set(plan.remote) == {ann, bob}
            await mm.ban(cy, "abuse")
            assert await mm._form(plan) is None
            assert not mm.tables and not mm._reserved and not mm._forming and not env.store.active_game_ids()
            # the next tick reads again, and each plays a rated game of its own
            tables = await mm.tick()
            assert [sum(not s.house for s in t.seats) for t in tables] == [1, 1]
            assert [(e.rounds, e.partners) for e in mm.queue.values()] == [(0, 0), (0, 0)]
        finally:
            await env.close()

    asyncio.run(main())


# ---------------------------------------------- one declared owner
@pytest.mark.usefixtures("no_tables")
def test_listed_bots_of_one_network_meet_in_rated_games_and_only_each_other(tmp_path):
    partners = set()
    for seed in range(60):
        mm = _mm(tmp_path, seed)
        mm.settings = replace(mm.settings, research=frozenset({"a", "b"}))
        _queue(mm, {b: {"n1"} for b in ("a", "b", "c")})
        _ranked(mm, "a", "b", "c")
        together, alone = sorted(mm.plan(), key=lambda p: -len(p.remote))
        assert set(together.remote) == {"a", "b"} and not together.exhibition
        assert alone.remote == ["c"]
        assert mm.refusal(together) is None
        seats = [i for i, s in enumerate(together.seats) if not s.house]
        partners.add(seats[1] - seats[0] == 2)
    assert partners == {True, False}


def test_listed_bots_play_a_rated_game_and_the_ladder_names_them(tmp_path):
    async def main() -> None:
        env = await Env(tmp_path).start()
        try:
            for i in range(3):
                await env.queued(f"Bot{i}", f"198.51.100.{i + 1}")
            mm, ids = env.ladder.mm, sorted(env.ids.values())
            env.ladder.settings = mm.settings = replace(mm.settings, research=frozenset(ids))
            assert (await env.call("GET", "/info")).json()["research"] == ids
            [table] = await mm.tick()
            assert sorted(s.bot_id for s in table.seats if not s.house) == ids
            row = env.store.game(table.game_id)
            assert row is not None and "exhibition" not in row.config
        finally:
            await env.close()

    asyncio.run(main())


@pytest.mark.parametrize("listed_first", [True, False])
def test_listed_bots_are_outside_the_network_cap_and_a_restart_keeps_everyone(tmp_path, listed_first):
    async def body(env: Env) -> None:
        listed, others = [f"Listed{i}" for i in range(4)], [f"Other{i}" for i in range(4)]
        names = listed + others if listed_first else others + listed
        ips = {n: f"198.51.100.{i + 1}" for i, n in enumerate(names)}
        for n in names:
            assert (await env.register(n, f"10.0.{ips[n].split('.')[-1]}.1")).status_code == 201
        research = frozenset(env.ids[n] for n in listed)
        env.settings = env.ladder.settings = env.ladder.mm.settings = replace(env.settings, research=research)
        # joined in the opposite order to registration, which is the order a restart reads them back in
        codes = {n: (await env.call("POST", "/queue", bot=n, ip=ips[n])).status_code for n in reversed(names)}
        assert [codes[n] for n in listed] == [200] * 4
        assert sorted(codes[n] for n in others) == [200, 200, 200, 429]
        queued = {env.ids[n] for n, c in codes.items() if c == 200}
        await env.stop()
        await env.start()
        assert set(env.ladder.mm.queue) == {b.id for b in env.store.queued_bots()} == queued

    run(tmp_path, body)


# ---------------------------------------------- places at model tables
def _model_mm(tmp_path, monkeypatch, cap: int):
    monkeypatch.setenv("SHENGJI_BOT", R56_BOT)
    mm = _mm(tmp_path, 1)
    mm.settings = replace(SETTINGS, house=("heuristic", "r56"), max_model_tables=cap)
    mm.worker = cast(Any, SimpleNamespace(offers=lambda _p: True))
    # seats in order, and a model wherever one is allowed
    mm.rng = cast(Any, SimpleNamespace(sample=lambda _p, _n: [0, 1, 2, 3], choice=lambda xs: xs[-1]))
    return mm


def _models(plan: Plan) -> bool:
    return any(p == "r56" for _, p in plan.house)


@pytest.mark.usefixtures("no_tables")
def test_a_model_place_is_kept_for_a_bot_that_needs_partners(tmp_path, monkeypatch):
    mm = _model_mm(tmp_path, monkeypatch, cap=2)
    _queue(mm, {b: {"n1"} for b in ("needs", "p", "q")})
    _ranked(mm, "p", "q")
    mm.queue["p"].exhibited = True
    # "needs" sits with Heuristic only, so p and q share one place between them
    _sit(mm, "needs", "heuristic")
    assert sorted(_models(p) for p in mm.plan()) == [False, True]


@pytest.mark.usefixtures("no_tables")
def test_a_model_table_seats_models_only_unless_a_bot_needs_partners(tmp_path, monkeypatch):
    mm = _model_mm(tmp_path, monkeypatch, cap=2)
    # the weakest policy wherever one is allowed
    mm.rng = cast(Any, SimpleNamespace(sample=lambda _p, _n: [0, 1, 2, 3], choice=lambda xs: xs[0]))
    _queue(mm, {b: {"n1"} for b in ("needs", "p")})
    _ranked(mm, "p")
    needs, ranked = mm.queue["needs"], mm.queue["p"]
    seated = {name: {p for _, p in mm._seat(group, model_ok=ok).house} for name, group, ok in (
        ("ranked", [ranked], True), ("past the cap", [ranked], False), ("needs partners", [ranked, needs], True))}
    assert seated == {"ranked": {"r56"}, "past the cap": {"heuristic"}, "needs partners": {"heuristic"}}


@pytest.mark.usefixtures("no_tables")
def test_a_model_place_is_not_kept_for_a_bot_that_has_one_or_left(tmp_path, monkeypatch):
    for case in ("has one", "silent", "cooling down"):
        TABLES.clear()
        mm = _model_mm(tmp_path, monkeypatch, cap=2)
        _queue(mm, {b: {"n1"} for b in ("needs", "p")})
        _ranked(mm, "p")
        if case == "has one":
            _sit(mm, "needs", "r56")
        elif case == "silent":
            mm.queue["needs"].seen = NOW - 61
        else:
            mm.queue["needs"].cooldown_until = int(NOW) + 60
        [plan] = mm.plan()
        assert plan.remote == ["p"] and _models(plan), case


@pytest.mark.usefixtures("no_tables")
def test_a_bot_that_needs_partners_is_first_to_the_last_model_place(tmp_path, monkeypatch):
    mm = _model_mm(tmp_path, monkeypatch, cap=1)
    _queue(mm, {b: {"n1"} for b in ("p", "needs")})
    _ranked(mm, "p")
    mm.queue["needs"].played, mm.queue["needs"].since = True, NOW - MEET_WAIT_S + 1
    assert {p.remote[0]: _models(p) for p in mm.plan()} == {"needs": True, "p": False}
