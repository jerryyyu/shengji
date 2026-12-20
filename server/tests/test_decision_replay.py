"""The served bot decides as recorded, through the server's own deal and bot-turn path
(`scripts/decision_replay.py`).

The replay runs in a fresh process: the server registers the served bot from the
environment at import, which an earlier test in this session may already have done
with another environment.  It inherits this session's engine (`test_checkout.py`), and each engine has its own
recording: the two engines do not make every decision alike on these seeds.  A release renamed from an earlier
one (`RENAMED`) replays against that release's recording, digests included, with only its name mapped.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import random
import subprocess
import sys
from pathlib import Path

import pytest

from shengji.api import server as srv
from shengji.engine.game import Game
from shengji.engine.round import Round
from test_action_semantics import _failed_throw_round

SERVER = Path(__file__).resolve().parents[1]
SCRIPT = SERVER / "scripts" / "decision_replay.py"
ENGINE = "compiled" if os.environ.get("SHENGJI_FAST") == "1" else "pure"
REQUIRE_PACKAGE = os.environ.get("SHENGJI_REQUIRE_PV_PACKAGE") == "1"

spec = importlib.util.spec_from_file_location("decision_replay", SCRIPT)
assert spec is not None and spec.loader is not None
replay = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = replay  # a dataclass resolves its module by name
spec.loader.exec_module(replay)

#: the release whose recording the served release must reproduce
RECORDED = replay.RENAMED.get(replay.RELEASE, replay.RELEASE)
# a subdirectory: readers glob ``releases/r*.json`` as manifests
RECORDING = SERVER / "releases" / "replay" / f"r{RECORDED}.{ENGINE}.json"


def package_dir() -> Path | None:
    """Where the release's packages are, by basename: the release package directory, or
    the one holding the RT5 unified package."""
    if os.environ.get("SHENGJI_RELEASE_PACKAGE_DIR"):
        return Path(os.environ["SHENGJI_RELEASE_PACKAGE_DIR"])
    unified = os.environ.get("SHENGJI_PV_RT5_UNIFIED_PACKAGE_PATH")
    return Path(unified).parent if unified else None


def test_the_served_bot_decides_as_recorded(tmp_path: Path) -> None:
    directory = package_dir()
    if directory is None:
        if REQUIRE_PACKAGE:
            pytest.fail("SHENGJI_REQUIRE_PV_PACKAGE=1 but no release package directory is set")
        pytest.skip("set SHENGJI_RELEASE_PACKAGE_DIR to a directory holding the served release's packages")
    # CI uploads this file, so a recording made on the CI platform can replace a stale one
    observed = Path(os.environ.get("SHENGJI_REPLAY_OUT_DIR", tmp_path)) / f"r{replay.RELEASE}.{ENGINE}.json"
    observed.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "check", str(RECORDING), "--package-dir", str(directory),
         "--log-dir", str(tmp_path / "logs"), "--out", str(observed),
         "--records", str(observed.with_suffix(".records.json")),
         "--modules", str(observed.with_suffix(".modules.json"))],
        capture_output=True, text=True, check=False, cwd=SERVER)
    assert result.returncode == 0, result.stdout[-6000:] + result.stderr[-6000:]
    assert "replay holds" in result.stdout
    assert ("checked against release" in result.stdout) == (RECORDED != replay.RELEASE)


def test_the_recording_names_the_release_and_covers_every_decision_kind() -> None:
    recording = json.loads(RECORDING.read_text())
    assert recording["schema"] == replay.SCHEMA
    assert recording["release"] == RECORDED
    assert recording["games"] == [list(game) for game in replay.GAMES[ENGINE]]
    assert recording["play_limit"] == replay.PLAY_LIMIT[ENGINE]
    kinds = {"declare", "bury", "play", *replay.COMMITTED.values(), "trump"}
    assert {row[0] for row in recording["rows"]} == kinds
    # a declaration was made, not only passed
    assert any(row[0] == "declared" for row in recording["rows"])


def test_the_digest_ignores_wall_clock_fields_only() -> None:
    record = {"seconds": 1.0, "belief_ms": 2, "nested": {"model_seconds": 3, "worlds": 64}}
    timed_again = {"seconds": 9.0, "belief_ms": 7, "nested": {"model_seconds": 8, "worlds": 64}}
    assert replay.record_digest(record) == replay.record_digest(timed_again)
    changed = {"seconds": 1.0, "belief_ms": 2, "nested": {"model_seconds": 3, "worlds": 63}}
    assert replay.record_digest(record) != replay.record_digest(changed)


def test_the_digest_masks_network_floats_and_keeps_their_shape() -> None:
    record = {"value_means": [0.5832960291421307, 0.5556749537512236], "worlds": 64}
    other_cpu = {"value_means": [0.5832960291421306, 0.5556749537512233], "worlds": 64}
    assert replay.record_digest(record) == replay.record_digest(other_cpu)
    one_fewer = {"value_means": [0.5832960291421307], "worlds": 64}
    assert replay.record_digest(record) != replay.record_digest(one_fewer)
    counted = {"value_means": [0.5832960291421307, 0.5556749537512236], "worlds": 63}
    assert replay.record_digest(record) != replay.record_digest(counted)


def test_the_digest_masks_floats_and_keeps_everything_else() -> None:
    record = {"value_means": [0.9985982653236627, 1.25], "selected_index": 3,
              "exact_lead_status": "complete", "work_complete": True}
    rounded = {**record, "value_means": [0.9985980003817719, 1.25]}
    assert replay.record_digest(record) == replay.record_digest(rounded)
    for changed in ({**record, "selected_index": 4}, {**record, "exact_lead_status": "abandoned"},
                    {**record, "work_complete": False}, {**record, "value_means": [0.99]}):
        assert replay.record_digest(record) != replay.record_digest(changed)


def test_differences_tell_a_changed_decision_from_a_changed_record() -> None:
    head = {"schema": replay.SCHEMA, "release": 56, "bot_name": "b", "games": [[5, 2]],
            "bot_seed": 13}
    recorded = {**head, "rows": [["play", 0, ["AS"], "d1"], ["play", 1, ["KS"], "d2"]]}
    observed = {**head, "rows": [["play", 0, ["AS"], "d9"], ["play", 1, ["QS"], "d2"]]}
    problems = replay.differences(recorded, observed)
    assert [problem.split(":")[0] for problem in problems] == ["row 0 record", "row 1 decision"]
    assert replay.differences(recorded, recorded) == []
    assert replay.differences(recorded, {**observed, "rows": []}) == ["rows: recorded 2, observed 0"]


def _recording(release: int, name: str, policy: str, *, picked: int = 2) -> dict[str, object]:
    """A recording whose decision records name their bot, as the served records do."""
    records = [{"policy": policy, "model_ids": {"value": "f4f4127e"}, "seconds": 1.0},
               {"policy": policy, "picked_index": picked}]
    rows = [["declare", 0, False, ["D2"], replay.record_digest(records[0])], ["declared", 0, ["D2"]],
            ["bury", 0, ["3S"], replay.record_digest(records[1])], ["buried", 0, ["3S"]]]
    return {"schema": replay.SCHEMA, "release": release, "bot_name": name, "games": [[5, 1]],
            "play_limit": None, "bot_seed": 13, "rows": rows, "records": records}


def test_a_renamed_release_reproduces_the_earlier_recording_digests_included() -> None:
    old, new = "pv-search-x-prior-1fa201b2-c66a", "pv-search-x-a6b2"
    release = next(iter(replay.RENAMED))
    recorded = _recording(replay.RENAMED[release], old, old)
    observed = _recording(release, new, f"{new}-relax")
    # the name enters every decision record, so every digest moves with it
    assert replay.differences(recorded, observed)
    same = replay.renamed(observed, recorded)
    assert same["release"] == recorded["release"] and same["bot_name"] == old
    assert same["records"][0]["policy"] == f"{old}-relax"
    assert replay.differences(recorded, _recording(recorded["release"], old, f"{old}-relax")) != []
    assert replay.differences(_recording(recorded["release"], old, f"{old}-relax"), same) == []
    # any other change to a record is still a changed digest, and a changed card a changed decision
    other = replay.renamed(_recording(release, new, new, picked=3), recorded)
    assert [p.split(":")[0] for p in replay.differences(recorded, other)] == ["row 2 record"]
    moved = _recording(release, new, new)
    moved["rows"][2][2] = ["4S"]
    assert [p.split(":")[0] for p in replay.differences(recorded, replay.renamed(moved, recorded))] == [
        "row 2 decision"]


def test_only_a_listed_rename_is_compared_across_releases() -> None:
    release = next(iter(replay.RENAMED))
    observed = _recording(release, "new", "new")
    for other in (release - 2, release + 1):
        if other != replay.RENAMED[release]:
            with pytest.raises(replay.ReplayError, match="is not renamed from"):
                replay.renamed(observed, _recording(other, "old", "old"))
    short = {**observed, "records": observed["records"][:1]}
    with pytest.raises(replay.ReplayError, match="2 decision rows but 1 records"):
        replay.renamed(short, _recording(replay.RENAMED[release], "old", "old"))


def test_dump_is_one_row_per_line_and_round_trips() -> None:
    recording = {"schema": replay.SCHEMA, "release": 56, "rows": [["bury", 0, ["3S"], "d"]]}
    text = replay.dump(recording)
    assert json.loads(text) == recording
    assert '\n["bury", 0, ["3S"], "d"]\n' in text


class _Scripted:
    """A bot that plays and declares the cards it was given."""

    policy_name = "scripted"

    def __init__(self, *, play: list[str] | None = None, declare: list[str] | None = None) -> None:
        self.play = play or []
        self.declare = declare
        self.last_decision_record: dict[str, object] | None = None
        self.last_declare_record: dict[str, object] | None = None

    def decide_play(self, rnd: Round, seat: int) -> list[str]:
        self.last_decision_record = {"played": list(self.play)}
        return list(self.play)

    def decide_declare(self, rnd: Round, seat: int, *, final: bool = False) -> list[str] | None:
        self.last_declare_record = {"seat": seat, "final": final}
        return self.declare


def _recorded_room(rnd: Round, bot: _Scripted, tmp_path: Path,
                   monkeypatch: pytest.MonkeyPatch) -> tuple[srv.Room, list[list[object]]]:
    """A room of bots on ``rnd`` whose server path the replay records."""
    def assign(owner: object, **values: object) -> None:
        for name, value in values.items():
            monkeypatch.setattr(owner, name, value)

    game = Game(random.Random(7))
    game.round = rnd
    room = srv.Room(code="REPLAYT", game=game, bot=bot, log_dir=tmp_path,
                    seats=[srv.Seat(str(seat), is_bot=True) for seat in range(4)])
    room.ids = [dict(enumerate(hand)) for hand in rnd.hands]
    room._kitty_given = True
    capture = replay._Capture()
    replay._instrument(srv, capture, bot, assign=assign)
    room.log_event = capture.log
    return room, capture.rows


THROW = ["C7", "C7", "D7", "D7", "H7", "H7"]


@pytest.mark.parametrize(("second_hand", "applied"), [
    (["LJ", "LJ"], ["D7", "D7"]),      # a trump pair beats the residual pair: the throw fails
    (["S9", "S9"], THROW),             # nothing beats a component: the throw stands
])
def test_a_failed_throw_shows_in_the_applied_row(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, second_hand: list[str],
        applied: list[str]) -> None:
    rnd = _failed_throw_round()
    rnd.hands[1] = second_hand
    room, rows = _recorded_room(rnd, _Scripted(play=THROW), tmp_path, monkeypatch)

    async def turn() -> None:
        prepared = await srv._paced_bot_step(room, 0, minimum_turn_seconds=0)
        assert prepared is not None
        async with room.lock:
            assert srv._commit_bot_turn(room, prepared)

    asyncio.run(turn())
    assert [row[:3] for row in rows] == [["played", 0, applied], ["play", 0, THROW]]


def _dealt_until_declarable(seat: int) -> tuple[Round, list[str]]:
    """A dealing round in which ``seat`` holds a legal declaration."""
    rnd = Game(random.Random(5)).start_round()
    while not rnd.declare_options(seat):
        rnd.deal_next()
    return rnd, rnd.declare_options(seat)[0]


@pytest.mark.parametrize("legal", [True, False])
def test_a_refused_declaration_has_no_committed_row(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, legal: bool) -> None:
    rnd, option = _dealt_until_declarable(0)
    wrong = [card for card in rnd.hands[0] if card[1:] != option[0][1:]][:1]
    cards = option if legal else wrong
    room, rows = _recorded_room(rnd, _Scripted(declare=cards), tmp_path, monkeypatch)
    assert asyncio.run(srv._bot_declares(room, [0]))
    attempted = ["declare", 0, False, cards]
    assert [row[:4] for row in rows] == ([attempted, ["declared", 0, cards]] if legal
                                         else [attempted])

