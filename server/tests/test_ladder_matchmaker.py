"""The ladder matchmaker (``shengji.ladder.matchmaker``): no two bots from
one network at a table, random seats, one game per bot, the table cap, the
liveness window, and a plan that reserves before any await."""
from __future__ import annotations

import asyncio
import itertools
import random
import sqlite3
import threading
import time
from collections.abc import Awaitable, Callable
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import httpx2
import pytest

from shengji.ladder import TABLES, ratings
from shengji.ladder.config import R56_BOT, LadderSettings
from shengji.ladder.house import RandomBot
from shengji.ladder.matchmaker import Entry, Matchmaker, Plan, QueuePaused, engine_digest
from shengji.ladder.store import DAY_SECONDS, REQ_META_DAYS, ActionRow, LadderStore
from shengji.ladder.table import LadderTable, LoopClock, Runtime
from shengji.ladder.view import DEAL_CARDS
from tests.ladder_routes_helpers import ADMIN, SETTINGS, Env, answer_until
from tests.test_ladder_routes import _req
from tests.ladder_table_helpers import VirtualClock, inline_db, settle


def _mm(tmp: Path, seed: int, max_tables: int = 6) -> Matchmaker:
    store = LadderStore(tmp / "ladder.db")
    clock = VirtualClock()
    s = LadderSettings(enabled=True, max_tables=max_tables)
    return Matchmaker(s, Runtime(store, clock, inline_db), engine="test", now=lambda: 1000.0,
                      rng=random.Random(seed))


def _queue(mm: Matchmaker, tags: dict[str, set[str]]) -> None:
    for bot_id, t in tags.items():
        mm.queue[bot_id] = Entry(bot_id, bot_id, seen=1000.0, req_tags=dict.fromkeys(t, 0))


def test_no_two_bots_sharing_a_network_ever_sit_at_one_table(tmp_path):
    # eight networks; bots 0-3 all registered on net a; bot 4 registered on
    # net b but sent a request from net a; the rest pair up on c and d
    tags = {"b0": {"a"}, "b1": {"a"}, "b2": {"a"}, "b3": {"a"}, "b4": {"b", "a"},
            "b5": {"c"}, "b6": {"c"}, "b7": {"d"}, "b8": {"d", "e"}, "b9": {"e"}, "b10": {"f"}}
    seat_of_b5: set[int] = set()
    for seed in range(200):
        mm = _mm(tmp_path, seed, max_tables=20)
        _queue(mm, tags)
        plans = mm.plan()
        placed = [b for p in plans for b in p.remote]
        assert sorted(placed) == sorted(tags), seed
        for p in plans:
            assert len(p.seats) == 4 and sorted(s for s, _ in p.house) == [i for i, s in enumerate(p.seats) if s.house]
            for x, y in itertools.combinations(p.remote, 2):
                assert not tags[x] & tags[y], (seed, x, y)
            seat_of_b5.update(i for i, s in enumerate(p.seats) if s.bot_id == "b5")
    # seats are random, so partners are too
    assert seat_of_b5 == {0, 1, 2, 3}


def test_four_bots_of_distinct_networks_share_one_table_and_one_network_fills_four(tmp_path):
    mm = _mm(tmp_path, 1)
    _queue(mm, {f"b{i}": {f"n{i}"} for i in range(4)})
    [plan] = mm.plan()
    assert not plan.house and sorted(plan.remote) == ["b0", "b1", "b2", "b3"]

    mm = _mm(tmp_path, 1)
    _queue(mm, {f"b{i}": {"same"} for i in range(4)})
    plans = mm.plan()
    assert len(plans) == 4 and all(len(p.remote) == 1 and len(p.house) == 3 for p in plans)


def test_random_seats_at_the_model_cap_keep_their_public_identity(tmp_path, monkeypatch):
    monkeypatch.setenv("SHENGJI_BOT", R56_BOT)

    async def main() -> None:
        settings = replace(SETTINGS, house=("r56",), max_model_tables=0)
        env = await Env(tmp_path, settings=settings).start()
        try:
            assert (await env.call("GET", "/info")).json()["house"] == ["r56"]
            await env.queued("Ann", "198.51.100.1")
            # Fix seats and deals so this identity check always fits the same rating sample.
            env.ladder.mm.rng = random.Random(42)
            monkeypatch.setattr("shengji.ladder.matchmaker.secrets",
                                SimpleNamespace(token_hex=lambda n: "ab" * n, token_bytes=bytes))
            [table] = await env.ladder.mm.tick()
            await env.call("DELETE", "/queue", bot="Ann")
            await answer_until(env, table, lambda: table.status != "active")
            assert table.status == "finished" and env.ladder.mm.worker.spawns == 0
            [game] = (await env.call("GET", "/games/recent")).json()["games"]
            assert [s["name"] for s in game["seats"] if s["bot_id"] == "h_random"] == ["House Random"] * 3
            assert (await env.call("GET", "/bots/h_random")).status_code == 200
            assert ratings.refit(env.store) is not None
            board = (await env.call("GET", "/leaderboard")).json()
            [row] = [b for b in board["bots"] if b["id"] == "h_random"]
            assert row["rounds"] == game["rounds"]
        finally:
            await env.close()

    asyncio.run(main())


def test_the_table_cap_liveness_and_reservation(tmp_path):
    mm = _mm(tmp_path, 2, max_tables=2)
    _queue(mm, {f"b{i}": {"same"} for i in range(5)})
    mm.queue["b4"].seen = 1000.0 - 61
    plans = mm.plan()
    assert len(plans) == 2
    # reserved before any await: a second plan in the same tick seats nobody twice
    assert mm.plan() == []
    taken = {b for p in plans for b in p.remote}
    assert "b4" not in taken
    mm.paused = True
    assert mm.plan() == []


def test_a_seated_bot_gets_one_game_at_a_time_and_is_seated_again_after(tmp_path):
    async def main() -> None:
        env = await Env(tmp_path).start()
        try:
            await env.queued("Ann", "198.51.100.1")
            [table] = await env.ladder.mm.tick()
            assert await env.ladder.mm.tick() == []
            assert len(TABLES) == 1 and env.ladder.mm.health()["tables"] == 1
            await table.stop()
            await settle()
            assert not TABLES
            await env.ladder.mm.seen(env.ids["Ann"], "0" * 16)
            [again] = await env.ladder.mm.tick()
            assert again is not table
        finally:
            await env.close()

    asyncio.run(main())


def test_two_bots_of_one_network_over_http_get_separate_tables(tmp_path):
    async def main() -> None:
        env = await Env(tmp_path).start()
        try:
            await env.queued("Ann", "198.51.100.1")
            await env.queued("Bob", "198.51.100.200")
            await env.queued("Cat", "203.0.113.1")
            # C then calls from A's network: from now on it counts as A's owner too
            assert (await env.call("GET", "/bots/me", bot="Cat", ip="198.51.100.9")).status_code == 200
            await env.ladder.mm.tick()
            tables = {env.table_of(n)[0].game_id for n in ("Ann", "Bob", "Cat")}
            assert len(tables) == 3
        finally:
            await env.close()

    asyncio.run(main())


def test_the_engine_digest_is_stable():
    assert engine_digest() == engine_digest() and len(engine_digest()) == 16


# ------------------------------------------------- races and retention
class Gate:
    """An inline store runner that holds the first call of a chosen store
    function until released, so a test can act in that await."""

    def __init__(self, target: Callable[..., object]) -> None:
        self.target = target
        self.held = asyncio.Event()
        self.go = asyncio.Event()
        self.armed = True

    async def __call__[T](self, fn: Callable[[], T]) -> T:
        if self.armed and getattr(fn, "func", None) == self.target:
            self.armed = False
            self.held.set()
            await self.go.wait()
        return fn()


def _gate(env: Env, target: Callable[..., object]) -> Gate:
    gate = Gate(target)
    mm = env.ladder.mm
    mm.runtime = Runtime(mm.store, mm.clock, gate)
    return gate


@pytest.mark.parametrize("first", ["join", "leave"])
def test_a_join_and_a_leave_of_one_bot_leave_the_queue_and_the_store_agreeing(tmp_path, first):
    async def main() -> None:
        env = await Env(tmp_path).start()
        try:
            await env.register("Ann", "198.51.100.1")
            if first == "leave":
                await env.queued("Ann", "198.51.100.1")
            bot_id = env.ids["Ann"]
            gate = _gate(env, env.store.owner_tag_days if first == "join" else env.store.set_want_games)
            a = asyncio.ensure_future(env.call("POST" if first == "join" else "DELETE", "/queue", bot="Ann",
                                               ip="198.51.100.1"))
            await gate.held.wait()
            b = asyncio.ensure_future(env.call("DELETE" if first == "join" else "POST", "/queue", bot="Ann",
                                               ip="198.51.100.1"))
            await settle()
            gate.go.set()
            assert (await a).status_code == 200 and (await b).status_code == 200
            row = env.store.bot(bot_id)
            assert row is not None
            queued = bot_id in env.ladder.mm.queue
            assert queued == (first == "leave") and row.want_games == int(queued)
        finally:
            await env.close()

    asyncio.run(main())


async def _held_tick(env: Env) -> tuple[asyncio.Future[list[LadderTable]], Gate]:
    gate = _gate(env, env.store.create_pending_game)
    tick = asyncio.ensure_future(env.ladder.mm.tick())
    await gate.held.wait()
    return tick, gate


@pytest.mark.parametrize("change", ["pause", "leave", "network"])
def test_a_table_planned_before_a_pause_a_leave_or_a_shared_network_never_starts(tmp_path, change):
    async def main() -> None:
        env = await Env(tmp_path).start()
        try:
            await env.queued("Ann", "198.51.100.1")
            [running] = await env.ladder.mm.tick()
            await env.queued("Bob", "203.0.113.1")
            await env.queued("Cat", "192.0.2.1")
            tick, gate = await _held_tick(env)
            if change == "pause":
                r = await env.call("POST", "/admin/pause", headers={"authorization": f"Bearer {ADMIN}"})
            elif change == "leave":
                r = await env.call("DELETE", "/queue", bot="Cat", ip="192.0.2.1")
            else:
                r = await env.call("GET", "/bots/me", bot="Cat", ip="203.0.113.77")
            assert r.status_code == 200
            gate.go.set()
            assert await tick == []
            if change == "pause":
                assert not TABLES and running.status == "paused"
                await env.ladder.mm.set_paused(paused=False)
                running = TABLES[running.game_id]
            assert set(TABLES) == {running.game_id} and running.status == "active"
            [void] = env.store.games_with_status("void")
            assert void.result == {"refused": "paused" if change == "pause" else
                                   "left" if change == "leave" else "network"}
            # the running table plays on, and a restart resumes it but never the refused one
            rev = running.rev
            await env.drive(lambda: running.rev > rev)
            await env.stop()
            await env.start()
            assert running.game_id in TABLES and void.id not in TABLES
        finally:
            await env.close()

    asyncio.run(main())


def test_request_tags_expire_after_the_window_in_the_store_and_the_queue(tmp_path):
    async def main() -> None:
        env = await Env(tmp_path).start()
        try:
            await env.register("Ann", "10.1.1.1")
            assert (await env.call("GET", "/bots/me", bot="Ann", ip="10.2.2.2")).status_code == 200
            await env.queued("Ann", "10.1.1.1")
            await env.queued("Bob", "10.2.2.9")
            mm = env.ladder.mm
            plans = mm.plan()
            assert len(plans) == 2
            mm._reserved.clear()
            mm._forming = 0
            stored = env.store.owner_tags(env.ids["Ann"])
            assert len(stored) == 2

            env.clock.t += (REQ_META_DAYS + 1) * DAY_SECONDS
            for name, ip in (("Ann", "10.1.1.1"), ("Bob", "10.2.2.9")):
                assert (await env.call("GET", "/games/active", bot=name, ip=ip)).status_code == 200
            await env.drive(lambda: bool(TABLES))
            assert len(env.store.owner_tags(env.ids["Ann"])) == 1
            with closing(sqlite3.connect(env.tmp / "ladder.db")) as conn:
                days = [d for (d,) in conn.execute("SELECT day FROM ladder_req_meta")]
            assert days and min(days) >= int(env.now()) // DAY_SECONDS - REQ_META_DAYS
            [table] = TABLES.values()
            assert {env.ids["Ann"], env.ids["Bob"]} <= {s.bot_id for s in table.seats}
        finally:
            await env.close()

    asyncio.run(main())


# ------------------------------------------------- failed and cut writes
def _fail(monkeypatch, store: LadderStore, name: str, *, when: Callable[..., bool] = lambda *a, **k: True,
          after: bool = False) -> None:
    """Make ``store.name`` raise when ``when`` holds: before writing, or
    after the real write committed (``after``)."""
    real = getattr(store, name)

    def broken(*args: object, **kwargs: object) -> object:
        if not when(*args, **kwargs):
            return real(*args, **kwargs)
        if after:
            real(*args, **kwargs)
        raise sqlite3.OperationalError("injected")

    monkeypatch.setattr(store, name, broken)


@pytest.mark.parametrize("broken", ["void", "admit", "admit_and_void"])
def test_a_match_whose_void_or_activation_write_fails_never_starts_resumes_or_rates(tmp_path, monkeypatch,
                                                                                     broken):
    async def main() -> None:
        env = await Env(tmp_path).start()
        try:
            await env.queued("Bob", "203.0.113.1")
            if broken == "void":
                _fail(monkeypatch, env.store, "void_pending", when=lambda game_id=None, *_a: game_id is not None)
                tick, gate = await _held_tick(env)
                await env.call("POST", "/admin/pause", headers={"authorization": f"Bearer {ADMIN}"})
                gate.go.set()
            else:
                _fail(monkeypatch, env.store, "admit_game")
                if broken == "admit_and_void":
                    _fail(monkeypatch, env.store, "void_pending",
                          when=lambda game_id=None, *_a: game_id is not None)
                tick = asyncio.ensure_future(env.ladder.mm.tick())
            assert await tick == [] and not TABLES
            # voided at once when it can be, else held pending until startup voids it
            [held] = env.store.games_with_status("void" if broken == "admit" else "pending")
            assert not env.store.games_with_status("active")
            monkeypatch.undo()
            await env.stop()
            await env.start()
            env.ladder.mm.paused = True
            assert held.id not in TABLES
            row = env.store.game(held.id)
            assert row is not None and row.status == "void" and not row.rated
            r = await env.call("GET", f"/games/{held.id}/view", bot="Bob", ip="203.0.113.1")
            assert r.status_code == 410
        finally:
            await env.close()

    asyncio.run(main())


@pytest.mark.parametrize(("method", "after"), [("POST", False), ("DELETE", False), ("POST", True), ("DELETE", True)])
def test_a_failed_queue_write_leaves_the_queue_and_the_store_agreeing(tmp_path, monkeypatch, method, after):
    async def main() -> None:
        env = await Env(tmp_path).start()
        try:
            await env.register("Ann", "198.51.100.1")
            if method == "DELETE":
                await env.queued("Ann", "198.51.100.1")
            _fail(monkeypatch, env.store, "set_want_games", after=after)
            r = await env.call(method, "/queue", bot="Ann", ip="198.51.100.1")
            monkeypatch.undo()
            # a write that committed before raising is followed; one that did not changes nothing
            changed = after
            assert r.status_code == (200 if changed else 500)
            row = env.store.bot(env.ids["Ann"])
            assert row is not None
            queued = env.ids["Ann"] in env.ladder.mm.queue
            assert queued == ((method == "POST") == changed) and row.want_games == int(queued)
        finally:
            await env.close()

    asyncio.run(main())


@pytest.mark.parametrize("method", ["POST", "DELETE"])
def test_a_queue_request_cancelled_mid_write_still_leaves_both_agreeing(tmp_path, method):
    async def main() -> None:
        env = await Env(tmp_path).start()
        try:
            await env.register("Ann", "198.51.100.1")
            if method == "DELETE":
                await env.queued("Ann", "198.51.100.1")
            gate = _gate(env, env.store.set_want_games)
            req = asyncio.ensure_future(env.call(method, "/queue", bot="Ann", ip="198.51.100.1"))
            await gate.held.wait()
            req.cancel()
            await settle()
            gate.go.set()
            await settle()
            row = env.store.bot(env.ids["Ann"])
            assert row is not None
            queued = env.ids["Ann"] in env.ladder.mm.queue
            assert queued == (method == "POST") and row.want_games == int(queued)
        finally:
            await env.close()

    asyncio.run(main())


def test_an_activation_that_commits_then_raises_starts_once_and_one_table_per_bot_survives_a_restart(
        tmp_path, monkeypatch):
    async def main() -> None:
        env = await Env(tmp_path).start()
        try:
            await env.queued("Bob", "203.0.113.1")
            _fail(monkeypatch, env.store, "admit_game", after=True)
            [table] = await env.ladder.mm.tick()
            monkeypatch.undo()
            assert await env.ladder.mm.tick() == []
            [active] = env.store.games_with_status("active")
            assert active.id == table.game_id and set(TABLES) == {table.game_id}
            await env.stop()
            await env.start()
            assert await env.ladder.mm.tick() == []
            [active] = env.store.games_with_status("active")
            assert set(TABLES) == {active.id} and len(env.ladder.mm.seated(env.ids["Bob"])) == 1
        finally:
            await env.close()

    asyncio.run(main())


@pytest.mark.parametrize("change", ["pause", "leave"])
@pytest.mark.parametrize("delay", range(8))
def test_a_pause_or_leave_answered_before_admission_always_prevents_it(tmp_path, change, delay):
    """Across every interleaving of the request with the admission step: a
    table never goes live while its refusal holds, and a request whose 200
    arrived first always prevents it."""
    events: list[str] = []

    async def main() -> None:
        env = await Env(tmp_path).start()
        try:
            await env.queued("Bob", "203.0.113.1")
            mm = env.ladder.mm
            launch = mm._launch

            def checked(table: LadderTable) -> None:
                assert mm.refusal(Plan(seats=table.seats, house=())) is None
                events.append("launch")
                launch(table)

            mm._launch = checked  # type: ignore[method-assign]
            tick, gate = await _held_tick(env)
            gate.go.set()
            for _ in range(delay):
                await asyncio.sleep(0)
            if change == "pause":
                r = await env.call("POST", "/admin/pause", headers={"authorization": f"Bearer {ADMIN}"})
            else:
                r = await env.call("DELETE", "/queue", bot="Bob", ip="203.0.113.1")
            assert r.status_code == 200
            events.append("answered")
            started = await tick
            assert bool(started) == ("launch" in events)
            if events[0] == "answered":
                assert not started and not TABLES
                [void] = env.store.games_with_status("void")
                assert void.result == {"refused": "paused" if change == "pause" else "left"}
            else:
                assert len(started) == 1 and env.store.games_with_status("active")
        finally:
            await env.close()

    asyncio.run(main())


def test_a_pause_and_a_leave_during_activation_answer_only_after_the_table_is_published(tmp_path):
    events: list[str] = []

    async def main() -> None:
        env = await Env(tmp_path).start()
        try:
            await env.queued("Bob", "203.0.113.1")
            mm = env.ladder.mm
            launch = mm._launch

            def recorded(table: LadderTable) -> None:
                events.append("launch")
                launch(table)

            mm._launch = recorded  # type: ignore[method-assign]
            gate = _gate(env, env.store.admit_game)
            tick = asyncio.ensure_future(mm.tick())
            await gate.held.wait()

            async def answered(name: str, call: Awaitable[httpx2.Response]) -> None:
                assert (await call).status_code == 200
                events.append(name)

            pause = asyncio.ensure_future(answered("pause", env.call(
                "POST", "/admin/pause", headers={"authorization": f"Bearer {ADMIN}"})))
            leave = asyncio.ensure_future(answered("leave", env.call("DELETE", "/queue", bot="Bob",
                                                                      ip="203.0.113.1")))
            await settle()
            assert not pause.done() and not leave.done() and events == []
            gate.go.set()
            await asyncio.gather(pause, leave)
            [table] = await tick
            assert events[0] == "launch" and set(events[1:]) == {"pause", "leave"}
            assert not TABLES and table.status == "paused" and mm.paused and env.ids["Bob"] not in mm.queue
        finally:
            await env.close()

    asyncio.run(main())


def test_an_activation_whose_outcome_cannot_be_read_holds_the_seat_until_a_later_read(tmp_path, monkeypatch):
    async def main() -> None:
        env = await Env(tmp_path).start()
        try:
            await env.queued("Bob", "203.0.113.1")
            store, mm = env.store, env.ladder.mm
            real_admit, real_game = store.admit_game, store.game
            reads_down = {"n": 0}

            def admit(game_id: str) -> None:
                real_admit(game_id)
                reads_down["n"] = 1
                raise sqlite3.OperationalError("injected after commit")

            def game(game_id: str) -> object:
                if reads_down["n"]:
                    reads_down["n"] -= 1
                    raise sqlite3.OperationalError("injected read")
                return real_game(game_id)

            monkeypatch.setattr(store, "admit_game", admit)
            monkeypatch.setattr(store, "game", game)
            assert await mm.tick() == [] and not TABLES
            [active] = store.games_with_status("active")
            # unknown: the bot stays reserved, so no second table can seat it
            assert env.ids["Bob"] in mm._reserved and mm._unsettled
            [table] = await mm.tick()
            assert table.game_id == active.id and not mm._unsettled
            assert await mm.tick() == []
            monkeypatch.undo()
            await env.stop()
            await env.start()
            assert await env.ladder.mm.tick() == []
            assert [g.id for g in env.store.games_with_status("active")] == [active.id]
            assert set(TABLES) == {active.id} and len(env.ladder.mm.seated(env.ids["Bob"])) == 1
        finally:
            await env.close()

    asyncio.run(main())


def test_admission_under_sqlite_contention_never_stalls_the_shared_loop(tmp_path):
    """A sibling writer holds the database while a table forms: every store
    call waits off the loop, and a 10 ms heartbeat on the shared loop keeps
    its beat."""
    async def main() -> None:
        store = LadderStore(tmp_path / "ladder.db")
        store.ensure_house_bot(bot_id="h_random", name="Random", policy="random")
        store.create_bot(bot_id="b_x", name="Exe", description="", reg_tag="1" * 16, key_hash="2" * 64)
        mm = Matchmaker(LadderSettings(enabled=True), Runtime(store, LoopClock()), engine="test", now=time.time)
        mm.queue["b_x"] = Entry("b_x", "Exe", seen=time.time(), reg_tag="1" * 16)
        held, release = threading.Event(), threading.Event()

        def writer() -> None:
            with closing(sqlite3.connect(tmp_path / "ladder.db", timeout=5.0, isolation_level=None)) as conn:
                conn.execute("BEGIN IMMEDIATE")
                held.set()
                release.wait(5)
                conn.execute("COMMIT")

        sibling = threading.Thread(target=writer)
        sibling.start()
        held.wait(5)
        loop = asyncio.get_running_loop()
        lateness: list[float] = []

        async def heartbeat() -> None:
            while True:
                t = loop.time()
                await asyncio.sleep(0.01)
                lateness.append(loop.time() - t - 0.01)

        beat = asyncio.ensure_future(heartbeat())
        tick = asyncio.ensure_future(mm.tick())
        await asyncio.sleep(0.4)
        assert not tick.done()
        release.set()
        [table] = await tick
        beat.cancel()
        sibling.join()
        await mm.stop()
        assert table.status in ("active", "paused") and len(lateness) >= 20
        assert max(lateness) < 0.05, max(lateness)

    asyncio.run(main())


@pytest.mark.parametrize("held", ["none", "expired_unpruned"])
def test_a_tag_that_becomes_effective_during_activation_waits_for_it(tmp_path, held):
    """Ann and Bob register on separate networks; Bob also calls from
    network S. Ann holds S either not at all or past its window before the
    hourly prune, so the two may share a table. While that table activates,
    Ann calls from S: the request waits for the admission, so at publication
    the plan still holds."""
    async def main() -> None:
        env = await Env(tmp_path).start()
        try:
            await env.queued("Ann", "198.51.100.1")
            await env.queued("Bob", "203.0.113.1")
            mm = env.ladder.mm
            ann, bob = mm.queue[env.ids["Ann"]], mm.queue[env.ids["Bob"]]
            shared = env.ladder.tag(_req("192.0.2.50"))
            if held == "expired_unpruned":
                ann.req_tags[shared] = int(env.now()) // DAY_SECONDS
                env.clock.t += (REQ_META_DAYS + 1) * DAY_SECONDS
                mm._pruned = env.now()
                for name, ip in (("Ann", "198.51.100.1"), ("Bob", "203.0.113.1")):
                    assert (await env.call("GET", "/games/active", bot=name, ip=ip)).status_code == 200
                assert shared in ann.req_tags and shared not in ann.tags(mm._today())
            assert (await env.call("GET", "/bots/me", bot="Bob", ip="192.0.2.50")).status_code == 200
            assert not ann.tags(mm._today()) & bob.tags(mm._today())

            launch = mm._launch

            def checked(table: LadderTable) -> None:
                assert mm.refusal(Plan(seats=table.seats, house=())) is None
                launch(table)

            mm._launch = checked  # type: ignore[method-assign]
            gate = _gate(env, env.store.admit_game)
            tick = asyncio.ensure_future(mm.tick())
            await gate.held.wait()
            renew = asyncio.ensure_future(env.call("GET", "/bots/me", bot="Ann", ip="192.0.2.50"))
            await settle()
            assert not renew.done()
            gate.go.set()
            [table] = await tick
            assert {s.bot_id for s in table.seats if not s.house} == {env.ids["Ann"], env.ids["Bob"]}
            assert (await renew).status_code == 200
            # from now on they share S, so the next plan would keep them apart
            assert ann.tags(mm._today()) & bob.tags(mm._today()) == {shared}
        finally:
            await env.close()

    asyncio.run(main())


def test_an_expired_shared_tag_renewed_before_admission_keeps_the_bots_apart(tmp_path):
    """Both bots once called from network S; S is past its window and not
    yet pruned, and each has refreshed on its own network. Ann renews S
    while the table's row is being written, before its admission: the
    admission refuses to seat both."""
    async def main() -> None:
        env = await Env(tmp_path).start()
        try:
            await env.queued("Ann", "198.51.100.1")
            await env.queued("Bob", "203.0.113.1")
            mm = env.ladder.mm
            ann, bob = mm.queue[env.ids["Ann"]], mm.queue[env.ids["Bob"]]
            shared = env.ladder.tag(_req("192.0.2.50"))
            old = int(env.now()) // DAY_SECONDS
            ann.req_tags[shared] = old
            bob.req_tags[shared] = old
            env.clock.t += (REQ_META_DAYS + 1) * DAY_SECONDS
            mm._pruned = env.now()
            for name, ip in (("Ann", "198.51.100.1"), ("Bob", "203.0.113.1")):
                assert (await env.call("GET", "/games/active", bot=name, ip=ip)).status_code == 200
            assert (await env.call("GET", "/bots/me", bot="Bob", ip="192.0.2.50")).status_code == 200
            assert shared in ann.req_tags and shared not in ann.tags(mm._today())
            tick, gate = await _held_tick(env)
            assert (await env.call("GET", "/bots/me", bot="Ann", ip="192.0.2.50")).status_code == 200
            gate.go.set()
            assert await tick == [] and not TABLES
            [void] = env.store.games_with_status("void")
            assert void.result == {"refused": "network"}
        finally:
            await env.close()

    asyncio.run(main())


def test_a_forfeited_game_frees_the_slot_after_committing_the_full_replay(tmp_path):
    async def main() -> None:
        env = await Env(tmp_path).start()
        try:
            await env.queued("Ann", "198.51.100.1")
            mm = env.ladder.mm
            [table] = await mm.tick()
            await env.drive(lambda: bool(table.forfeited))
            await env.drive(lambda: table.game_id not in mm.tables)
            assert table.status == "finished" and mm.health()["tables"] == 0
            replay = await env.call("GET", f"/games/{table.game_id}/replay")
            assert replay.status_code == 200
            assert len(replay.json()["rounds"]) == table.game.round_no > 1
            await env.queued("Bob", "203.0.113.1")
            [other] = await mm.tick()
            assert other.game_id != table.game_id
        finally:
            await env.close()

    asyncio.run(main())


def test_tables_forfeited_together_ask_the_house_bots_no_faster_than_live_games(tmp_path, monkeypatch):
    async def main() -> None:
        env = await Env(tmp_path).start()
        asked: list[float] = []
        play = RandomBot.play

        async def counted(self, view, rng):
            asked.append(env.clock.now())
            return await play(self, view, rng)

        monkeypatch.setattr(RandomBot, "play", counted)
        try:
            for name in ("Ann", "Bob", "Cat"):
                await env.queued(name, "198.51.100.1")
            tables = await env.ladder.mm.tick()
            assert len(tables) == 3
            await env.drive(lambda: all(t.forfeited for t in tables))
            await env.drive(lambda: all(t.game.round_no >= 4 or t.status != "active" for t in tables))
            # a table plays at most one round per deal: 25 plays for each of 3 house seats
            deal = DEAL_CARDS * SETTINGS.deal_card_s
            busiest = max(sum(at <= t < at + deal for t in asked) for at in asked)
            assert 0 < busiest <= len(tables) * 25 * 3
        finally:
            await env.close()

    asyncio.run(main())


def test_cancelled_operator_request_finishes_pause_and_refuses_a_waiting_join(tmp_path):
    async def main() -> None:
        env = await Env(tmp_path).start()
        try:
            await env.queued("Ann", "198.51.100.1")
            mm = env.ladder.mm
            [table] = await mm.tick()
            await env.register("Bob", "203.0.113.1")
            bot = env.store.bot(env.ids["Bob"])
            assert bot is not None
            gate = _gate(env, env.store.set_paused)
            request = asyncio.create_task(mm.set_paused(paused=True))
            await gate.held.wait()
            request.cancel()
            with pytest.raises(asyncio.CancelledError):
                await request
            assert mm.paused and table.status == "paused"
            waiting = asyncio.create_task(mm.join(bot))
            await settle()
            assert not waiting.done()
            gate.go.set()
            with pytest.raises(QueuePaused):
                await waiting
            assert env.store.paused() and env.ids["Bob"] not in mm.queue
        finally:
            await env.close()

    asyncio.run(main())


@pytest.mark.parametrize("after", [False, True])
def test_resume_only_publishes_after_confirmed_storage(tmp_path, monkeypatch, after):
    async def main() -> None:
        env = await Env(tmp_path).start()
        try:
            await env.queued("Ann", "198.51.100.1")
            mm = env.ladder.mm
            [table] = await mm.tick()
            await mm.set_paused(paused=True)
            _fail(monkeypatch, env.store, "set_paused", after=after)
            if after:
                await mm.set_paused(paused=False)
                assert not mm.paused and not env.store.paused()
                assert list(TABLES) == [table.game_id]
            else:
                with pytest.raises(sqlite3.OperationalError):
                    await mm.set_paused(paused=False)
                assert mm.paused and env.store.paused() and not TABLES
        finally:
            await env.close()

    asyncio.run(main())


@pytest.mark.parametrize("broken", ["payload", "seat", "storage", "cards", "played"])
def test_resume_isolates_irrecoverable_games(tmp_path, caplog, monkeypatch, broken):
    async def main():
        env = await Env(tmp_path).start()
        try:
            await env.queued("Ann", "198.51.100.1")
            await env.queued("Bob", "198.51.100.2")
            mm = env.ladder.mm
            bad, good = await mm.tick()
            await mm.set_paused(paused=True)
            if broken == "storage":
                _fail(monkeypatch, env.store, "actions")
                with pytest.raises(sqlite3.OperationalError):
                    await mm.set_paused(paused=False)
                assert mm.paused and env.store.paused() and not TABLES
                assert set(env.store.active_game_ids()) == {bad.game_id, good.game_id}
                return
            if broken in ("cards", "played"):
                seq = len(env.store.actions(bad.game_id))
                env.store.append_action(ActionRow(bad.game_id, seq, 1, 0, 1, "pass", ()))
            with closing(env.store._open()) as conn, conn:
                if broken == "cards":
                    conn.execute("UPDATE ladder_actions SET cards_json = 'null' WHERE game_id = ?", (bad.game_id,))
                elif broken == "played":
                    conn.execute("UPDATE ladder_actions SET played_json = '0' WHERE game_id = ?", (bad.game_id,))
                elif broken == "payload":
                    conn.execute("UPDATE ladder_games SET config_json = '{' WHERE id = ?", (bad.game_id,))
                else:
                    conn.execute("""UPDATE ladder_games SET seats_json = '["missing","a","b","c"]'
                                    WHERE id = ?""", (bad.game_id,))
            await mm.set_paused(paused=False)
            assert not mm.paused and not env.store.paused()
            assert list(TABLES) == env.store.active_game_ids() == [good.game_id]
            assert f"voided on restore game={bad.game_id}" in caplog.text
            with closing(env.store._open()) as conn:
                row = conn.execute("SELECT status, rated FROM ladder_games WHERE id = ?", (bad.game_id,)).fetchone()
                assert tuple(row) == ("void", 0)
        finally:
            await env.close()

    asyncio.run(main())
