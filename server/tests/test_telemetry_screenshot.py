"""A screenshot in the iOS app (web/src/screenshots.ts): kept as the enum of the screen it was on."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from shengji.api import telemetry


class _Sock:
    """A stand-in socket object: telemetry keeps its state on it."""


@pytest.mark.parametrize("screen", sorted(telemetry.SCREENSHOT_SCREENS))
def test_a_known_screen_is_kept_alone(screen: str) -> None:
    raw = {"e": "screenshot", "t": 7, "screen": screen, "room": "ABCD", "image": "x", "name": "Mei"}
    assert telemetry.clean_event(raw) == {"e": "screenshot", "t": 7, "screen": screen}


@pytest.mark.parametrize("bad", ["table", "ABCD", "", 1, True, None, ["home"]])
def test_an_unknown_screen_drops_the_event(bad: object) -> None:
    assert telemetry.clean_event({"e": "screenshot", "t": 7, "screen": bad}) is None


def test_a_batch_writes_only_the_known_screens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHENGJI_TELEMETRY_DIR", str(tmp_path))
    events = [{"e": "screenshot", "t": 1, "screen": "round_result"}, {"e": "screenshot", "t": 2, "screen": "ABCD"},
              {"e": "screenshot", "t": 3}]
    assert telemetry.receive(_Sock(), {"v": 1, "platform": "ios_app", "events": events}, "guest") == 1
    rows = [json.loads(line) for f in tmp_path.glob("ui-*.jsonl") for line in f.read_text().splitlines()]
    assert [(r["e"], r["screen"], r["platform"]) for r in rows] == [("screenshot", "round_result", "ios_app")]


def test_the_page_and_the_server_name_the_same_screens() -> None:
    src = (Path(__file__).resolve().parents[2] / "web/src/telemetry.ts").read_text()
    union = re.search(r"export type ScreenshotScreen =(.*?);", src, re.DOTALL)
    assert union is not None
    assert set(re.findall(r'"([a-z_]+)"', union.group(1))) == set(telemetry.SCREENSHOT_SCREENS)
