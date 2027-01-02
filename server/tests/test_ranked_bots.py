"""The bots' level at a ranked table (``ranked_bots``).

The opposing pair is the one that makes the evenest game for the people's
hidden skill: two Beginners, two Standards, one Standard and one Advanced, or
two Advanced, or two Beginners in a person's first ranked round; a partner is
always Advanced. It is chosen at each round's start,
logged, and rated at each level's anchor; a person who takes an opposing seat
makes that team Advanced; a missing scorer package plays the served bot; a
round moves the skill by the bots' measured strengths, and neither the skill
nor the level reaches any frame.
"""
from __future__ import annotations

import asyncio
import copy
import json
import sqlite3
from contextlib import closing

import pytest

from shengji.ai.heuristic import HeuristicBot
from shengji.api import ranked_bots, ratings
from tests.test_accounts import _claims, accounts_on, keypair  # noqa: F401
from tests.test_ratings import Table, _events, _force_outcome, _set, _user, env  # noqa: F401
from tests.test_matchmaking import DEVICE_A, _guest_match, _wait_until, wsenv  # noqa: F401
from tests.test_server_ws import _drain, client  # noqa: F401


class FakeRelaxed:
    """Stands in for the relaxed wrap of ``served``: the heuristic's card
    play, every seat it played for recorded on the class (a deep copy of the
    room's bot shares it)."""
    played: list[int] = []
    policy_name = "fake-relaxed"

    def __init__(self, served):
        self.served = served
        self.last_decision_record = None

    def observe_public(self, rnd):
        observe = getattr(self.served, "observe_public", None)
        if observe is not None:
            observe(rnd)

    def decide_play(self, rnd, seat):
        FakeRelaxed.played.append(seat)
        return HeuristicBot.decide_play(self.served, rnd, seat)


class FakeBeginner(FakeRelaxed):
    """Stands in for the Beginner wrap; its plays are recorded on
    ``FakeBeginner.played`` (a list of its own)."""
    played: list[int] = []
    policy_name = "fake-beginner"

    def decide_play(self, rnd, seat):
        FakeBeginner.played.append(seat)
        return HeuristicBot.decide_play(self.served, rnd, seat)


@pytest.fixture(autouse=True)
def fake_relaxed(monkeypatch):
    from shengji.api import server as srv

    FakeRelaxed.played = []
    FakeBeginner.played = []
    monkeypatch.setattr(srv, "make_relaxed_bot", lambda served, seed: FakeRelaxed(served))
    monkeypatch.setattr(srv, "make_beginner_bot", lambda served, seed: FakeBeginner(served))
    return FakeRelaxed


class S:
    """A seat as ``standard_seats`` reads it."""

    def __init__(self, user_id=None, bot=False):
        self.user_id, self.is_bot = user_id, bot


B = S(bot=True)


def _ratings(table):
    return lambda uid: table[uid]


def _skill(store, user_id, skill):
    """An account past its first ranked round, at ``skill``."""
    with closing(sqlite3.connect(store.path)) as db:
        db.execute("UPDATE users SET skill = ?, rated_rounds = 1 WHERE id = ?", (skill, user_id))
        db.commit()


# ------------------------------------------------------------ the rule
# one person's skill at which the release's bots make each opposing pair the evenest
BEGINNER, STANDARD, MIXED, ADVANCED = 800.0, 900.0, 1000.0, 1100.0


@pytest.mark.parametrize("skill, level, seats", [
    (BEGINNER, "beginner", {1, 3}), (853.0, "beginner", {1, 3}), (855.0, "standard", {1, 3}),
    (963.0, "standard", {1, 3}), (964.0, "standard", {1}), (MIXED, "standard", {1}),
    (1036.0, "standard", {1}), (1037.0, "advanced", set()), (ADVANCED, "advanced", set())])
def test_a_solo_players_skill_picks_the_evenest_pair(skill, level, seats):
    assert ranked_bots.table_level([S(1), B, B, B], _ratings({1: skill})) == (level, seats)


def test_the_partners_strength_counts_in_the_team(monkeypatch):
    """A stronger partner bot moves the line to an easier skill."""
    monkeypatch.setitem(ratings.BOT_SKILL, "advanced", 1110.0)
    for skill, seats in ((944.0, {1, 3}), (946.0, {1}), (1054.0, {1}), (1056.0, set())):
        assert ranked_bots.standard_seats([S(1), B, B, B], _ratings({1: skill})) == seats


def test_the_pair_is_the_two_seats_opposing_the_people():
    assert ranked_bots.standard_seats([B, S(1), B, B], _ratings({1: STANDARD})) == {0, 2}
    assert ranked_bots.standard_seats([B, S(1), B, B], _ratings({1: MIXED})) == {0}


@pytest.mark.parametrize("a, b, level, seats", [
    (900.0, 900.0, "beginner", {1, 3}), (1000.0, 1000.0, "standard", {1, 3}),
    (900.0, 1100.0, "standard", {1, 3}), (1040.0, 1040.0, "standard", {1}), (1100.0, 1060.0, "advanced", set())])
def test_two_partners_meet_the_pair_nearest_their_mean(a, b, level, seats):
    assert ranked_bots.table_level([S(1), B, S(2), B], _ratings({1: a, 2: b})) == (level, seats)


@pytest.mark.parametrize("skill", [BEGINNER, MIXED, ADVANCED])
def test_a_first_round_is_against_two_beginners_at_any_skill(skill):
    read = _ratings({1: skill, 2: skill})
    assert ranked_bots.table_level([S(1), B, B, B], read, first_round=True) == ("beginner", {1, 3})
    assert ranked_bots.table_level([S(1), B, S(2), B], read, first_round=True) == ("beginner", {1, 3})
    assert ranked_bots.table_level([S(1), S(2), B, B], read, first_round=True) == ("advanced", set())


def test_who_is_a_newcomer():
    standing = {1: ratings.Standing(800.0, 0), 2: ratings.Standing(800.0, 1)}.get
    assert ranked_bots.is_newcomer(S(1), standing, 5)
    assert not ranked_bots.is_newcomer(S(2), standing, 1)
    assert not ranked_bots.is_newcomer(S(3), standing, 1)     # unread
    assert ranked_bots.is_newcomer(S(None), standing, 1)
    assert not ranked_bots.is_newcomer(S(None), standing, 2)


def test_a_guest_counts_as_a_new_account():
    assert ratings.START_SKILL == 1000.0
    for bots in ([B, B, B], [B, S(2), B]):
        assert (ranked_bots.table_level([S(None), *bots], _ratings({2: 1000.0}))
                == ranked_bots.table_level([S(1), *bots], _ratings({1: 1000.0, 2: 1000.0})))


@pytest.mark.parametrize("skill", [BEGINNER, MIXED])
def test_people_on_both_teams_meet_advanced_everywhere(skill):
    """Every bot partners someone, and a partner is always Advanced."""
    for seats in ([S(1), S(2), B, B], [S(1), B, B, S(2)]):
        assert ranked_bots.standard_seats(seats, _ratings({1: skill, 2: skill})) == set()


def test_an_unreadable_skill_plays_advanced():
    assert ranked_bots.standard_seats([S(1), B, B, B], _ratings({1: None})) == set()


# --------------------------------------------------------- in the room
def _room(srv, seats, ranked=True, code="GRAD"):
    room = srv.Room(code=code, matched=ranked, bot=HeuristicBot())
    room.bot_seed = 1
    room.seats = [srv.Seat(name=f"Bot {i}", is_bot=True) if s == "bot"
                  else srv.Seat(name=f"P{i}", user_id=s, connected=True)
                  for i, s in enumerate(seats)]
    return room


def test_the_ranked_bot_plays_standard_only_for_the_opposing_seats():
    from shengji.api import server as srv
    from shengji.ai import env as play_env
    from shengji.engine.game import Game
    import random

    room = _room(srv, [7, "bot", "bot", "bot"])
    served = room.bot
    ranked_bots.choose(room, srv.make_relaxed_bot, _ratings({7: STANDARD}))
    assert isinstance(room.bot, ranked_bots.RankedBots) and room.bot.served is served
    assert room.bot_level == "advanced" and ranked_bots.standard(room) == {1, 3}
    game = Game(random.Random(4))
    rnd = play_env.prepare_round(game, [HeuristicBot()] * 4)
    while rnd.phase == "play":
        seat = rnd.turn
        rnd.play(seat, copy.deepcopy(room.bot).decide_play(rnd, seat))
    assert FakeRelaxed.played and set(FakeRelaxed.played) == {1, 3}
    # one decision per trick for each opposing seat, none for the partner
    assert FakeRelaxed.played.count(1) == FakeRelaxed.played.count(3) == len(rnd.history)


def test_the_ranked_bot_plays_through_the_server_snapshot_path(tmp_path):
    """``_paced_bot_step`` / ``_commit_bot_turn`` with Standard opponents:
    the opposing seats' cards come from the relaxed bot, the partner's from
    the served one, and the committed copy keeps the room's seat levels."""
    import random

    from shengji.ai import env as play_env
    from shengji.api import server as srv
    from shengji.engine.game import Game

    async def scenario():
        game = Game(random.Random(11))
        play_env.prepare_round(game, [HeuristicBot()] * 4)
        rnd = game.round
        room = srv.Room(code="SNAP", game=game, log_dir=tmp_path, bot=HeuristicBot(), matched=True,
                        seats=[srv.Seat(str(s), is_bot=True) for s in range(4)])
        room.seats[0].is_bot, room.seats[0].user_id, room.seats[0].connected = False, 7, True
        room.bot_seed = 2
        ranked_bots.choose(room, srv.make_relaxed_bot, _ratings({7: STANDARD}))
        assert ranked_bots.standard(room) == {1, 3}
        room.seats[0].is_bot = True               # the bot plays the person's seat here too
        room.ids = [dict(enumerate(hand)) for hand in rnd.hands]
        room._kitty_given = True
        acted = []
        for _ in range(8):
            seat = rnd.turn
            prepared = await srv._paced_bot_step(room, seat, minimum_turn_seconds=0)
            assert prepared is not None and srv._commit_bot_turn(room, prepared)
            acted.append(seat)
            assert isinstance(room.bot, ranked_bots.RankedBots)
            assert room.bot.levels is room.bot_levels
        return acted

    acted = asyncio.run(scenario())
    assert sorted(set(acted)) == [0, 1, 2, 3]
    assert FakeRelaxed.played == [s for s in acted if s in (1, 3)]


def test_an_advanced_table_keeps_the_served_bot_itself():
    from shengji.api import server as srv

    room = _room(srv, [7, "bot", "bot", "bot"])
    served = room.bot
    ranked_bots.choose(room, srv.make_relaxed_bot, _ratings({7: ADVANCED}))
    assert room.bot is served and ranked_bots.standard(room) == frozenset()


@pytest.mark.parametrize("skill, level, fake, relaxed", [
    (BEGINNER, "beginner", FakeBeginner, {1, 3}), (STANDARD, "standard", FakeRelaxed, {1, 3}),
    (MIXED, "standard", FakeRelaxed, {1})])
def test_the_ranked_bot_plays_its_level_only_for_its_seats(skill, level, fake, relaxed):
    from shengji.api import server as srv
    from shengji.ai import env as play_env
    from shengji.engine.game import Game
    import random

    room = _room(srv, [7, "bot", "bot", "bot"])
    served = room.bot
    ranked_bots.choose(room, srv.make_relaxed_bot, _ratings({7: skill}), srv.make_beginner_bot)
    assert isinstance(room.bot, ranked_bots.RankedBots) and room.bot.served is served
    assert type(room.bot.relaxed) is fake and room.bot.level == level
    assert [ranked_bots.level_of(room, s) for s in range(4)] == [
        level if s in relaxed else "advanced" for s in range(4)]
    game = Game(random.Random(4))
    rnd = play_env.prepare_round(game, [HeuristicBot()] * 4)
    while rnd.phase == "play":
        seat = rnd.turn
        bot = copy.deepcopy(room.bot)
        rnd.play(seat, bot.decide_play(rnd, seat))
        assert ranked_bots.played_level(bot) == (level if seat in relaxed else "advanced")
    assert set(fake.played) == relaxed
    other = FakeRelaxed if fake is FakeBeginner else FakeBeginner
    assert other.played == []


def test_a_new_game_at_another_level_rebuilds_the_relaxed_bot():
    from shengji.api import server as srv

    room = _room(srv, [7, "bot", "bot", "bot"])
    ranked_bots.choose(room, srv.make_relaxed_bot, _ratings({7: BEGINNER}), srv.make_beginner_bot)
    assert type(room.bot.relaxed) is FakeBeginner
    ranked_bots.choose(room, srv.make_relaxed_bot, _ratings({7: STANDARD}), srv.make_beginner_bot)
    assert type(room.bot.relaxed) is FakeRelaxed and ranked_bots.level_of(room, 1) == "standard"


def test_without_a_beginner_builder_a_beginner_table_plays_standard():
    from shengji.api import server as srv

    room = _room(srv, [7, "bot", "bot", "bot"])
    ranked_bots.choose(room, srv.make_relaxed_bot, _ratings({7: BEGINNER}))
    assert type(room.bot.relaxed) is FakeRelaxed and ranked_bots.level_of(room, 1) == "standard"


def test_beginner_and_standard_bots_count_1000_and_advanced_1059():
    assert ratings.BEGINNER_BOT_RATING == ratings.STANDARD_BOT_RATING == 1000.0
    assert ratings.BOT_ANCHORS == {"advanced": 1059.0, "standard": 1000.0, "beginner": 1000.0}


def test_a_round_against_beginner_starts_with_the_beginner_anchor():
    from shengji.api import server as srv
    from shengji.engine.game import Game

    room = _room(srv, [7, "bot", "bot", "bot"])
    room.game = Game(start_level="2", games_to_win=None)
    room.game.start_round()
    room.index_round()
    ranked_bots.choose(room, srv.make_relaxed_bot, _ratings({7: BEGINNER}), srv.make_beginner_bot)
    room.ratings = ratings.RoomRatings(game_id="g")
    ratings.round_started(room)
    assert room.ratings.anchors == [ratings.GUEST_RATING, ratings.BEGINNER_BOT_RATING,
                                    ratings.RELAXED_PARTNER_RATING, ratings.BEGINNER_BOT_RATING]


def test_a_missing_beginner_package_plays_the_served_bot_with_the_warning(monkeypatch, tmp_path, caplog):
    import logging

    from shengji.api import server as srv
    from shengji.train import relaxed_play

    monkeypatch.undo()          # the real builders
    monkeypatch.setattr(srv, "RELAXED_SF_PACKAGE", str(tmp_path / "missing.npz"))
    served = HeuristicBot()
    with caplog.at_level(logging.WARNING, logger=srv.__name__):
        assert srv.make_beginner_bot(served, 3) is served
    assert any("beginner bots unavailable" in r.getMessage() for r in caplog.records)
    room = _room(srv, [7, "bot", "bot", "bot"])
    room.bot = served
    ranked_bots.choose(room, srv.make_relaxed_bot, _ratings({7: BEGINNER}), srv.make_beginner_bot)
    assert room.bot is served and ranked_bots.standard(room) == frozenset()
    assert ranked_bots.level_of(room, 1) == "advanced"
    assert relaxed_play.BEGINNER_TAU == 3.0 and relaxed_play.BEGINNER_DELTA == 8.0


def test_the_beginner_bot_names_its_level():
    from shengji.api import server as srv
    from shengji.train import relaxed_play

    assert srv.BEGINNER_BOT == relaxed_play.casual_suffix(
        srv.RELAXED_SF_SHA256, relaxed_play.BEGINNER_TAU, relaxed_play.BEGINNER_DELTA)
    assert srv.BEGINNER_BOT != srv.RELAXED_BOT


def test_a_missing_standard_package_plays_and_rates_advanced():
    from shengji.api import server as srv

    room = _room(srv, [7, "bot", "bot", "bot"])
    served = room.bot
    ranked_bots.choose(room, lambda bot, seed: bot, _ratings({7: STANDARD}))
    assert room.bot is served and ranked_bots.standard(room) == frozenset()


def test_a_casual_table_is_unchanged():
    from shengji.api import server as srv

    room = _room(srv, [7, "bot", "bot", "bot"], ranked=False)
    served = room.bot
    ranked_bots.choose(room, srv.make_relaxed_bot, _ratings({7: STANDARD}))
    assert room.bot is served and room.bot_levels is None and room.bot_level == "advanced"
    casual = srv.Room(code="CASU", bot=HeuristicBot(), bot_level="standard")
    ranked_bots.choose(casual, srv.make_relaxed_bot, _ratings({}))
    assert casual.bot_levels is None and casual.bot_level == "standard"


def test_a_ranked_room_still_refuses_a_bots_setting(tmp_path):
    from shengji.api import server as srv

    with pytest.raises(ValueError):
        srv.Room(code="DDDD", log_dir=tmp_path, matched=True, bot_level="standard")


# ------------------------------------------------------------ invisible
def _frames(srv, room):
    out = {"room": srv.room_json(room, 0), "table": srv.room_table_frame(room, 0)}
    for s in range(4):
        out[f"state{s}"] = srv.state_for(room, s)
    return json.dumps(out, sort_keys=True, default=str)


def test_no_frame_differs_between_a_beginner_a_standard_and_an_advanced_ranked_table():
    from shengji.api import server as srv
    from shengji.engine.game import Game

    game = Game(start_level="2", games_to_win=None)
    game.start_round()
    frames = []
    for skill, level in ((BEGINNER, "beginner"), (MIXED, "standard"), (1200.0, "advanced")):
        room = _room(srv, [7, "bot", 8, "bot"], code="SAME")
        room.game = copy.deepcopy(game)
        room.index_round()
        ranked_bots.choose(room, srv.make_relaxed_bot, _ratings({7: skill, 8: skill}),
                           srv.make_beginner_bot)
        frames.append(_frames(srv, room))
        assert ranked_bots.level_of(room, 1) == level
    assert frames[0] == frames[1] == frames[2]
    assert "standard" not in frames[0] and "beginner" not in frames[0]


# -------------------------------------------------- when it is chosen
def test_the_queue_game_of_a_typical_player_meets_one_of_each_and_logs_it(env):  # noqa: F811
    from tests.test_ratings import _ranked_solo

    srv, store, client = env
    srv.MATCHMAKER.reset()
    try:
        uid, headers = _user(store, "fresh", "Fresh", rating=None)
        _skill(store, uid, MIXED)
        with client.websocket_connect("/ws", headers=headers) as a:
            code, _ = _ranked_solo(srv, a)
            room = srv.rooms[code]
            _settled(room)
            assert ranked_bots.standard(room) == {1}
            assert room.bot_level == "advanced"
            assert room.ratings.anchors == [ratings.GUEST_RATING, ratings.STANDARD_BOT_RATING,
                                            ratings.ADVANCED_BOT_RATING, ratings.ADVANCED_BOT_RATING]
        records = [json.loads(line) for line in (srv.LOG_DIR / f"{code}.jsonl").open()]
        chosen = next(r for r in records if r["e"] == "bot_levels")
        assert chosen["level"] == "standard" and chosen["standard_seats"] == [1]
        uid2, headers2 = _user(store, "strong", "Strong")
        _skill(store, uid2, ADVANCED)
        with client.websocket_connect("/ws", headers=headers2) as b:
            code2, _ = _ranked_solo(srv, b)
            _settled(srv.rooms[code2])
            assert ranked_bots.standard(srv.rooms[code2]) == frozenset()
        records = [json.loads(line) for line in (srv.LOG_DIR / f"{code2}.jsonl").open()]
        chosen = next(r for r in records if r["e"] == "bot_levels")
        assert chosen["level"] == "advanced" and chosen["standard_seats"] == []
    finally:
        srv.MATCHMAKER.reset()


def test_the_queue_game_of_a_weak_player_meets_beginner_and_logs_it(env):  # noqa: F811
    from tests.test_ratings import _ranked_solo

    srv, store, client = env
    srv.MATCHMAKER.reset()
    try:
        uid, headers = _user(store, "fresh", "Fresh", rating=1200.0)
        _skill(store, uid, BEGINNER)              # the shown rating has no say
        with client.websocket_connect("/ws", headers=headers) as a:
            code, _ = _ranked_solo(srv, a)
            room = srv.rooms[code]
            _settled(room)
            assert ranked_bots.standard(room) == {1, 3}
            assert [ranked_bots.level_of(room, s) for s in range(4)] == [
                "advanced", "beginner", "advanced", "beginner"]
            assert type(room.bot.relaxed) is FakeBeginner
            assert room.bot_level == "advanced"
            assert room.ratings.anchors == [ratings.GUEST_RATING, ratings.BEGINNER_BOT_RATING,
                                            ratings.RELAXED_PARTNER_RATING, ratings.BEGINNER_BOT_RATING]
            assert room.ratings.anchors[1] == 1000.0
        records = [json.loads(line) for line in (srv.LOG_DIR / f"{code}.jsonl").open()]
        chosen = next(r for r in records if r["e"] == "bot_levels")
        assert chosen["level"] == "beginner" and chosen["standard_seats"] == [1, 3]
        # the record names seats and the level only, no account
        assert set(chosen) <= {"e", "t", "room", "round", "level", "standard_seats"}
    finally:
        srv.MATCHMAKER.reset()


def test_a_guest_in_the_ranked_queue_meets_beginners_first(env):  # noqa: F811
    srv, store, client = env
    srv.MATCHMAKER.reset()
    try:
        with client.websocket_connect("/ws?device=" + "G" * 22) as g:
            g.send_json({"type": "queue_join", "name": "Guesty"})
            _drain(g, "queue_state")
            g.send_json({"type": "table_start_bots"})
            started = _drain(g, "match_started")
            room = srv.rooms[started["room"]]
            assert room.matched and room.seats[0].user_id is None
            _settled(room)
            assert ranked_bots.standard(room) == {1, 3}
            assert ranked_bots.level_of(room, 1) == "beginner"
            assert room.ratings.anchors == [ratings.GUEST_RATING, ratings.BEGINNER_BOT_RATING,
                                            ratings.RELAXED_PARTNER_RATING, ratings.BEGINNER_BOT_RATING]
    finally:
        srv.MATCHMAKER.reset()


def _settled(room, timeout=10.0):
    """Wait (the server's loop runs in the test client's thread) until the
    round's level has been read."""
    _wait_until(lambda: room.bot_levels is not None and _quiet(room), timeout)


def _quiet(room):
    levels = room.bot_levels
    return not levels.pending


def _bot_levels_records(srv, room):
    path = srv.LOG_DIR / f"{room.code}.jsonl"
    return [r for r in map(json.loads, path.open()) if r["e"] == "bot_levels"]


async def _advance_and_settle(srv, room):
    room.ready = {s for s, sd in enumerate(room.seats) if not sd.is_bot}
    async with room.lock:
        assert await srv.advance_if_all_ready(room)
    for _ in range(1000):
        if _quiet(room):
            break
        await asyncio.sleep(0.01)
    room.deal_task.cancel()
    try:
        await room.deal_task
    except BaseException:   # noqa: BLE001 - the cancelled deal
        pass


def _play_out(srv, room, level_idx=None):
    """Deal the round in play and play it out with the room's bots."""
    if level_idx is not None:
        room.game.level_idx = level_idx
    rnd = room.round
    while rnd.phase == "deal":
        seat, idx, card = rnd.deal_next()
        room.ids[seat][idx] = card
    rnd.finalize_declare()
    if rnd.banker is None:
        rnd.banker = 0
    while rnd.phase in ("bury", "play"):
        assert srv.bot_step(room, rnd.banker if rnd.phase == "bury" else rnd.turn)
    return room.game.result


@pytest.mark.parametrize("person", ["account", "guest"])
def test_the_round_after_a_first_one_is_against_even_opponents(env, monkeypatch, person):  # noqa: F811
    srv, store, _ = env
    uid = _user(store, "newcomer")[0] if person == "account" else None
    _force_outcome(monkeypatch, 30)
    room = Table(srv, [uid, "bot", "bot", "bot"], code="NEWC").room

    async def scenario():
        room.game.start_round()
        room.index_round()
        room.saved_game = None
        ranked_bots.begin_round(room)
        ratings.start(room)
        await ranked_bots.settle_round(room, srv.make_relaxed_bot, srv.make_beginner_bot)
        assert ranked_bots.table_level(room.seats, lambda _: ratings.START_SKILL) == ("standard", {1})
        assert ranked_bots.standard(room) == {1, 3} and ranked_bots.level_of(room, 1) == "beginner"
        _play_out(srv, room)
        await _advance_and_settle(srv, room)
    asyncio.run(scenario())
    ratings.flush()
    assert ranked_bots.standard(room) == {1} and ranked_bots.level_of(room, 1) == "standard"
    assert [r["level"] for r in _bot_levels_records(srv, room)] == ["beginner", "standard"]


@pytest.mark.parametrize("new_game", [False, True])
def test_every_round_reads_the_skill_after_the_last_one_is_settled(env, monkeypatch, new_game):  # noqa: F811
    """A round is written late; the next round's
    level and anchors still come from the skill after that write."""
    import threading
    from shengji.engine.game import A_INDEX

    srv, store, _ = env
    uid, _ = _user(store, "settle")
    _skill(store, uid, 1030.0)
    _force_outcome(monkeypatch, 30)               # the bankers (team 0) go up 2
    table = Table(srv, [uid, "bot", "bot", "bot"], code="SETL")
    room = table.room
    release = threading.Event()
    real = ratings.apply_round

    def late(store_, rec, now=None):
        release.wait(5)
        return real(store_, rec, now)
    monkeypatch.setattr(ratings, "apply_round", late)

    async def scenario():
        room.game.start_round()
        room.index_round()
        room.saved_game = None
        ranked_bots.choose(room, srv.make_relaxed_bot, _ratings({uid: 1030.0}))
        ratings.start(room)
        assert ranked_bots.standard(room) == {1}        # one of each at the start
        result = _play_out(srv, room, [A_INDEX, A_INDEX] if new_game else None)
        assert result.point_scored == new_game and result.winner_team == 0
        asyncio.get_running_loop().call_later(0.2, release.set)   # the write lands later
        await _advance_and_settle(srv, room)
    asyncio.run(scenario())
    ratings.flush()
    assert store.user(uid)["skill"] > 1037
    assert ranked_bots.standard(room) == frozenset()
    assert not isinstance(room.bot, ranked_bots.RankedBots)
    assert room.ratings.anchors == [ratings.GUEST_RATING] + [ratings.ADVANCED_BOT_RATING] * 3
    assert [r["level"] for r in _bot_levels_records(srv, room)] == ["advanced"]


@pytest.mark.parametrize("acting, taken", [(1, 3), (3, 1)])
def test_a_handover_between_search_and_commit_replays_the_turn_at_advanced(tmp_path, acting, taken):
    """A Standard search finished, then a guest took the other Standard seat:
    the acting seat is the guest's Advanced partner now, so the Standard card
    is discarded and the next committed card is the served bot's."""
    import random

    from shengji.ai import env as play_env
    from shengji.api import server as srv
    from shengji.engine.game import Game

    async def scenario():
        game = Game(random.Random(11))
        play_env.prepare_round(game, [HeuristicBot()] * 4)
        rnd = game.round
        room = srv.Room(code="HAND", game=game, log_dir=tmp_path, bot=HeuristicBot(), matched=True,
                        seats=[srv.Seat(str(s), is_bot=True) for s in range(4)])
        room.seats[0].is_bot, room.seats[0].user_id, room.seats[0].connected = False, 7, True
        ranked_bots.choose(room, srv.make_relaxed_bot, _ratings({7: STANDARD}))
        room.seats[0].is_bot = True
        room.ids = [dict(enumerate(hand)) for hand in rnd.hands]
        room._kitty_given = True
        while rnd.turn != acting:
            prepared = await srv._paced_bot_step(room, rnd.turn, minimum_turn_seconds=0)
            assert srv._commit_bot_turn(room, prepared)
        FakeRelaxed.played = []
        prepared = await srv._paced_bot_step(room, acting, minimum_turn_seconds=0)
        assert FakeRelaxed.played == [acting]
        guest = room.seats[taken]
        guest.is_bot, guest.name, guest.connected = False, "Guest", True
        ranked_bots.seat_changed(room, taken)
        assert ranked_bots.standard(room) == frozenset()
        guest.is_bot = True                       # its bot plays on for the test
        assert not srv._commit_bot_turn(room, prepared)
        assert rnd.turn == acting
        again = await srv._paced_bot_step(room, acting, minimum_turn_seconds=0)
        assert srv._commit_bot_turn(room, again)
        assert FakeRelaxed.played == [acting]     # the committed card was not Standard's
    asyncio.run(scenario())


@pytest.mark.parametrize("skill, relaxed", [(STANDARD, {1, 3}), (MIXED, {1})])
@pytest.mark.parametrize("taken", [1, 3])
def test_a_newcomer_on_the_opposing_team_makes_it_advanced(skill, relaxed, taken):
    from shengji.api import server as srv

    room = _room(srv, [7, "bot", "bot", "bot"])
    ranked_bots.choose(room, srv.make_relaxed_bot, _ratings({7: skill}))
    ranked_bots.seat_changed(room, 2)             # the partner's seat: no change
    ranked_bots.seat_changed(room, 0)             # the same player reconnects
    assert ranked_bots.standard(room) == relaxed
    ranked_bots.seat_changed(room, taken)
    assert ranked_bots.standard(room) == frozenset()
    # every copy of the room's bot reads the change
    copied = copy.deepcopy(room.bot)
    assert copied.levels is room.bot.levels and not copied.levels.standard


# ------------------------------------------------------------- rating
def test_standard_bots_are_rated_below_the_advanced_anchor():
    assert ratings.STANDARD_BOT_RATING == 1000.0 < ratings.ADVANCED_BOT_RATING == 1059.0


@pytest.mark.parametrize("attacker_points, won", [(30, True), (200, False)])
def test_a_round_against_standard_is_rated_at_each_levels_anchor(
        env, monkeypatch, attacker_points, won):  # noqa: F811
    """The same result is rated against Standard opponents at 1000 and
    against Advanced at 1059; the partner plays Advanced in both, and counts
    1000 beside Standard opponents and 1059 beside Advanced ones."""
    srv, store, _ = env
    a, _ = _user(store, "vsstd")
    b, _ = _user(store, "vsadv")
    _force_outcome(monkeypatch, attacker_points)   # the human's team banks
    std = Table(srv, [a, "bot", "bot", "bot"], code="STD1")
    ranked_bots.choose(std.room, srv.make_relaxed_bot, _ratings({a: STANDARD}))
    assert ranked_bots.standard(std.room) == {1, 3}
    std.play_round(banker=0)
    adv = Table(srv, [b, "bot", "bot", "bot"], code="ADV1")
    adv.play_round(banker=0)
    e_std, = _events(store, "SELECT * FROM rating_events WHERE user_id = ?", a)
    e_adv, = _events(store, "SELECT * FROM rating_events WHERE user_id = ?", b)
    banker = ratings.BANKER_ADVANTAGE_PRESET
    assert e_adv["expected"] == pytest.approx(ratings.expected_score((1000.0 + 1059.0) / 2 + banker, 1059.0))
    assert e_std["expected"] == pytest.approx(ratings.expected_score(1000.0 + banker, 1000.0))
    assert e_std["actual"] == e_adv["actual"] and bool(e_std["won"]) is won


def test_a_1000_player_gains_for_a_win_what_an_equal_loss_costs_at_standard():
    rec_anchors = [ratings.BOT_RATING, ratings.STANDARD_BOT_RATING,
                   ratings.RELAXED_PARTNER_RATING, ratings.STANDARD_BOT_RATING]
    assert ratings.team_strengths(rec_anchors, banker_team=0) == (1000.0 + ratings.BANKER_ADVANTAGE_PRESET, 1000.0)
    even = ratings.expected_score(1000.0, 1000.0)
    assert all(0.5 + n / 6 - even == pytest.approx(even - (0.5 - n / 6)) for n in (1, 2, 3))


def test_a_round_earns_the_same_against_one_of_each_as_against_two_standards():
    def expected(rating, relaxed):
        seats = [rating] + [ratings.bot_anchor(s, relaxed, "standard") for s in (1, 2, 3)]
        return ratings.expected_score(*ratings.team_strengths(seats, banker_team=0))
    for rating in (800.0, 1000.0, 1200.0):
        assert expected(rating, {1}) == pytest.approx(expected(rating, {1, 3}))


@pytest.mark.parametrize("attacker_points", [30, 200])
def test_a_round_moves_the_hidden_skill_by_the_bots_measured_strengths(
        env, monkeypatch, attacker_points):  # noqa: F811
    srv, store, client = env
    uid, headers = _user(store, "hidden", rating=800.0)
    _force_outcome(monkeypatch, attacker_points)
    table = Table(srv, [uid, "bot", "bot", "bot"], code="SKIL")
    ranked_bots.choose(table.room, srv.make_relaxed_bot, _ratings({uid: MIXED}))
    table.play_round(banker=0)
    ratings.flush()
    event, = _events(store, "SELECT * FROM rating_events WHERE user_id = ?", uid)
    us, them = (1000.0 + 1073.0) / 2 + ratings.BANKER_ADVANTAGE_PRESET, (1000.0 + 1073.0) / 2
    assert event["skill_before"] == 1000.0
    assert event["skill_expected"] == pytest.approx(ratings.expected_score(us, them))
    user = store.user(uid)
    assert user["skill"] == pytest.approx(1000.0 + 40.0 * (event["actual"] - event["skill_expected"]))
    assert user["skill_rounds"] == 1
    for path in ("/api/me", "/api/me/stats", "/api/leaderboard"):
        answer = client.get(path, headers=headers)
        assert answer.status_code == 200 and "skill" not in answer.text, path


def test_a_round_left_to_the_bot_leaves_the_skill_alone(env, monkeypatch):  # noqa: F811
    srv, store, _ = env
    uid, _ = _user(store, "gone")
    _force_outcome(monkeypatch, 200)
    table = Table(srv, [uid, "bot", "bot", "bot"], code="GONE")
    table.start_round(banker=0)
    ratings.seat_left(table.room, 0)
    table.room.seats[0].is_bot, table.room.seats[0].left_by_choice = True, True
    table.finish()
    ratings.flush()
    event, = _events(store, "SELECT * FROM rating_events WHERE user_id = ?", uid)
    assert event["abandoned"] and event["delta"] < 0
    assert (store.user(uid)["skill"], store.user(uid)["skill_rounds"]) == (1000.0, 0)


def test_the_skills_k_falls_to_its_floor():
    assert [round(ratings.skill_k(n), 1) for n in (0, 20, 40, 400)] == [40.0, 25.0, 17.5, 10.0]


def test_an_800_player_against_beginners_counts_partner_and_opponents_1000(
        env, monkeypatch):  # noqa: F811
    from shengji.api import server as srv

    _, store, _ = env
    a, _ = _user(store, "begin", rating=800.0)
    _force_outcome(monkeypatch, 30)
    table = Table(srv, [a, "bot", "bot", "bot"], code="BEG1")
    ranked_bots.choose(table.room, srv.make_relaxed_bot, _ratings({a: BEGINNER}), srv.make_beginner_bot)
    assert ranked_bots.level_of(table.room, 1) == "beginner"
    table.start_round(banker=0)
    assert table.room.ratings.anchors[1:] == [1000.0, 1000.0, 1000.0]
    table.finish()
    event, = _events(store, "SELECT * FROM rating_events WHERE user_id = ?", a)
    team = (800.0 + 1000.0) / 2 + ratings.BANKER_ADVANTAGE_PRESET
    assert event["expected"] == pytest.approx(ratings.expected_score(team, 1000.0))


# ------------------------------------------- an account signs in at the deal
@pytest.mark.parametrize("skill, standard", [(STANDARD, {1, 3}), (ADVANCED, set())])
def test_a_guest_who_signs_in_during_the_opening_deal_is_read_as_the_account(
        wsenv, monkeypatch, skill, standard):  # noqa: F811
    """The guest's seat changes account while the round's level is pending:
    the level is read for the account now seated,
    and the seat keeps the guest anchor it opened the round with."""
    srv, store, client, clock = wsenv
    monkeypatch.setattr(srv, "DEAL_DELAY", 0.03)          # an opening deal of ~3 s
    monkeypatch.setattr(srv, "ROOM_TTL", 30.0)  # the guest disconnects; keep its room past the sign-in
    code, token = _guest_match(client)
    room = srv.rooms[code]
    assert room.bot_levels.pending and room.round.phase == "deal"
    uid, headers = _user(store, "signer", "Acct Person")
    _skill(store, uid, skill)
    with client.websocket_connect(f"/ws?device={DEVICE_A}", headers=headers) as a:
        a.send_json({"type": "table_join", "expect": "room", "code": code, "token": token})
        _drain(a, "state")
        assert room.seats[0].user_id == uid
        assert room.bot_levels.pending              # still the opening deal
        _settled(room)
        assert ranked_bots.standard(room) == standard
        anchor = ratings.STANDARD_BOT_RATING if standard else ratings.ADVANCED_BOT_RATING
        partner = ratings.RELAXED_PARTNER_RATING if standard else ratings.ADVANCED_BOT_RATING
        assert room.ratings.anchors == [ratings.GUEST_RATING, anchor, partner, anchor]


def test_a_guest_who_signs_in_during_the_deal_is_rated_beside_as_the_guest_it_opened_as(
        env, monkeypatch):  # noqa: F811
    """A guest opens the round, signs in as an account during the deal:
    the level is read for the account (Standard, its package missing here,
    so Advanced), and the partner's stored expected score counts the seat
    as the 800 guest it opened as and the bots at 1059."""
    from shengji.api import server as srv

    _, store, _ = env
    partner, _ = _user(store, "partner", rating=800.0)    # a new account
    signer, _ = _user(store, "signer", rating=700.0)
    _force_outcome(monkeypatch, 30)
    table = Table(srv, [None, "bot", partner, "bot"], code="SIGN")
    table.start_round(banker=0)
    room = table.room
    assert room.ratings.kinds[0] == ratings.GUEST
    assert room.ratings.anchors == [800.0, 1059.0, ratings.GUEST_RATING, 1059.0]
    ranked_bots.begin_round(room)
    room.seats[0].user_id = signer                        # signed in during the deal

    def unavailable(served, seed):
        return served
    asyncio.run(ranked_bots.settle_round(room, unavailable, unavailable))
    assert ranked_bots.standard(room) == frozenset()
    assert room.ratings.anchors == [800.0, 1059.0, ratings.GUEST_RATING, 1059.0]
    table.finish()
    ratings.flush()
    event, = _events(store, "SELECT * FROM rating_events WHERE user_id = ?", partner)
    team = (800.0 + 800.0) / 2 + ratings.BANKER_ADVANTAGE_PRESET
    assert event["expected"] == pytest.approx(ratings.expected_score(team, 1059.0))
    assert event["expected"] == pytest.approx(0.220859, abs=1e-6)
    assert _events(store, "SELECT * FROM rating_events WHERE user_id = ?", signer) == []


def test_a_seat_that_changes_during_the_settling_read_is_read_again(env, monkeypatch):  # noqa: F811
    from shengji.api import server as srv

    _, store, _ = env
    low, _ = _user(store, "low")
    high, _ = _user(store, "high")
    _skill(store, low, STANDARD)
    _skill(store, high, ADVANCED)
    table = Table(srv, [None, "bot", "bot", "bot"], code="RETR")
    room = table.room
    reads = []
    real = ranked_bots._ordered_read

    def read(uids):
        reads.append(list(uids))
        if len(reads) == 1:
            room.seats[0].user_id = high          # the seat changed hands during the read
        return real(uids)
    monkeypatch.setattr(ranked_bots, "_ordered_read", read)

    async def scenario():
        room.game.start_round()
        room.index_round()
        room.saved_game = None
        ranked_bots.begin_round(room)
        ratings.start(room)
        room.seats[0].user_id = low               # signed in after the round's read
        await ranked_bots.settle_round(room, srv.make_relaxed_bot)
    asyncio.run(scenario())
    assert reads == [[low], [high]]
    assert ranked_bots.standard(room) == frozenset()


def test_a_round_replaced_during_the_settling_read_changes_nothing(env):  # noqa: F811
    import concurrent.futures

    srv, store, _ = env
    uid, _ = _user(store, "replaced")
    room = Table(srv, [uid, "bot", "bot", "bot"], code="REPL").room

    async def scenario():
        room.game.start_round()
        room.index_round()
        room.saved_game = None
        ranked_bots.begin_round(room)
        ratings.start(room)
        held = concurrent.futures.Future()
        room.ratings.standing = held
        task = asyncio.create_task(ranked_bots.settle_round(room, srv.make_relaxed_bot))
        await asyncio.sleep(0)
        room.game.start_round()                   # another round replaced it during the read
        room.index_round()
        held.set_result({uid: ratings.Standing(1000.0, 1)})
        await task
    asyncio.run(scenario())
    assert room.bot_levels.pending and ranked_bots.standard(room) == frozenset()
    assert ranked_bots.level_of(room, 1) == "advanced" and not isinstance(room.bot, ranked_bots.RankedBots)
