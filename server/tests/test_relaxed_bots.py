"""Bots: a casual room's level, Standard (``server.RELAXED_BOT``: the served bot's declare and bury,
card play by the S136 search-free scorer with near-best softmax noise) or Advanced (the served bot).

Witnesses: a Standard room wraps the served bot with its own seed and an Advanced room builds the
served bot alone; a missing scorer package plays the served bot and logs the room as Advanced; a
matched (ranked) room refuses Standard, in the room and at ``start_matched_room``; every
``round_start`` names the policy that plays the bot seats and its bot level; the relaxed bot plays through
the server's snapshot path (``_paced_bot_step`` / ``_commit_bot_turn``), a seeded relaxed bot repeats
its decisions, and every play is one of the scorer's proposals within ``CASUAL_DELTA`` logits of its
best; the production mistake dashboard leaves Standard rounds out of the bot-versus-human tallies;
both levels are open tables, by Allow joiners.
The pinned scorer package on the release-54 served bot: ``test_relaxed_serving.py``.
"""
import asyncio
import copy
import json
import random
import time

import numpy as np
import pytest

from shengji.ai import belief_numpy as bn
from shengji.ai import env as play_env
from shengji.ai import unified_numpy as un
from shengji.ai.heuristic import HeuristicBot
from shengji.ai.registry import REGISTRY, make_bot
from shengji.api import server
from shengji.engine.game import Game
from shengji.train import relaxed_play as rp
from shengji.train import search_free_play as sf

SMALL = {"d": 16, "heads": 4, "enc_layers": 1, "xattn_layers": 1, "x_hidden": 16, "card_self_attn": True}
CONFIG = {"trunk": SMALL, "heads": {"q_hidden": 8, "policy_hidden": 8}}


def synthetic_package(directory):
    """``(path, sha256)`` of a small random-weight scorer package in ``directory``."""
    rng = np.random.default_rng(7)

    def w(shapes):
        return {k: (0.3 * rng.standard_normal(v)).astype(np.float32) for k, v in shapes.items()}
    path = directory / "sf-test.npz"
    sha = sf.save_package(path, CONFIG, w(bn.expected_shapes(SMALL, **bn.DIMS)), w(un.head_shapes(CONFIG)),
                          w(sf.cand_shapes(CONFIG)), {"note": "test"})
    return str(path), sha


@pytest.fixture(scope="module")
def package(tmp_path_factory):
    return synthetic_package(tmp_path_factory.mktemp("sf"))


@pytest.fixture
def relaxed_env(package, monkeypatch):
    """The relaxed level on the small package, over the cheap ``smart`` bot as the served one."""
    monkeypatch.setattr(server, "RELAXED_SF_PACKAGE", package[0])
    monkeypatch.setattr(server, "RELAXED_SF_SHA256", package[1])
    monkeypatch.setenv("SHENGJI_BOT", "smart")
    return "smart-" + rp.casual_suffix(package[1])


def test_the_relaxed_level_is_pinned_and_its_name_differs_from_the_served_one():
    assert server.RELAXED_SF_SHA256 == rp.CASUAL_SHA256
    assert server.RELAXED_BOT == rp.casual_suffix() == "relax-sf516617b8-t1-d4"
    assert server.RELAXED_SF_PACKAGE.endswith(rp.CASUAL_PACKAGE) and rp.CASUAL_SHA256[:8] in rp.CASUAL_PACKAGE
    assert (rp.CASUAL_TAU, rp.CASUAL_DELTA) == (1.0, 4.0)
    assert server.RELAXED_BOT not in REGISTRY


def test_a_standard_room_wraps_the_served_bot_and_an_advanced_room_builds_it_alone(monkeypatch, tmp_path):
    calls = []

    def fake_make_bot(name, **kw):
        calls.append((name, kw))
        return HeuristicBot()

    def fake_relaxed(served, seed):
        calls.append(("relaxed", seed))
        return HeuristicBot()
    monkeypatch.setattr(server, "make_bot", fake_make_bot)
    monkeypatch.setattr(server, "make_relaxed_bot", fake_relaxed)
    monkeypatch.setenv("SHENGJI_BOT", "heuristic")
    advanced = server.Room(code="AAAA", log_dir=tmp_path, bot_seed=5)
    room = server.Room(code="BBBB", log_dir=tmp_path, bot_seed=6, bot_level="standard")
    server.Room(code="CCCC", log_dir=tmp_path, bot_seed=7, matched=True)
    assert calls == [("heuristic", {"seed": 5}), ("heuristic", {"seed": 6}), ("relaxed", 6),
                     ("heuristic", {"seed": 7})]
    assert room.bot_level == "standard" and advanced.bot_level == "advanced"


def test_a_missing_scorer_package_plays_the_served_bot_and_logs_the_room_advanced(monkeypatch, tmp_path, package):
    monkeypatch.setenv("SHENGJI_BOT", "smart")
    monkeypatch.setattr(server, "RELAXED_SF_PACKAGE", str(tmp_path / "absent.npz"))
    room = server.Room(code="MISS", log_dir=tmp_path, bot_seed=3, bot_level="standard")
    assert room.bot.policy_name == "smart" and room.bot_level == "advanced"
    monkeypatch.setattr(server, "RELAXED_SF_PACKAGE", package[0])
    monkeypatch.setattr(server, "RELAXED_SF_SHA256", "0" * 64)          # wrong hash: refused
    room = server.Room(code="BADH", log_dir=tmp_path, bot_seed=3, bot_level="standard")
    assert room.bot.policy_name == "smart" and room.bot_level == "advanced"


def test_a_ranked_room_refuses_standard_bots_and_a_room_refuses_an_unknown_level(tmp_path):
    with pytest.raises(ValueError):
        server.Room(code="DDDD", log_dir=tmp_path, matched=True, bot_level="standard")
    with pytest.raises(ValueError):
        asyncio.run(server.start_matched_room(None, [], {}, mode="ranked", bot_level="standard"))
    with pytest.raises(ValueError):
        server.Room(code="DDDE", log_dir=tmp_path, bot=server.HeuristicBot(), bot_level="relaxed")
    assert server.Room(code="DDDF", log_dir=tmp_path, matched=True,
                       bot=server.HeuristicBot()).bot_level == "advanced"


def _round_start(room, tmp_path):
    room.game = Game(random.Random(3))
    room.game.start_round()
    room.seats = [server.Seat(str(s), is_bot=True) for s in range(4)]
    server._log_round_start(room)
    records = [json.loads(line) for line in (tmp_path / f"{room.code}.jsonl").open()]
    start, = [r for r in records if r["e"] == "round_start"]
    return start


def test_round_start_names_the_bot_policy_and_the_bot_level(relaxed_env, tmp_path):
    served = _round_start(server.Room(code="EEEE", log_dir=tmp_path, bot_seed=1), tmp_path)
    relaxed = _round_start(server.Room(code="FFFF", log_dir=tmp_path, bot_seed=1,
                                       bot_level="standard"), tmp_path)
    assert served["bot_policy"] == "smart" and served["bot_level"] == "advanced"
    assert relaxed["bot_policy"] == relaxed_env != "smart" and relaxed["bot_level"] == "standard"
    assert "relaxed_bots" not in served and "relaxed_bots" not in relaxed
    assert relaxed["ranked"] is False


def test_the_room_table_frame_carries_the_setting(tmp_path):
    room = server.Room(code="GGGG", log_dir=tmp_path, bot=server.HeuristicBot(), bot_level="standard")
    room.seats = [server.Seat(str(s), is_bot=True) for s in range(4)]
    assert server.room_table_frame(room, 0)["settings"]["bot_level"] == "standard"
    assert server.room_json(room, 0)["bot_level"] == "standard"


def _play_state(seed):
    """A round in its play phase, dealt, declared and buried by the served (``smart``) bot."""
    game = Game(random.Random(seed))
    bot = make_bot("smart", seed=seed)
    play_env.prepare_round(game, [bot] * 4)
    return game


def test_the_relaxed_bot_plays_through_the_server_path_and_repeats_its_decisions(relaxed_env, tmp_path):
    async def scenario(code):
        game = _play_state(11)
        rnd = game.round
        room = server.Room(code=code, game=game, log_dir=tmp_path, bot_seed=21, bot_level="standard",
                           seats=[server.Seat(str(s), is_bot=True) for s in range(4)])
        assert room.bot_level == "standard" and room.bot.policy_name == relaxed_env
        room.ids = [dict(enumerate(hand)) for hand in rnd.hands]
        room._kitty_given = True
        played = []
        started = time.perf_counter()
        for _ in range(8):                  # two tricks: leads and follows
            seat = rnd.turn
            before = len(rnd.hands[seat])
            prepared = await server._paced_bot_step(room, seat, minimum_turn_seconds=0)
            assert prepared is not None
            assert prepared.decision.snapshot.bot_copy.policy_name == relaxed_env
            cards = list(prepared.decision.cards)
            assert server._commit_bot_turn(room, prepared)
            server._log_bot_timing(room, prepared, acted=True)
            assert len(rnd.hands[seat]) < before
            played.append((seat, sorted(cards)))
        return played, time.perf_counter() - started

    first, seconds = asyncio.run(scenario("HHHH"))
    second, _ = asyncio.run(scenario("HHHI"))
    assert first == second
    # latency smoke: a relaxed play is one small forward
    assert seconds / len(first) < 10.0
    records = [json.loads(line) for line in (tmp_path / "HHHH.jsonl").open()]
    timing = [r for r in records if r["e"] == "bot_timing"]
    assert timing and {r["policy"] for r in timing} == {relaxed_env}


def _decision_states(seed, every=3):
    """Play states of a heuristic round, each just before a decision."""
    bots = [HeuristicBot() for _ in range(4)]
    game = Game(random.Random(seed))
    rnd = play_env.prepare_round(game, bots)
    k = 0
    while rnd.phase == "play":
        seat = rnd.turn
        if k % every == 0:
            yield copy.deepcopy(rnd), seat
        k += 1
        rnd.play(seat, bots[seat].decide_play(rnd, seat))
        play_env.observe_committed_play(rnd, bots)


def test_every_relaxed_play_is_a_proposal_within_delta_of_the_scorers_best(package):
    from shengji.ai.belief_numpy import decision_inputs
    from shengji.ai.refusal import RefusalLedger
    model = rp.casual_model(package[0], package[1])
    redrawn = checked = 0
    for seed in (31, 32, 33):
        for rnd, seat in _decision_states(seed):
            bot = rp.build_casual(HeuristicBot(), package[0], seed=seed, sha256=package[1])
            played = sorted(bot.decide_play(copy.deepcopy(rnd), seat))
            anchor = list(HeuristicBot().decide_play(rnd, seat))
            inp = decision_inputs(rnd, seat, RefusalLedger().observe(rnd))
            states = model.trunk_states(inp)
            actions = sf.propose(rnd, seat, anchor, states["card_logits"], cap=sf.CAP)["actions"]
            assert played in [sorted(a) for a in actions]          # never a non-proposed play
            if len(actions) == 1:
                continue
            _, logits = model.score(inp, states, [sf.candidate_token(rnd, seat, a) for a in actions])
            v = logits[[sorted(a) for a in actions].index(played)]
            assert v >= logits.max() - rp.CASUAL_DELTA - 1e-5      # never outside the near-best set
            checked += 1
            redrawn += v < logits.max()
    assert checked >= 20 and redrawn >= 1                          # the noise is live


def test_the_mistake_dashboard_excludes_standard_rounds(tmp_path):
    from scripts import mistake_dashboard as md
    src = md.__file__.replace("scripts/mistake_dashboard.py", "tests/fixtures/mistake_dashboard/prod_rounds.jsonl")
    lines = [json.loads(line) for line in open(src)]
    base, _ = md.load_prod([src])
    assert base
    for value, kept in (("standard", False), ("advanced", True)):
        marked = [dict(rec, bot_level=value) if rec.get("e") == "round_start" else rec for rec in lines]
        path = tmp_path / f"{value}.jsonl"
        path.write_text("".join(json.dumps(r) + "\n" for r in marked))
        rounds, notes = md.load_prod([str(path)])
        if kept:
            assert len(rounds) == len(base) and notes["rounds excluded: standard bots"] == 0
        else:
            assert rounds == [] and notes["rounds excluded: standard bots"] >= len(base)


def test_both_bot_levels_are_open_tables_by_allow_joiners(tmp_path):
    def room(code, level, allow=True):
        game = Game(random.Random(5))
        game.start_round()
        r = server.Room(code=code, game=game, log_dir=tmp_path, bot=server.HeuristicBot(),
                        bot_level=level, allow_joiners=allow,
                        seats=[server.Seat("Ann")] + [server.Seat(f"Bot {i}", is_bot=True) for i in (1, 2, 3)])
        r.seats[0].connected = True
        server.rooms[code] = r
        return r
    codes = ("ADVA", "STDA", "STDC")
    try:
        advanced, standard, closed = room("ADVA", "advanced"), room("STDA", "standard"), room("STDC", "standard", False)
        assert server._open_seats(advanced) == server._open_seats(standard) == [1, 2, 3]
        assert server._open_seats(closed) == [] and server._open_seats(closed, invite=True) == [1, 2, 3]
        listed = {t["code"] for t in server.open_tables()}
        assert {"ADVA", "STDA"} <= listed and "STDC" not in listed
    finally:
        for code in codes:
            server.rooms.pop(code, None)


def test_a_beginner_room_wraps_the_served_bot_with_the_beginner_builder(monkeypatch, tmp_path):
    from shengji.api import matchmaking

    assert matchmaking.BOT_LEVELS == ("beginner", "standard", "advanced")
    assert matchmaking.CASUAL_BOT_LEVEL == "standard"
    calls = []
    monkeypatch.setattr(server, "make_bot", lambda name, **kw: HeuristicBot())
    monkeypatch.setattr(server, "make_relaxed_bot", lambda served, seed: calls.append(("standard", seed)) or object())
    monkeypatch.setattr(server, "make_beginner_bot", lambda served, seed: calls.append(("beginner", seed)) or object())
    monkeypatch.setenv("SHENGJI_BOT", "heuristic")
    room = server.Room(code="BEGN", log_dir=tmp_path, bot_seed=4, bot_level="beginner")
    assert calls == [("beginner", 4)] and room.bot_level == "beginner"
    with pytest.raises(ValueError):
        server.Room(code="BEGR", log_dir=tmp_path, matched=True, bot_level="beginner")


def test_a_beginner_room_on_the_scorer_logs_beginner_and_a_missing_package_logs_advanced(
        relaxed_env, package, monkeypatch, tmp_path):
    room = server.Room(code="BEGL", log_dir=tmp_path, bot_seed=1, bot_level="beginner")
    start = _round_start(room, tmp_path)
    assert start["bot_level"] == "beginner"
    assert start["bot_policy"] == "smart-" + rp.casual_suffix(package[1], rp.BEGINNER_TAU, rp.BEGINNER_DELTA)
    assert (room.bot.relaxed.tau, room.bot.relaxed.delta) == (rp.BEGINNER_TAU, rp.BEGINNER_DELTA)
    monkeypatch.setattr(server, "RELAXED_SF_PACKAGE", str(tmp_path / "absent.npz"))
    missing = server.Room(code="BEGM", log_dir=tmp_path, bot_seed=1, bot_level="beginner")
    assert missing.bot.policy_name == "smart" and missing.bot_level == "advanced"


def test_the_mistake_dashboard_excludes_beginner_rounds(tmp_path):
    from scripts import mistake_dashboard as md
    src = md.__file__.replace("scripts/mistake_dashboard.py", "tests/fixtures/mistake_dashboard/prod_rounds.jsonl")
    lines = [json.loads(line) for line in open(src)]
    marked = [dict(rec, bot_level="beginner") if rec.get("e") == "round_start" else rec for rec in lines]
    path = tmp_path / "beginner.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in marked))
    rounds, notes = md.load_prod([str(path)])
    assert rounds == [] and notes["rounds excluded: standard bots"] > 0


@pytest.mark.parametrize("level,ranked", [("standard", False), ("beginner", True)])
def test_search_free_play_can_commit_while_advanced_is_busy(relaxed_env, tmp_path, monkeypatch, level, ranked):
    from types import SimpleNamespace

    from shengji.api import model_serving, ranked_bots

    monkeypatch.setattr(model_serving, "_CONCURRENCY", 1)
    game = _play_state(11)
    rnd = game.round
    seat = rnd.turn
    room = server.Room(code="FAST", game=game, log_dir=tmp_path, bot_seed=21, bot_level=level,
                       seats=[server.Seat(str(s), is_bot=True) for s in range(4)])
    room.ids = [dict(enumerate(hand)) for hand in rnd.hands]
    room._kitty_given = True
    room.bot.served.evaluator = SimpleNamespace(backend="numpy")
    if ranked:
        room.bot_levels = ranked_bots.SeatLevels(standard={seat}, level=level)
        room.bot = ranked_bots.RankedBots(room.bot.relaxed, room.bot_levels, level)
    control = server._compute_bot_turn(server._snapshot_bot_turn(room, seat, "bot"))

    async def scenario():
        async with model_serving._semaphore():
            prepared = await asyncio.wait_for(server._paced_bot_step(room, seat, minimum_turn_seconds=0), 2)
            assert prepared.decision.cards == control.cards
            assert "candidates" in prepared.decision.snapshot.bot_copy.last_decision_record
            assert server._commit_bot_turn(room, prepared)
            assert rnd.turn != seat

    asyncio.run(scenario())


def test_only_pinned_search_free_card_plays_get_the_separate_slot(relaxed_env, tmp_path):
    from dataclasses import replace

    from shengji.api import ranked_bots

    game = _play_state(11)
    seat = game.round.turn
    room = server.Room(code="PINS", game=game, log_dir=tmp_path, bot_seed=21, bot_level="standard",
                       seats=[server.Seat(str(s), is_bot=True) for s in range(4)])
    room.bot_levels = ranked_bots.SeatLevels(standard={seat})
    room.bot = ranked_bots.RankedBots(room.bot.relaxed, room.bot_levels)
    standard = server._snapshot_bot_turn(room, seat, "bot")
    room.bot_levels.standard.clear()
    advanced = server._snapshot_bot_turn(room, seat, "bot")
    room.bot_levels.standard.add(seat)
    assert server._search_free_play(standard)
    assert not server._search_free_play(advanced)
    assert not server._search_free_play(replace(standard, phase="bury"))
    assert not server._search_free_play(replace(standard, bot_copy=room.bot.served))
    standard.bot_copy.relaxed.mode = "search"
    assert not server._search_free_play(standard)


def _levels(room):
    from shengji.api import ranked_bots
    return [ranked_bots.level_of(room, s) for s in range(4)]


def test_a_casual_persons_partner_plays_advanced_and_the_levels_follow_who_sits_down(relaxed_env, tmp_path):
    room = server.Room(code="PART", log_dir=tmp_path, bot_seed=1, bot_level="standard",
                       seats=[server.Seat(str(s), is_bot=s > 0) for s in range(4)])
    alone = ["advanced", "standard", "advanced", "standard"]
    assert _levels(room) == alone and room.bot_level == "standard"
    room.seats[2].is_bot = False                            # a friend takes the partner's seat
    assert _levels(room) == alone
    room.seats[1].is_bot = False                            # someone sits down opposite
    assert _levels(room) == ["advanced"] * 4
    room.seats[1].connected = False                         # their phone drops
    assert _levels(room) == ["advanced"] * 4
    room.seats[1].left_by_choice = True                     # they leave for good
    assert _levels(room) == alone


def test_a_casual_join_during_a_search_replays_the_turn_at_advanced(relaxed_env, tmp_path, monkeypatch):
    game = _play_state(11)
    rnd = game.round
    seat = rnd.turn
    room = server.Room(code="JOIN", game=game, log_dir=tmp_path, bot_seed=21, bot_level="standard",
                       seats=[server.Seat(str(s), is_bot=s != (seat + 1) % 4) for s in range(4)])
    room.ids = [dict(enumerate(hand)) for hand in rnd.hands]
    room._kitty_given = True

    async def scenario():
        before = await server._paced_bot_step(room, seat, minimum_turn_seconds=0)
        assert before.decision.level == "standard" and not server._level_changed(room, before.decision)
        room.seats[(seat + 2) % 4].is_bot = False           # a person is now this bot's partner
        assert server._level_changed(room, before.decision)
        again = await server._paced_bot_step(room, seat, minimum_turn_seconds=0)
        assert again.decision.level == "advanced" and server._commit_bot_turn(room, again)
    asyncio.run(scenario())


class _Declarer:
    """A policy whose search gate and declaring name themselves and the seat; it never declares."""
    value_declare = True
    policy_name = "probe"

    def __init__(self, name, calls):
        self.name, self.calls = name, calls

    def __deepcopy__(self, memo):
        return self

    def declare_gate(self, rnd, seat, final):
        self.calls.append(("gate", self.name, seat))
        return None, True

    def decide_declare(self, rnd, seat, final=False):
        self.calls.append(("declare", self.name, seat))


@pytest.mark.parametrize("person", [0, 1])
@pytest.mark.parametrize("mid_deal", [False, True])
def test_a_casual_opponent_declares_as_the_releases_bot_and_a_partner_as_advanced(tmp_path, person, mid_deal):
    """With Advanced a bot of its own, the team with no person keeps the release's gate and declaring;
    someone sitting down there moves that team to Advanced's."""
    from types import SimpleNamespace

    from shengji.api import ranked_bots

    calls = []
    room = server.Room(code="DECL", log_dir=tmp_path, bot_seed=1, bot_level="advanced",
                       seats=[server.Seat(str(s), is_bot=s != person) for s in range(4)])
    room.bot_level = "standard"
    room.bot = ranked_bots.casual(room, SimpleNamespace(served=_Declarer("release", calls)),
                                  _Declarer("own", calls))
    room.game = Game(random.Random(3))
    room.game.start_round()

    async def declare():
        calls.clear()
        if not mid_deal:
            await server._bot_declares(room, list(range(4)))
            return
        in_flight, cancelling = {}, [False]
        for s in range(4):
            await server._schedule_async_mid_deal_declare(room, room.round, s, in_flight, set(), cancelling)
        await asyncio.gather(*in_flight.values())

    def expected(release):
        return sorted((kind, "release" if s in release else "own", s)
                      for s in range(4) if room.seats[s].is_bot for kind in ("gate", "declare"))
    asyncio.run(declare())
    assert sorted(calls) == expected({1 - person, 3 - person})
    room.seats[1 - person].is_bot = False
    asyncio.run(declare())
    assert sorted(calls) == expected(set())


@pytest.mark.parametrize("back", [True, False])
@pytest.mark.parametrize("mid_deal", [False, True])
def test_a_queued_declaration_keeps_the_bot_its_gate_admitted(tmp_path, monkeypatch, mid_deal, back):
    """Someone takes the partner's seat of a declaring opponent while its search is queued. The admitted
    bot still decides; the answer stands only if they have left again by the commit. Mid-deal, a stale
    answer and the card dealt meanwhile are then the new bot's to judge."""
    from types import SimpleNamespace

    from shengji.api import ranked_bots

    calls, committed, searches, in_flight, dirty = [], [], [], {}, set()
    release, own = _Declarer("release", calls), _Declarer("own", calls)
    for probe in (release, own):
        probe.last_declare_record = probe.name
    room = server.Room(code="QDEC", log_dir=tmp_path, bot_seed=1, bot_level="advanced",
                       seats=[server.Seat(str(s), is_bot=s != 0) for s in range(4)])
    room.bot_level = "standard"
    room.bot = ranked_bots.casual(room, SimpleNamespace(served=release), own)
    room.game = Game(random.Random(3))
    room.game.start_round()
    monkeypatch.setattr(room, "log_event", lambda kind, **f: committed.append((kind, f.get("record"))))

    async def deal_a_card():
        await server._schedule_async_mid_deal_declare(room, room.round, 1, in_flight, dirty, [False])

    async def queued(work, emit):
        searches.append(work)
        if len(searches) > 1:
            return await work()
        room.seats[3].is_bot = False                        # a person sits down beside seat 1's bot
        if mid_deal and not back:
            await asyncio.wait_for(pending.wait(), 5)       # its next card is dealt during the search
        answer = await work()
        room.seats[3].is_bot = back                         # and has left again, or not
        return answer
    monkeypatch.setattr(server, "run_model_search", queued)

    async def declare():
        if not mid_deal:
            return await server._bot_declares(room, [1])
        await deal_a_card()
        if not back:
            await asyncio.sleep(0)
            await deal_a_card()
            assert dirty == {1}
            pending.set()
        await server._drain_async_declares(in_flight, dirty, [False], cancel=False)
        return back
    pending = asyncio.Event()
    assert asyncio.run(declare()) is back
    judged = ["release"] + (["own"] if mid_deal and not back else [])
    assert calls == [(kind, name, 1) for name in judged for kind in ("gate", "declare")]
    assert committed == ([("declare_decision", judged[-1])] if back or mid_deal else [])
    assert not dirty


def test_a_casual_round_with_people_on_both_teams_is_logged_advanced(relaxed_env, tmp_path):
    room = server.Room(code="BOTH", log_dir=tmp_path, bot_seed=1, bot_level="standard")
    room.game = Game(random.Random(3))
    room.game.start_round()
    room.seats = [server.Seat(str(s), is_bot=s > 1) for s in range(4)]
    server._log_round_start(room)
    record = json.loads((tmp_path / "BOTH.jsonl").read_text().splitlines()[-1])
    assert (record["bot_level"], record["bot_policy"]) == ("advanced", "smart") and "standard_seats" not in record
