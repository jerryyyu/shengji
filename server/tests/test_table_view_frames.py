"""The ``state`` frames ``state_for`` sends, held byte for byte.

Seeded tables are played in-process through the server's own round
functions, with random declarations, random burials and random legal plays
(so failed throws raise notices), and every seat's frame is taken at points
in every phase: the deal, the declare window, the bury, the play, the round
end and the game end. Each frame is serialised exactly as the websocket
sends it and compared with a recorded digest, so a change that moves,
renames, reorders or re-formats any field of any seat's frame fails here.

``SHENGJI_RECORD_TABLE_VIEW_FRAMES=1`` rewrites the recorded digests; it is
only for a change that means to alter the frames.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
from pathlib import Path

from shengji.ai.heuristic import HeuristicBot
from shengji.engine.game import Game
from shengji.engine.round import actual_play_after
from shengji.harvest.legal import enumerate_legal
from tests.test_accounts import accounts_on, keypair  # noqa: F401
from tests.test_ratings import _user, env  # noqa: F401
from tests.test_server_ws import client  # noqa: F401

GOLDEN = Path(__file__).parent / "fixtures" / "table_view_frames.json"
RECORD = os.environ.get("SHENGJI_RECORD_TABLE_VIEW_FRAMES") == "1"
DEAL_POINTS = frozenset({0, 13, 38, 51, 76, 99})


def _wire(frame: dict) -> bytes:
    """The bytes Starlette's ``send_json`` writes for ``frame``."""
    return json.dumps(frame, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


class _Recorder:
    def __init__(self, srv, room, name):
        self.srv, self.room, self.name = srv, room, name
        self.digests: dict[str, str] = {}
        self.phases: set[str] = set()
        self.seen: set[str] = set()

    def take(self, label: str) -> None:
        game = self.room.game
        for seat in range(4):
            frame = self.srv.state_for(self.room, seat)
            self.phases.add(frame["phase"])
            result = frame["round_result"] or {}
            self.seen.update(k for k in ("rating", "old_levels", "unranked") if k in result)
            self.seen.update(k for k in ("notice", "declare_options", "current_declaration",
                                         "last_trick", "guest") if frame[k])
            key = f"{self.name}/r{game.round_no}/{label}/s{seat}"
            assert key not in self.digests
            self.digests[key] = hashlib.sha256(_wire(frame)).hexdigest()


def _deal_and_declare(rec: _Recorder, rng: random.Random) -> None:
    room = rec.room
    rnd = room.round
    while rnd.phase == "deal":
        seat, idx, code = rnd.deal_next()
        room.ids[seat][idx] = code
        if idx in DEAL_POINTS:
            rec.take(f"deal{idx}")
        options = rnd.declare_options(seat)
        if options and rng.random() < 0.3:
            rnd.declare(seat, rng.choice(options))
            rec.take(f"declared{idx}")
    rec.take("window")
    for seat in rng.sample(range(4), 3):
        options = rnd.declare_options(seat)
        if options and rng.random() < 0.5:
            rnd.declare(seat, rng.choice(options))
            rec.take(f"late{seat}")
        else:
            rnd.pass_declare(seat)
    rec.take("passed")
    rnd.finalize_declare()
    rec.take("bury")


def _bury_and_play(rec: _Recorder, rng: random.Random) -> None:
    srv, room = rec.srv, rec.room
    rnd = room.round
    banker = rnd.banker
    cards = rng.sample(rnd.hands[banker], 8)
    room.sync_kitty()
    rnd.bury(banker, cards)
    room.remove_codes(banker, cards)
    rec.take("buried")
    plays = 0
    while rnd.phase == "play":
        seat = rnd.turn
        prev_last = rnd.last_trick
        legal = enumerate_legal(rnd, seat, cap=256)
        rnd.play(seat, list(rng.choice(legal.actions)))
        room.remove_codes(seat, actual_play_after(rnd, seat, prev_last))
        plays += 1
        if rnd.phase == "round_end":
            srv._finish_round(room)
            rec.take("end")
        elif plays % 9 == 0 or (rnd.notice is not None and not rnd.trick.plays[1:]):
            rec.take(f"play{plays}")


def _play_round(rec: _Recorder, rng: random.Random) -> None:
    from shengji.api import ratings

    room = rec.room
    first = room.game.round_no == 0
    room.game.start_round()
    room.index_round()
    if first:
        room.saved_game = None
        ratings.start(room)
    else:
        ratings.round_started(room)
    _deal_and_declare(rec, rng)
    _bury_and_play(rec, rng)


def _table(srv, name, seats, *, seed, ranked, start, games_to_win, rounds):
    room = srv.Room(code=name, matched=ranked, bot=HeuristicBot())
    room.seats = [
        srv.Seat(name=f"Bot {i}", is_bot=True) if s == "bot"
        else srv.Seat(name=f"P{i}", user_id=s, connected=True)
        for i, s in enumerate(seats)]
    room.game = Game(rng=random.Random(seed), start_level=start, games_to_win=games_to_win)
    rec = _Recorder(srv, room, name)
    rng = random.Random(seed + 1)
    while room.game.round_no < rounds and not room.game.game_over:
        _play_round(rec, rng)
    return rec


def test_every_seat_frame_in_every_phase_is_unchanged(env):  # noqa: F811
    srv, store, _client = env
    alice, _ = _user(store, "alice", "Alice")
    bob, _ = _user(store, "bob", "Bob")
    recs = [
        _table(srv, "CASU", [None, "bot", "bot", "bot"], seed=11, ranked=False,
               start="2", games_to_win=None, rounds=3),
        _table(srv, "RANK", [alice, None, "bot", bob], seed=23, ranked=True,
               start="Q", games_to_win=None, rounds=4),
        _table(srv, "OVER", ["bot", alice, "bot", "bot"], seed=37, ranked=False,
               start="A", games_to_win=1, rounds=40),
    ]
    digests: dict[str, str] = {}
    for rec in recs:
        digests.update(rec.digests)
    phases = set().union(*(rec.phases for rec in recs))
    assert phases == {"deal", "declare", "bury", "play", "round_end", "game_over"}
    assert set().union(*(rec.seen for rec in recs)) == {
        "rating", "old_levels", "unranked", "notice", "declare_options",
        "current_declaration", "last_trick", "guest"}
    assert recs[-1].room.game.game_over
    if RECORD:
        GOLDEN.write_text(json.dumps(digests, indent=0, sort_keys=True) + "\n")
    golden = json.loads(GOLDEN.read_text())
    changed = sorted(k for k in golden if digests.get(k) != golden[k])
    assert not changed, f"{len(changed)} of {len(golden)} frames differ, first {changed[:5]}"
    assert digests.keys() == golden.keys()
