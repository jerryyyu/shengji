"""The ladder matchmaker (``shengji.ladder.matchmaker``): no two bots from
one network at a table, random seats, one game per bot, the table cap, the
liveness window, and a plan that reserves before any await."""
from __future__ import annotations

import asyncio
import itertools
import random
from pathlib import Path

from shengji.ladder import TABLES
from shengji.ladder.config import LadderSettings
from shengji.ladder.matchmaker import Entry, Matchmaker, engine_digest
from shengji.ladder.store import LadderStore
from shengji.ladder.table import Runtime
from tests.ladder_routes_helpers import Env
from tests.ladder_table_helpers import VirtualClock, inline_db, settle


def _mm(tmp: Path, seed: int, max_tables: int = 6) -> Matchmaker:
    store = LadderStore(tmp / "ladder.db")
    clock = VirtualClock()
    s = LadderSettings(enabled=True, max_tables=max_tables)
    return Matchmaker(s, Runtime(store, clock, inline_db), engine="test", now=lambda: 1000.0,
                      rng=random.Random(seed))


def _queue(mm: Matchmaker, tags: dict[str, set[str]]) -> None:
    for bot_id, t in tags.items():
        mm.queue[bot_id] = Entry(bot_id, bot_id, seen=1000.0, tags=set(t))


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
            env.ladder.mm.seen(env.ids["Ann"], "0" * 16)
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
