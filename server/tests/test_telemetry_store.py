"""The Collection's store counts, the last screen, a device's return and the team's mark."""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from shengji.api import telemetry
from tests.test_accounts import accounts_on, keypair  # noqa: F401
from tests.test_device_accounts_link import _device, linking  # noqa: F401
from tests.test_server_ws import _drain, client  # noqa: F401

IOS_UA = "Mozilla/5.0 (iPhone) AppleWebKit/605.1.15 Mobile/15E148 ShengjiApp/1.0.7"
WEB = Path(__file__).resolve().parents[2] / "web/src"


@pytest.fixture
def sink(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    out = tmp_path / "telemetry"
    monkeypatch.setenv("SHENGJI_TELEMETRY_DIR", str(out))
    return out


class _Sock:
    """A stand-in socket object: telemetry keeps its state on it."""


def _rows(directory: Path, pattern: str) -> list[dict[str, Any]]:
    return [json.loads(line) for f in sorted(directory.glob(pattern)) for line in f.read_text().splitlines()]


def _send(sock: object, *events: dict[str, Any], kind: str = "guest", **stamps: object) -> int:
    return telemetry.receive(sock, {"v": 1, "platform": "ios_app", **stamps, "events": list(events)}, kind)


def test_a_store_step_is_counted_apart_with_no_sid_and_no_time(sink: Path) -> None:
    sock = _Sock()
    telemetry.handshake(sock, IOS_UA)
    step = {"e": "store", "t": 5000, "step": "bought", "item": "table", "product": "koi", "price": "$3.99", "id": "7"}
    assert _send(sock, {"e": "tap", "id": "play"}, step, kind="linked",
                 form="phone", first_visit=False, days_since_first="2-7", session_n="2", lang="en") == 1
    assert _rows(sink, "ui-store-*.jsonl") == [
        {"e": "store", "step": "bought", "item": "table", "who": "linked", "platform": "ios_app", "app_version": "1.0.7"}]
    assert [r["e"] for r in _rows(sink, "ui-2*.jsonl")] == ["tap"]
    (path,) = sink.glob("ui-store-*.jsonl")
    assert path.stat().st_mtime % 3600 == 0


def test_a_socket_counts_each_word_once_per_item_and_a_script_none(sink: Path) -> None:
    sock = _Sock()
    seen = {"e": "store", "step": "price_shown", "item": "companion"}
    offer = {"e": "offer", "what": "priced", "item": "companion"}
    for _ in range(3):
        _send(sock, seen, offer, seen)
    _send(sock, {**seen, "item": "table"})
    _send(_Sock(), seen, offer, automated=True)
    assert [(r["e"], r.get("step") or r.get("what"), r["item"]) for r in _rows(sink, "ui-store-*.jsonl")] == [
        ("store", "price_shown", "companion"), ("offer", "priced", "companion"), ("store", "price_shown", "table")]
    _send(_Sock(), seen)                                     # another connection is another count
    assert len(_rows(sink, "ui-store-*.jsonl")) == 4


@pytest.mark.parametrize("raw", [
    {"e": "store", "step": "refunded"}, {"e": "store", "item": "table"}, {"e": "store", "step": "Buy $3.99"},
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
    for name, words in (("Offer", telemetry.OFFERS), ("StoreStep", telemetry.STORE_STEPS),
                        ("StoreItem", telemetry.STORE_ITEMS), ("Return", telemetry.RETURNS)):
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
        _send(sock, {"e": "tap", "id": "play"}, {"e": "store", "step": "bought", "item": "table"}, kind="linked")
        telemetry.queue_event(sock, "join", mode="casual")
        rows = _rows(sink, "ui-2*.jsonl")[-2:] + _rows(sink, "ui-store-*.jsonl")[-1:]
        assert len({r.get("team") for r in rows}) == 1
        return rows[0].get("team")
    assert [mark("71, 72", who) for who in (71, 72)] == [True, True]
    # a player's row has no such field; 7 is not 71; one id alone would name its account
    assert [mark("71, 72", who) for who in (7, 712, None)] == [None, None, None]
    assert [mark(ids, 71) for ids in ("", "71", "71,71")] == [None, None, None]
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
