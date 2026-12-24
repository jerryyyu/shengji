"""The Collection's store counts, the last screen, a device's return and the team's mark."""
from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from shengji.api import server as srv
from shengji.api import store_totals, telemetry
from tests.test_accounts import accounts_on, keypair  # noqa: F401
from tests.test_device_accounts_link import _device, linking  # noqa: F401
from tests.test_server_ws import _drain, client  # noqa: F401

IOS_UA = "Mozilla/5.0 (iPhone) AppleWebKit/605.1.15 Mobile/15E148 ShengjiApp/1.0.7"
WEB = Path(__file__).resolve().parents[2] / "web/src"


@pytest.fixture
def sink(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    out = tmp_path / "telemetry"
    monkeypatch.setenv("SHENGJI_TELEMETRY_DIR", str(out))
    monkeypatch.setattr(store_totals, "_counts", {})
    return out


class _Sock:
    """A stand-in socket object: telemetry keeps its state on it."""


def _rows(directory: Path, pattern: str) -> list[dict[str, Any]]:
    return [json.loads(line) for f in sorted(directory.glob(pattern)) for line in f.read_text().splitlines()]


def _send(sock: object, *events: dict[str, Any], kind: str = "guest", **stamps: object) -> int:
    return telemetry.receive(sock, {"v": 1, "platform": "ios_app", **stamps, "events": list(events)}, kind)


NOON = 1_790_000_000 - 1_790_000_000 % 86400 + 43200.0
DAY_FILE = f"ui-store-{store_totals._day(NOON)}.jsonl"
TAP = {"e": "store", "step": "buy_tap", "item": "table"}


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> dict[str, float]:
    at = {"now": NOON}
    monkeypatch.setattr(time, "time", lambda: at["now"])
    return at


def _totals(directory: Path) -> dict[tuple[str, str], int]:
    """Every word with a count, of all days."""
    return {(r.get("step") or r["what"], r["item"]): r["n"] for r in _rows(directory, "ui-store-*.jsonl") if r["n"]}


def test_a_single_purchase_leaves_no_row_and_no_write_time_of_its_own(sink: Path, clock: dict[str, float]) -> None:
    """The one buyer of a day: nothing is written when they buy, the end of the
    purchase has no word, and the day's file is the same whenever they bought."""
    files = []
    for hour in (1, 11):
        clock["now"] = NOON + hour * 3600
        sock = _Sock()
        telemetry.handshake(sock, IOS_UA)
        words = [{"e": "store", "step": s, "item": "table", "product": "koi", "price": "$3.99"}
                 for s in ("price_shown", "buy_tap", "bought", "pending")]
        assert _send(sock, *words, kind="linked", form="phone", lang="en") == 0
        assert not sink.exists() or not list(sink.iterdir())
        clock["now"] = NOON + 43200 + 1
        store_totals.flush(sink)
        (path,) = sink.iterdir()
        assert path.name == DAY_FILE and path.stat().st_mtime == NOON - 43200
        files.append(path.read_bytes())
        path.unlink()
    assert files[0] == files[1]
    rows = [json.loads(line) for line in files[0].splitlines()]
    assert len(rows) == len(store_totals.STORE_ITEMS) * len(store_totals.OFFERS | store_totals.STORE_STEPS)
    assert [r for r in rows if r["n"]] == [{"e": "store", "step": "buy_tap", "item": "table", "n": 1},
                                          {"e": "store", "step": "price_shown", "item": "table", "n": 1}]
    assert {k for r in rows for k in r} == {"e", "what", "step", "item", "n"}


def test_a_stop_adds_to_the_day_and_writes_it_whether_or_not_anything_was_counted(
        sink: Path, clock: dict[str, float]) -> None:
    store_totals.flush(sink, closing=True)
    empty = (sink / DAY_FILE).read_text()
    assert _totals(sink) == {}
    _send(_Sock(), TAP)
    store_totals.flush(sink)                                  # today is not over
    assert (sink / DAY_FILE).read_text() == empty
    store_totals.flush(sink, closing=True)
    _send(_Sock(), TAP)
    inode = (sink / DAY_FILE).stat().st_ino
    clock["now"] += store_totals.DAY
    store_totals.flush(sink)
    assert _totals(sink) == {("buy_tap", "table"): 2}
    assert (sink / DAY_FILE).stat().st_ino != inode
    inode = (sink / DAY_FILE).stat().st_ino
    store_totals.flush(sink)                                  # rewritten with nothing new, and nothing counted twice
    assert (sink / DAY_FILE).stat().st_ino != inode
    assert _totals(sink) == {("buy_tap", "table"): 2}


def test_a_failed_write_keeps_the_counts(sink: Path, clock: dict[str, float]) -> None:
    sink.write_text("not a directory")
    _send(_Sock(), TAP)
    clock["now"] += store_totals.DAY
    store_totals.flush(sink)
    sink.unlink()
    store_totals.flush(sink)
    assert _totals(sink) == {("buy_tap", "table"): 1}


def test_the_daily_write_waits_for_the_day_to_end(sink: Path, clock: dict[str, float], monkeypatch: pytest.MonkeyPatch) -> None:
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        if slept:
            raise asyncio.CancelledError
        slept.append(seconds)
        clock["now"] += seconds
    _send(_Sock(), TAP)
    monkeypatch.setattr(store_totals.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        store_totals._daily(lambda: sink).send(None)
    assert slept == [43201.0]
    assert _totals(sink) == {("buy_tap", "table"): 1}


def test_the_server_runs_the_daily_write_and_writes_at_its_stop(sink: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[bool] = []

    async def daily(_sink: object) -> None:
        ran.append(True)
    monkeypatch.setattr(store_totals, "_daily", daily)
    with TestClient(srv.app) as c:
        with c.websocket_connect("/ws") as ws:
            ws.send_json({"type": "client_event", "v": 1, "events": [TAP]})
            ws.send_json({"type": "ping", "nonce": 1})
            _drain(ws, "pong")
        assert not list(sink.glob("ui-store-*"))
    assert ran == [True]
    assert _totals(sink) == {("buy_tap", "table"): 1}


def test_a_socket_counts_each_word_once_per_item_and_a_script_or_our_own_none(
        sink: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sock = _Sock()
    seen = {"e": "store", "step": "price_shown", "item": "companion"}
    offer = {"e": "offer", "what": "priced", "item": "companion"}
    for _ in range(3):
        _send(sock, seen, offer, seen)
    _send(sock, {**seen, "item": "table"}, {"e": "store", "step": "failed"})
    _send(_Sock(), seen, offer, automated=True)
    monkeypatch.setenv("SHENGJI_TEAM_ACCOUNTS", "71,72")
    ours = _Sock()
    telemetry.handshake(ours, IOS_UA, 71)
    _send(ours, seen, offer)
    _send(_Sock(), seen)                                     # another connection is another count
    store_totals.flush(sink, closing=True)
    assert _totals(sink) == {("price_shown", "companion"): 2, ("priced", "companion"): 1, ("price_shown", "table"): 1}


@pytest.mark.parametrize("raw", [
    {"e": "store", "step": "refunded"}, {"e": "store", "step": "bought", "item": "table"}, {"e": "store", "step": "pending"}, {"e": "store", "item": "table"}, {"e": "store", "step": "Buy $3.99"},
    {"e": "offer", "what": "unknown"}, {"e": "offer", "item": "companion"},
    {"e": "screen_end", "name": "room ABCD"}, {"e": "screen_end", "ms": 5}, {"e": "back", "back": "week"},
])
def test_anything_off_the_words_is_dropped(raw: dict[str, Any]) -> None:
    assert telemetry.clean_event(raw) is None


def test_the_new_fields_keep_their_words_and_drop_the_rest() -> None:
    assert telemetry.clean_event({"e": "store", "step": "failed", "item": "com.x.panda", "why": "held"}) == {
        "e": "store", "step": "failed"}
    assert telemetry.clean_event({"e": "screen_end", "t": 9, "name": "play", "ms": 4000, "url": "/x"}) == {
        "e": "screen_end", "t": 9, "name": "play", "ms": 4000}
    for word in telemetry.RETURNS:
        assert telemetry.clean_event({"e": "app_open", "cold": True, "back": word}) == {
            "e": "app_open", "cold": True, "back": word}
    assert telemetry.clean_event({"e": "app_open", "cold": True, "back": "2026-12-23"}) == {"e": "app_open", "cold": True}


def test_every_client_word_is_on_the_server_allow_list() -> None:
    src = (WEB / "telemetry.ts").read_text() + (WEB / "telemetryStamps.ts").read_text()
    for name, words in (("Offer", store_totals.OFFERS), ("StoreStep", store_totals.STORE_STEPS),
                        ("StoreItem", store_totals.STORE_ITEMS), ("Return", telemetry.RETURNS)):
        union = re.search(rf"export type {name} =(.*?);", src, re.DOTALL)
        assert union is not None
        assert set(re.findall(r'"([a-z_]+)"', union.group(1))) == set(words), name


def test_the_store_file_expires_with_the_other_day_files(sink: Path) -> None:
    sink.mkdir(parents=True)
    old = sink / "ui-store-20200101.jsonl"
    old.write_text("{}\n")
    telemetry.prune(sink)
    assert not old.exists()


def test_only_our_own_accounts_are_marked_and_never_which(sink: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def mark(ids: str, user_id: int | None) -> object:
        monkeypatch.setenv("SHENGJI_TEAM_ACCOUNTS", ids)
        sock = _Sock()
        telemetry.handshake(sock, IOS_UA, user_id)
        _send(sock, {"e": "tap", "id": "play"}, kind="linked")
        telemetry.queue_event(sock, "join", mode="casual")
        rows = _rows(sink, "ui-2*.jsonl")[-2:]
        assert len({r.get("team") for r in rows}) == 1
        return rows[0].get("team")
    assert [mark("71, 72", who) for who in (71, 72)] == [True, True]
    # a player's row has no such field; 7 is not 71; one id alone would name its account
    assert [mark("71, 72", who) for who in (7, 712, None)] == [None, None, None]
    assert [mark(ids, 71) for ids in ("", "71", "71,71")] == [None, None, None]
    # one account written two ways is one account, and a list with anything else in it marks nobody
    for ids in ("71,071", "071,71", "71,72,071", "71,72,", "71,x72", "71 72", "71,-72", "71,0", "71,7.2", "71,\u0667\u0662"):
        assert mark(ids, 71) is None, ids
    assert not re.search(r"7[12]\b", re.sub(r'"(?:sid|ts)":[^,}]*', "", "".join(f.read_text() for f in sink.iterdir())))


def test_the_mark_comes_from_the_handshake_account(linking, client, sink: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    _token, cookie, _user = _device(client)
    with closing(sqlite3.connect(linking.STORE.path)) as db:
        (user_id,) = db.execute("SELECT id FROM users").fetchone()

    def team(headers: dict[str, str]) -> object:
        client.cookies.clear()
        with client.websocket_connect("/ws", headers=headers) as ws:
            ws.send_json({"type": "client_event", "v": 1, "events": [{"e": "tap", "id": "play"}]})
            ws.send_json({"type": "ping", "nonce": 1})
            _drain(ws, "pong")
        return _rows(sink, "ui-2*.jsonl")[-1].get("team")
    assert team({"cookie": cookie}) is None
    monkeypatch.setenv("SHENGJI_TEAM_ACCOUNTS", f"{user_id},999999")
    assert team({"cookie": cookie}) is True
    assert team({}) is None
