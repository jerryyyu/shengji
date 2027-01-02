"""Advanced's own bot (``shengji.api.advanced_bot``).

Witnesses: unset, every level is built on the release's bot; set, an Advanced room plays the package
and Standard, Beginner and a ranked table's relaxed seats still bury and play on the release's bot;
a missing, changed or refused package file stops the server's start; what the library is asked holds
no hidden card, keeps a failed throw's cards after its notice has gone and forgets them at the next
deal; a whole round plays through the server's snapshot path; two rooms never search at once.
The library and its networks are not in this repository, so a stand-in answers for them here.
"""
import asyncio
import copy
import hashlib
import json
import os
import random
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from shengji.ai import env as play_env
from shengji.ai.heuristic import HeuristicBot
from shengji.api import advanced_bot, ranked_bots, server
from shengji.engine.game import Game

SHA = "ab" * 32


class StandIn:
    """Answers as the heuristic bot would, in the library's card numbers."""
    name = "native-abababab"

    def __init__(self):
        self.asked = []
        self.turn = None

    def __deepcopy__(self, memo):
        return self

    def choose(self, data, seed, seconds):
        self.asked.append((list(data), seed, seconds))
        rnd, seat, bury = self.turn
        cards = (HeuristicBot().decide_bury if bury else HeuristicBot().decide_play)(rnd, seat)
        code = advanced_bot._layouts()[rnd.trump_suit, rnd.trump_rank][1]
        return [code[c] for c in cards]

    def declare(self, counts, *rest):
        return -1


class TellsTheStandIn(advanced_bot.AdvancedBot):
    def _decide(self, rnd, seat, seconds, *, bury):
        self.search.turn = copy.deepcopy(rnd), seat, bury
        return super()._decide(rnd, seat, seconds, bury=bury)


@pytest.fixture
def advanced(monkeypatch):
    search = StandIn()
    monkeypatch.setenv("SHENGJI_BOT", "smart")
    monkeypatch.setenv(advanced_bot.SETTING, SHA)
    monkeypatch.setattr(advanced_bot, "configured", lambda: search)
    monkeypatch.setattr(advanced_bot, "AdvancedBot", TellsTheStandIn)
    return search


class Relaxed:
    def __init__(self, served):
        self.served, self.policy_name, self.seats = served, "relaxed", []

    def observe_public(self, rnd):
        self.served.observe_public(rnd) if hasattr(self.served, "observe_public") else None

    def decide_play(self, rnd, seat):
        return self.served.decide_play(rnd, seat)


def _played(seed=11):
    game = Game(random.Random(seed))
    play_env.prepare_round(game, [HeuristicBot()] * 4)
    return game


def _room(game, tmp_path, **kw):
    room = server.Room(code="ADVA", game=game, log_dir=tmp_path, bot_seed=5,
                       seats=[server.Seat(str(s), is_bot=True) for s in range(4)], **kw)
    if game:
        room.ids = [dict(enumerate(hand)) for hand in game.round.hands]
        room._kitty_given = True
    return room


def test_without_the_setting_the_release_plays_advanced(monkeypatch, tmp_path):
    monkeypatch.delenv(advanced_bot.SETTING, raising=False)
    monkeypatch.setenv("SHENGJI_BOT", "smart")
    assert advanced_bot.configured() is None and advanced_bot.health() is None
    assert server.Room(code="NONE", log_dir=tmp_path).bot.policy_name == "smart"


def test_only_advanced_rooms_play_the_package(advanced, monkeypatch, tmp_path):
    from shengji.train import relaxed_play
    wrapped = []
    for build in ("build_casual", "build_beginner"):
        monkeypatch.setattr(relaxed_play, build, lambda served, *a, **kw: wrapped.append(served) or Relaxed(served))
    assert _room(None, tmp_path).bot.policy_name == advanced.name
    for level in ("standard", "beginner"):
        room = _room(None, tmp_path, bot_level=level)
        assert room.bot_level == level and room.bot.relaxed.served.policy_name == "smart"
        assert room.bot.served.policy_name == advanced.name     # a person's partner
    assert [bot.policy_name for bot in wrapped] == ["smart", "smart"]
    health = asyncio.run(server.healthz())
    assert (health["bot"], health["advanced"]) == ("smart", advanced.name)


def test_a_ranked_table_keeps_its_relaxed_seats_on_the_release(advanced, tmp_path):
    ours = advanced_bot.build(5)
    release = advanced_bot.release_bot(ours, 5)
    assert release.policy_name == "smart" and advanced_bot.release_bot(release, 5) is release
    levels = ranked_bots.SeatLevels(standard={1, 3})
    bot = copy.deepcopy(ranked_bots.RankedBots(Relaxed(release), levels, served=ours))
    assert bot.served.policy_name == advanced.name and bot.relaxed.served.policy_name == "smart"
    assert advanced_bot.searches(bot) and ranked_bots.served_bot(bot) is bot.served
    rnd = _played().round
    bot.decide_play(rnd, rnd.turn)
    assert len(advanced.asked) == (rnd.turn in (0, 2))
    asked = len(advanced.asked)
    game = Game(random.Random(4))
    game.start_round()
    bury = game.round
    while bury.phase == "deal":
        bury.deal_next()
    bury.finalize_declare()
    for seat in range(4):
        bury.banker = bury.turn = seat
        bury.hands[seat] = bury.hands[seat][:25] + list(bury.kitty)
        bot.decide_bury(bury, seat)
    assert len(advanced.asked) == asked + 2


def _search_input(advanced, rnd, bot=None):
    advanced.asked.clear()
    (bot or advanced_bot.build(5)).decide_play(rnd, rnd.turn)
    return advanced.asked[0]


def test_the_search_is_told_no_hidden_card(advanced):
    rnd = _played().round
    seat = rnd.turn
    before = _search_input(advanced, rnd)
    others = [s for s in range(4) if s != seat]
    other = copy.deepcopy(rnd)
    other.hands[others[0]], other.hands[others[1]] = other.hands[others[1]], other.hands[others[0]]
    if seat != rnd.banker:
        other.buried = other.hands[others[2]][:8]
    assert _search_input(advanced, other) == before


def test_a_failed_throws_cards_outlive_its_notice_and_end_with_the_round(advanced):
    rnd = _played().round
    bot, seat = advanced_bot.build(5), rnd.turn
    clean = _search_input(advanced, rnd, bot)[0]
    held = rnd.hands[(seat + 1) % 4][0]
    rnd.notice = {"id": 1, "kind": "failed_throw", "seat": (seat + 1) % 4, "attempted": [held], "forced": [held]}
    bot.observe_public(rnd)
    rnd.notice = None
    told = _search_input(advanced, rnd, bot)[0]
    code = advanced_bot._layouts()[rnd.trump_suit, rnd.trump_rank][1]
    assert told != clean and told[-3:] == [-1 - -1, 1, code[held]]
    assert bot._throws and not (bot.observe_public(_played(12).round) or bot._throws)


def test_an_answer_the_seat_does_not_hold_is_refused(advanced, monkeypatch):
    rnd = _played().round
    other = next(c for c in rnd.hands[(rnd.turn + 1) % 4] if c not in rnd.hands[rnd.turn])
    code = advanced_bot._layouts()[rnd.trump_suit, rnd.trump_rank][1][other]
    monkeypatch.setattr(advanced, "choose", lambda *a: [code])
    with pytest.raises(RuntimeError, match="does not hold"):
        advanced_bot.build(5).decide_play(rnd, rnd.turn)


def test_a_round_plays_to_its_end_through_the_server_path(advanced, tmp_path):
    async def scenario():
        game = _played()
        room, rnd = _room(game, tmp_path), game.round
        while rnd.phase == "play":
            prepared = await server._paced_bot_step(room, rnd.turn, minimum_turn_seconds=0)
            assert server._commit_bot_turn(room, prepared)
        return room
    room = asyncio.run(scenario())
    log = [json.loads(line) for line in (tmp_path / "ADVA.jsonl").open()]
    searched = [r for r in log if r["e"] == "model_search" and r["event"] == "completed"]
    assert room.round.phase == "round_end" and {r["policy"] for r in searched} == {advanced.name}


def test_a_cancelled_search_commits_nothing_and_gives_its_permit_back(advanced, tmp_path, monkeypatch):
    started, finish = threading.Event(), threading.Event()
    answer = advanced.choose

    def slow(*args):
        started.set()
        assert finish.wait(5)
        return answer(*args)
    monkeypatch.setattr(advanced, "choose", slow)

    async def scenario():
        game = _played()
        room, rnd = _room(game, tmp_path), game.round
        bot, seat, hand = room.bot, rnd.turn, list(rnd.hands[rnd.turn])
        stream = bot._rngs[seat].getstate()
        turn = asyncio.create_task(server._paced_bot_step(room, seat, minimum_turn_seconds=0))
        assert await asyncio.to_thread(started.wait, 5)
        turn.cancel()
        await asyncio.sleep(0)
        assert not turn.done()              # the worker drains first
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await turn
        assert room.bot is bot and bot._rngs[seat].getstate() == stream
        assert rnd.turn == seat and rnd.hands[seat] == hand and not rnd.trick.plays
        prepared = await asyncio.wait_for(server._paced_bot_step(room, seat, minimum_turn_seconds=0), 5)
        assert server._commit_bot_turn(room, prepared)
    asyncio.run(scenario())


def test_a_bury_searched_on_the_release_is_discarded_when_its_seat_turns_advanced(advanced, tmp_path):
    game = Game(random.Random(4))
    game.start_round()
    rnd = game.round
    while rnd.phase == "deal":
        rnd.deal_next()
    rnd.finalize_declare()
    seat, room = rnd.turn, _room(game, tmp_path)
    room.bot_levels = ranked_bots.SeatLevels(standard={seat})
    room.bot = ranked_bots.RankedBots(Relaxed(advanced_bot.release_bot(room.bot, 5)), room.bot_levels, served=room.bot)

    async def scenario():
        before = await server._paced_bot_step(room, seat, minimum_turn_seconds=0)
        assert not advanced.asked and not server._level_changed(room, before.decision)
        room.bot_levels.standard.clear()    # a person's partner now
        assert server._level_changed(room, before.decision)
        again = await server._paced_bot_step(room, seat, minimum_turn_seconds=0)
        assert len(advanced.asked) == 1 and server._commit_bot_turn(room, again)
    asyncio.run(scenario())


def test_a_changed_missing_or_refused_package_file_is_an_error(monkeypatch, tmp_path):
    def write(name, data):
        (folder / name).write_bytes(data)
        return hashlib.sha256(data).hexdigest()
    folder = tmp_path / "draft"
    folder.mkdir()
    body = json.dumps({"schema": advanced_bot.SCHEMA,
                       "library": {"file": "strategy.so", "sha256": write("strategy.so", b"library")},
                       "models": [{"file": "l.model", "sha256": write("l.model", b"net"), "load": "load_net",
                                   "slot": 3}]}).encode()
    sha = write("package.json", body)
    folder = folder.rename(tmp_path / f"native-{sha[:8]}")
    loaded = []

    def library(answer, *missing):
        def load_net(slot, data, size):
            loaded.append((slot.value, data.value, size.value))
            return answer
        entries = {name: SimpleNamespace() for name in ("choose", "auction4_decide") if name not in missing}
        return lambda path: SimpleNamespace(load_net=load_net, **entries)
    monkeypatch.setenv("SHENGJI_MODEL_DIR", str(tmp_path))
    monkeypatch.setenv(advanced_bot.SETTING, sha)
    monkeypatch.setattr(advanced_bot.ctypes, "CDLL", library(1))
    advanced_bot._search.cache_clear()
    try:
        assert advanced_bot.health() == f"native-{sha[:8]}" and loaded == [(3, b"net", 3)]
        advanced_bot._search.cache_clear()
        for entry in ("choose", "auction4_decide"):
            monkeypatch.setattr(advanced_bot.ctypes, "CDLL", library(1, entry))
            with pytest.raises(advanced_bot.PackageError, match=f"no {entry}"):
                advanced_bot.configured()
        monkeypatch.setattr(advanced_bot.ctypes, "CDLL", library(0))
        with pytest.raises(advanced_bot.PackageError, match="refused"):
            advanced_bot.configured()
        (folder / "l.model").write_bytes(b"other")
        with pytest.raises(advanced_bot.PackageError, match="sha256"):
            advanced_bot.configured()
        (folder / "l.model").unlink()
        with pytest.raises(advanced_bot.PackageError, match="FileNotFoundError"):
            advanced_bot.configured()
        monkeypatch.setenv(advanced_bot.SETTING, sha[:8])
        with pytest.raises(advanced_bot.PackageError, match="64"):
            advanced_bot.configured()
    finally:
        advanced_bot._search.cache_clear()


def _bare_search():
    search = object.__new__(advanced_bot.NativeSearch)
    search.name, search._one_search = "native-test", threading.Lock()
    return search


@pytest.mark.parametrize("count,code", [(-1, 0), (0, 0), (33, 0), (1, -1), (1, 54)])
def test_an_answer_outside_the_library_contract_is_refused(count, code):
    def choose(data, answer, seed, seconds, debug):
        answer[0] = code
        return count
    search = _bare_search()
    search._choose = choose
    with pytest.raises(RuntimeError, match="native-test answered"):
        search.choose([1], 1, 0.1)


def test_a_declaration_is_a_card_or_a_pass():
    search = _bare_search()
    for card in (-1, 0, 53):
        search._declare = lambda counts, *rest, card=card: card
        assert search.declare([0] * 54, 0) == card
    for card in (-2, 54):
        search._declare = lambda counts, *rest, card=card: card
        with pytest.raises(RuntimeError, match="does not exist"):
            search.declare([0] * 54, 0)


@pytest.mark.parametrize("setting,advanced_rating", [("", 1059.0), (SHA, 1100.0)])
def test_the_setting_moves_advanceds_rating_and_leaves_the_ladders_r56(setting, advanced_rating):
    code = "from shengji.ladder import ratings as r; from shengji.api.ratings import BOT_ANCHORS as b; print(b['advanced'], r.ANCHORS['h_r56'])"
    told = subprocess.check_output([sys.executable, "-c", code], env={**os.environ, advanced_bot.SETTING: setting})
    assert [float(x) for x in told.split()] == [advanced_rating, 1059.0]


def test_two_rooms_never_search_at_once():
    search, running, most = _bare_search(), [], []

    def choose(data, answer, seed, seconds, debug):
        running.append(1)
        most.append(len(running))
        time.sleep(0.01)
        running.pop()
        answer[0] = data[0]
        return 1
    search._choose = choose
    answers = {}
    threads = [threading.Thread(target=lambda n=n: answers.update({n: search.choose([n], 1, 0.1)})) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert max(most) == 1 and answers == {n: [n] for n in range(8)}
