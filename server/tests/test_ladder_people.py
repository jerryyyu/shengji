"""The best people's average on the bots' board (``ladder.people``)."""
from __future__ import annotations

import asyncio
from contextlib import closing

import pytest

from shengji.api import accounts
from shengji.ladder import people
from shengji.ladder.people import RETRY_S, TTL_S, TopPlayers, read_average
from tests.test_ladder_routes import run


@pytest.fixture
def store(tmp_path, monkeypatch) -> accounts.Store:
    made = accounts.Store(tmp_path / "accounts.db")
    monkeypatch.setattr(accounts, "STORE", made)
    return made


def _player(store: accounts.Store, name: str, rating: float, *, rounds: int = 20, visible: int = 1, rated: bool = True) -> None:
    uid = store.upsert_user({"sub": name, "email": f"{name}@example.com", "name": name})["id"]
    with closing(store._open()) as conn:
        conn.execute("UPDATE users SET rating = ?, online_rounds = ?, leaderboard_visible = ? WHERE id = ?", (rating, rounds, visible, uid))
        if rated:
            columns = {row["name"]: row for row in conn.execute("PRAGMA table_info(rating_events)")}
            given = {"user_id": uid, **{name: 0 for name, c in columns.items() if c["notnull"] and name not in ("id", "user_id")}}
            conn.execute(f"INSERT INTO rating_events ({', '.join(given)}) VALUES ({', '.join('?' * len(given))})", tuple(given.values()))


def test_the_average_is_of_the_five_best_settled_players_the_leaderboard_shows(store):
    for i, rating in enumerate((1030, 1020, 1010, 1000)):
        _player(store, f"p{i}", rating)
    _player(store, "hidden", 1500, visible=0)
    _player(store, "new", 1400, rounds=19)
    _player(store, "unrated", 1300, rated=False)
    assert read_average(store) is None, "four are too few"
    _player(store, "fifth", 990)
    _player(store, "sixth", 700)
    assert read_average(store) == 1010.0


def test_one_reading_serves_an_hour_and_a_failed_one_leaves_the_last(store, monkeypatch):
    time, reads, down = [0.0], [], [False]

    def read(_store):
        reads.append(1)
        if down[0]:
            raise OSError("disk")
        return 1000.0 + len(reads)

    monkeypatch.setattr(people, "read_average", read)

    async def body() -> None:
        top = TopPlayers(lambda: time[0])
        first = await asyncio.gather(*(top.average() for _ in range(5)))
        assert first == [1001.0, None, None, None, None], "nobody waits on another's reading"
        time[0] = TTL_S - 1
        assert await top.average() == 1001.0 and len(reads) == 1
        time[0], down[0] = TTL_S, True
        assert await top.average() == 1001.0 and len(reads) == 2
        assert await top.average() == 1001.0 and len(reads) == 2
        time[0], down[0] = TTL_S + RETRY_S, False
        assert await top.average() == 1003.0

    asyncio.run(body())


def test_the_board_carries_the_average_and_no_player(tmp_path, store):
    async def body(env) -> None:
        assert (await env.call("GET", "/leaderboard")).json()["top_players"] is None
        for i in range(5):
            _player(store, f"Somebody{i}", 1000 + i)
        env.clock.t += TTL_S
        answer = await env.call("GET", "/leaderboard")
        assert answer.json()["top_players"] == 1002.0 and "Somebody" not in answer.text

    run(tmp_path, body)
