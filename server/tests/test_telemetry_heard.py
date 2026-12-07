"""The install-source answer (web/src/heardFrom.ts): counted as its enum and platform alone."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from shengji.api import telemetry

IOS_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 "
          "(KHTML, like Gecko) Mobile/15E148 ShengjiApp/1.0.5")


@pytest.fixture
def sink(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    out = tmp_path / "telemetry"
    monkeypatch.setenv("SHENGJI_TELEMETRY_DIR", str(out))
    return out


class _Sock:
    """A stand-in socket object: telemetry keeps its state on it."""


def _rows(directory: Path, pattern: str) -> list[dict]:
    return [json.loads(line) for f in sorted(directory.glob(pattern)) for line in f.read_text().splitlines()]


def _heard(directory: Path) -> list[dict]:
    return _rows(directory, "ui-src-*.jsonl")


def _batch(platform: str, *events: dict, automated: bool = False) -> dict:
    msg = {"v": 1, "platform": platform, "events": list(events)}
    if automated:
        msg["automated"] = True
    return msg


@pytest.mark.parametrize("source", sorted(telemetry.HEARD_SOURCES))
def test_an_answer_is_counted_with_its_platform_alone(sink: Path, source: str) -> None:
    sock = _Sock()
    telemetry.handshake(sock, IOS_UA)
    msg = {**_batch("ios_app", {"e": "heard", "t": 5000, "source": source, "text": "my friend Mei", "name": "J"}),
           "form": "phone", "first_visit": True, "days_since_first": "0", "session_n": "1", "lang": "zh"}
    assert telemetry.receive(sock, msg, "device") == 0     # no event row of the socket
    assert _heard(sink) == [{"e": "heard", "source": source, "platform": "ios_app"}]
    assert _rows(sink, "ui-2*.jsonl") == []
    assert _rows(sink, "ui-id-*.jsonl") == []


def test_a_socket_counts_one_answer_and_a_script_none(sink: Path) -> None:
    sock = _Sock()
    for source in ("tiktok", "red"):
        telemetry.receive(sock, _batch("web", {"e": "heard", "source": source}), "guest")
    telemetry.receive(_Sock(), _batch("web", {"e": "heard", "source": "friend"}, automated=True), "guest")
    assert _heard(sink) == [{"e": "heard", "source": "tiktok", "platform": "web"}]


def test_an_answer_off_its_enum_is_dropped_and_its_batch_mates_kept(sink: Path) -> None:
    assert telemetry.clean_event({"e": "heard", "source": "instagram"}) is None
    sock = _Sock()
    telemetry.receive(sock, _batch("web", {"e": "heard", "source": "Google search"}, {"e": "tap", "id": "play"}), "guest")
    assert _heard(sink) == []
    telemetry.receive(sock, _batch("pwa", {"e": "tap", "id": "play"}, {"e": "heard", "source": "app_store"}), "guest")
    assert _heard(sink) == [{"e": "heard", "source": "app_store", "platform": "pwa"}]
    taps = _rows(sink, "ui-2*.jsonl")
    assert [r["e"] for r in taps] == ["tap", "tap"]
    assert all("source" not in r for r in taps)


def test_a_batch_with_no_platform_counts_the_answer_alone(sink: Path) -> None:
    telemetry.receive(_Sock(), {"v": 1, "events": [{"e": "heard", "source": "other"}]}, "guest")
    assert _heard(sink) == [{"e": "heard", "source": "other"}]


def test_the_answer_file_expires_with_the_other_day_files(sink: Path) -> None:
    sink.mkdir(parents=True)
    old = sink / "ui-src-20200101.jsonl"
    old.write_text("{}\n")
    telemetry.prune(sink, now=telemetry.time.time())
    assert not old.exists()


def test_every_client_answer_is_on_the_server_allow_list() -> None:
    src = (Path(__file__).resolve().parents[2] / "web/src/heardFrom.ts").read_text()
    union = re.search(r"export type HeardSource =(.*?);", src, re.DOTALL)
    assert union is not None
    assert set(re.findall(r'"([a-z_]+)"', union.group(1))) == set(telemetry.HEARD_SOURCES)


def test_a_shown_ask_is_counted_with_its_platform_alone_once_per_socket(sink: Path) -> None:
    assert telemetry.clean_event({"e": "heard_shown", "t": 900, "sid": "x", "name": "J"}) == {"e": "heard_shown", "t": 900}
    sock = _Sock()
    telemetry.handshake(sock, IOS_UA)
    msg = {**_batch("ios_app", {"e": "tap", "id": "play"}, {"e": "heard_shown", "t": 900}),
           "form": "phone", "first_visit": True, "days_since_first": "0", "session_n": "1", "lang": "en"}
    assert telemetry.receive(sock, msg, "device") == 1     # the tap alone is the socket's row
    telemetry.receive(sock, _batch("ios_app", {"e": "heard_shown"}, {"e": "heard", "source": "red"}), "device")
    telemetry.receive(_Sock(), _batch("web", {"e": "heard_shown"}, automated=True), "guest")
    assert _heard(sink) == [{"e": "heard_shown", "platform": "ios_app"},
                            {"e": "heard", "source": "red", "platform": "ios_app"}]
    assert [r["e"] for r in _rows(sink, "ui-2*.jsonl")] == ["tap"]


def test_the_shown_and_answer_events_the_client_sends_are_the_counted_ones() -> None:
    src = (Path(__file__).resolve().parents[2] / "web/src/telemetry.ts").read_text()
    sent = set(re.findall(r'e: "(heard[a-z_]*)"', src))
    assert sent == set(telemetry.SOURCE_EVENTS)
