import json
import random
from copy import deepcopy
from types import SimpleNamespace

import pytest

from dev.s171 import census
from dev.s177 import fallback_replay
from dev.s178.test_reply_inventory import _r55_package_paths
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.game import Game
from shengji.engine.round import actual_play_after
from shengji.eval.served_config import process_env
from shengji.harvest.legal import enumerate_legal, forced_lead
from shengji.train import pv_search_policy as pv


class FixtureRoom:
    def __init__(self, rnd):
        self.round = rnd
        self.events = []
        self.bot = None

    def log_event(self, kind, **fields):
        self.events.append(dict(e=kind, round=1, **fields))

    def commit(self, submitted, *, bot=None):
        from shengji.api.server import _log_play

        self.bot = bot
        rnd = self.round
        seat, previous = rnd.turn, rnd.last_trick
        rnd.play(seat, list(submitted))
        played = actual_play_after(rnd, seat, previous)
        _log_play(self, seat, played, bot is not None, previous, submitted=list(submitted))

    def write(self, path):
        path.write_text("".join(json.dumps(event) + "\n" for event in self.events))


@pytest.fixture
def room():
    rnd = Game(random.Random(2)).start_round()
    room = FixtureRoom(rnd)
    bot = HeuristicBot()
    room.log_event("round_start", deck=rnd.deck, banker=rnd.banker, trump_rank=rnd.trump_rank)
    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        if cards := bot.decide_declare(rnd, seat):
            rnd.declare(seat, cards)
            room.log_event("declare", seat=seat, cards=cards)
    for seat in range(4):
        if cards := bot.decide_declare(rnd, seat, final=True):
            rnd.declare(seat, cards)
            room.log_event("declare", seat=seat, cards=cards)
    rnd.finalize_declare()
    room.log_event("trump", banker=rnd.banker)
    cards = bot.decide_bury(rnd, rnd.banker)
    rnd.bury(rnd.banker, cards)
    room.log_event("bury", seat=rnd.banker, cards=cards)
    return room


def _failed_throw(rnd):
    for action in enumerate_legal(rnd, rnd.turn, cap=200).actions:
        if len(action) > 1 and forced_lead(rnd, rnd.turn, action):
            return list(action)
    pytest.fail("expected a refused throw in the deterministic fixture")


def _play_with_receipt(room, policy_top, anchor):
    action = anchor if policy_top is None else policy_top
    policy = "fixture-pfb"
    record = dict(schema=pv.FALLBACK_SCHEMA, policy=policy, work_complete=False,
                  reason="budget", played=action, action=action, heuristic_anchor=anchor,
                  policy_top=policy_top, fallback_source="heuristic" if policy_top is None else "policy")
    room.commit(action, bot=SimpleNamespace(last_decision_record=record))
    return room.events[-1]


def test_fallback_receipt_matches_request_even_when_engine_forces_a_component(room, tmp_path, capsys):
    log = tmp_path / "room.jsonl"
    rnd = room.round
    source = deepcopy(rnd)
    throw = _failed_throw(rnd)
    anchor = HeuristicBot().decide_play(rnd, rnd.turn)
    event = _play_with_receipt(room, throw, anchor)
    room.write(log)
    position = fallback_replay.replay_fallback(log, 1, 0, expected_policy="fixture-pfb")
    assert position.round.hands == source.hands
    assert position.heuristic_anchor == tuple(sorted(anchor))
    assert position.policy_top == tuple(sorted(throw))
    assert position.committed == tuple(sorted(event["cards"]))
    assert position.policy_top != position.committed
    assert fallback_replay.main(["--log", str(log), "--round", "1", "--ply", "0",
                                 "--policy", "fixture-pfb"]) == 0
    assert json.loads(capsys.readouterr().out)["committed"] == sorted(event["cards"])

    committed = event["cards"]
    event["cards"] = [next(card for card in throw if card not in committed)]
    room.write(log)
    with pytest.raises(ValueError, match="does not reproduce committed cards"):
        fallback_replay.replay_fallback(log, 1, 0, expected_policy="fixture-pfb")
    event["cards"] = committed

    event["decision"]["heuristic_anchor"] = [source.hands[source.turn][0]] * 3
    room.write(log)
    with pytest.raises(ValueError, match="illegal candidate"):
        fallback_replay.replay_fallback(log, 1, 0, expected_policy="fixture-pfb")


def test_pre_policy_fallback_preserves_unavailable_move(room, tmp_path):
    rnd = room.round
    log = tmp_path / "room.jsonl"
    anchor = HeuristicBot().decide_play(rnd, rnd.turn)
    event = _play_with_receipt(room, None, anchor)
    room.write(log)
    result = fallback_replay.replay_fallback(log, 1, 0, expected_policy="fixture-pfb")
    assert result.policy_top is None
    assert result.heuristic_anchor == tuple(sorted(anchor))

    event["decision"]["fallback_source"] = "policy"
    room.write(log)
    with pytest.raises(ValueError, match="witness disagrees"):
        fallback_replay.replay_fallback(log, 1, 0, expected_policy="fixture-pfb")


def test_r55_budget_failure_reaches_consumer_after_a_refused_throw(room, tmp_path, monkeypatch):
    env = census.served_env(_r55_package_paths(), overrides=("pfb",))
    side = census.Side(env)
    rnd = room.round
    attempt = _failed_throw(rnd)
    room.commit(attempt)
    heuristic = HeuristicBot()
    while len(rnd.history) < 13:
        room.commit(heuristic.decide_play(rnd, rnd.turn))
    root = deepcopy(rnd)
    bot = side.make(0)
    start = pv.time.perf_counter()

    def expire_at_admission(*args):
        monkeypatch.setattr(pv.time, "perf_counter", lambda: start + 100.0)
        args[-1]()

    monkeypatch.setattr(bot, "_admission", expire_at_admission)
    with process_env(env):
        selected = bot.decide_play(deepcopy(rnd), rnd.turn)
    assert bot.last_decision_record["reason"] == "budget"
    assert bot.last_decision_record["fallback_source"] == "policy"
    room.commit(selected, bot=bot)
    log = tmp_path / "room.jsonl"
    room.write(log)
    result = fallback_replay.replay_fallback(log, 1, 52, expected_policy=side.name)
    assert result.round.turn == root.turn
    assert result.round.hands == root.hands
    assert result.round.history == root.history
    assert result.round.declaration == root.declaration
    assert result.round.buried == root.buried
    assert result.policy_top == tuple(sorted(selected))
    assert result.heuristic_anchor == tuple(sorted(bot.last_decision_record["heuristic_anchor"]))
    assert len(result.refusals.refusals) == 1
    assert result.refusals.refusals[0].attempted == tuple(attempt)

    first_play = next(event for event in room.events if event["e"] == "play")
    first_play.pop("attempted_cards")
    room.write(log)
    with pytest.raises(ValueError, match="logged throw resolution differs"):
        fallback_replay.replay_fallback(log, 1, 52, expected_policy=side.name)
