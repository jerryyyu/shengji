"""The best people's average on the bots' board (``ladder.people``)."""
from __future__ import annotations

import asyncio
import sqlite3
import threading
from contextlib import closing

import pytest

from shengji.api import accounts, ratings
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


def test_players_below_the_lists_end_do_not_count(store):
    for i in range(ratings.LEADERBOARD_SIZE):
        _player(store, f"new{i}", 1200, rounds=5)
    for i in range(5):
        _player(store, f"settled{i}", 1000)
    assert read_average(store) is None


def test_a_missing_store_stays_missing(tmp_path):
    path = tmp_path / "none" / "accounts.db"
    with pytest.raises(sqlite3.OperationalError):
        read_average(accounts.Store(path))
    assert not path.parent.exists()


def test_one_reading_serves_an_hour_and_a_failed_one_leaves_the_last(store, monkeypatch):
    time, reads = [0.0], []
    answers = iter((1001.0, OSError("disk"), 1003.0))

    def read(_store):
        reads.append(1)
        if isinstance(answer := next(answers), Exception):
            raise answer
        return answer

    monkeypatch.setattr(people, "read_average", read)

    async def body() -> None:
        top = TopPlayers(lambda: time[0])

        async def after_reading() -> float | None:
            top.average()
            assert top.reading is not None
            await top.reading
            return top.average()

        assert await after_reading() == 1001.0
        time[0] = TTL_S - 1
        assert await after_reading() == 1001.0 and len(reads) == 1
        time[0] = TTL_S
        assert await after_reading() == 1001.0 and len(reads) == 2, "the last good average stays"
        time[0] = TTL_S + RETRY_S
        assert await after_reading() == 1003.0 and len(reads) == 3

    asyncio.run(body())


def test_the_board_answers_while_one_shared_reading_is_held_open(tmp_path, store, monkeypatch):
    for i in range(5):
        _player(store, f"Somebody{i}", 1000 + i)
    started, release, reads = threading.Event(), threading.Event(), []

    def held(store_):
        reads.append(1)
        started.set()
        assert release.wait(20)
        return read_average(store_)

    monkeypatch.setattr(people, "read_average", held)

    async def body(env) -> None:
        try:
            for _ in range(3):
                answer = await env.call("GET", "/leaderboard")
                assert answer.status_code == 200 and answer.json()["top_players"] is None
            assert await asyncio.to_thread(started.wait, 20) and len(reads) == 1
        finally:
            release.set()
        await env.ladder.people.reading
        answer = await env.call("GET", "/leaderboard")
        assert answer.json()["top_players"] == 1002.0 and "Somebody" not in answer.text and len(reads) == 1

    run(tmp_path, body)
