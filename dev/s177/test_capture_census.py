import json
import random
from types import SimpleNamespace

import pytest

from dev.s177 import capture_census, fallback_draw
from dev.s177.test_fallback_draw import fallback, room
from dev.s177.test_fallback_replay import FixtureRoom, _failed_throw
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.game import Game
from shengji.train.data import deal_key
from shengji.train.pv_search_policy import FALLBACK_SCHEMA, RECORD_SCHEMA

BUDGET = 3.0
POLICY = "fixture-pfb"


def _setup(seed, policy):
    game, bot = Game(random.Random(seed)), HeuristicBot()
    rnd = game.start_round()
    room = FixtureRoom(rnd)
    room.log_event("round_start", deck=rnd.deck, banker=rnd.banker, trump_rank=rnd.trump_rank,
                   bot_policy=policy)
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


def _close(room):
    game = Game()
    game.round = room.round
    result = game.finish_round()
    room.log_event("round_end", attacker_points=result.attacker_points, kitty=result.kitty_cards,
                   kitty_points=result.kitty_points, winner_team=result.winner_team,
                   level_change=result.level_change)


def _complete_record(policy, played):
    return {"schema": RECORD_SCHEMA, "policy": policy, "played": played, "work_complete": True}


def _round_tape(room, policy, failures=()):
    rnd, bot = room.round, HeuristicBot()
    for ply in range(100):
        if rnd.phase == "round_end":
            break
        anchor = bot.decide_play(rnd, rnd.turn)
        played = anchor
        if ply < len(failures):
            reason, post_policy = failures[ply]
            if ply == 0:
                played = _failed_throw(rnd)
            record = {"schema": FALLBACK_SCHEMA, "policy": policy, "work_complete": False,
                      "played": played, "action": played, "reason": reason, "budget_seconds": BUDGET,
                      "heuristic_anchor": anchor, "policy_top": played if post_policy else None,
                      "fallback_source": "policy" if post_policy else "heuristic"}
        else:
            record = _complete_record(policy, played)
        room.commit(played, bot=SimpleNamespace(last_decision_record=record))
    _close(room)


def _spec(room, log):
    return {"deal_key": deal_key(room.round.deck), "log": log.name, "round": 1}


@pytest.fixture
def full_capture(tmp_path):
    first = _setup(2, POLICY)
    _round_tape(first, POLICY, [("budget", True), ("budget", False),
                               ("search-error", False), ("search-error", True)])
    zero = _setup(19, POLICY)
    _round_tape(zero, POLICY)
    logs = [tmp_path / name for name in ("first.jsonl", "zero.jsonl")]
    first.write(logs[0])
    zero.write(logs[1])
    key = deal_key(first.round.deck)
    roster = {"policy": POLICY, "budget_seconds": BUDGET,
              "deals": [_spec(first, logs[0]), _spec(zero, logs[1])]}
    actor = next(e["seat"] for e in first.events if e["e"] == "play")
    refusal = {"deal_key": key, "ply": 0, "seat": actor, "refusal": "incomplete history-valid draw"}
    return first, zero, logs, roster, refusal


def test_complete_call_census_reaches_withheld_analysis_on_a_saved_refusal(full_capture, tmp_path, capsys):
    first, zero, _logs, roster, refusal = full_capture
    roster_path, prices_path = (tmp_path / path for path in ("roster.json", "prices.jsonl"))
    roster_path.write_text(json.dumps(roster))
    prices_path.write_text(json.dumps(refusal) + "\n")
    assert capture_census.main(["--roster", str(roster_path), "--prices", str(prices_path)]) == 0
    result = json.loads(capsys.readouterr().out)
    counts = result["calls"]
    assert counts["lead"]["timeout_post_policy"] == 1
    for category in ("timeout_pre_policy", "fault_pre_policy", "fault_post_policy"):
        assert counts["follow"][category] == 1
    plays = sum(event["e"] == "play" for room in (first, zero) for event in room.events)
    assert sum(sum(row.values()) for row in counts.values()) == result["plays"] == plays
    assert (result["deals"], result["contributing_deals"], result["post_policy_timeouts"]) == (2, 1, 1)
    assert result["refusals"] == [refusal]
    assert (result["verdict"], result["withheld_reason"]) == ("WITHHELD", "unpriced_timeout")
    assert result["mean_delta"] is None


@pytest.mark.parametrize(("damage", "message"), [
    ("receipt", "missing play decision"),
    ("duplicate", "off turn"),
    ("missing_final_play", "terminal does not match"),
    ("terminal", "terminal event"),
    ("score", "terminal does not match"),
    ("budget", "fallback budget"),
    ("wrong_deal", "reserved roster"),
    ("missing_price", "missing its saved price"),
    ("duplicate_price", "duplicate saved price"),
    ("extra_price", "noneligible position"),
])
def test_capture_refuses_incomplete_or_mismatched_sources(full_capture, tmp_path, damage, message):
    first, _zero, logs, roster, refusal = full_capture
    terminal = first.events[-1]
    index = next(i for i, e in enumerate(first.events) if e["e"] == "play")
    play = first.events[index]
    prices = [refusal]
    if damage == "receipt":
        play.pop("decision")
    elif damage == "duplicate":
        first.events.insert(index, play)
    elif damage == "missing_final_play":
        last_play = max(i for i, e in enumerate(first.events) if e["e"] == "play")
        first.events.pop(last_play)
    elif damage == "terminal":
        first.events.pop()
    elif damage == "score":
        terminal["attacker_points"] += 5
    elif damage == "budget":
        play["decision"]["budget_seconds"] = 4.0
    elif damage == "wrong_deal":
        roster["deals"][0]["deal_key"] = f"deck:{0:064x}"
    elif damage == "missing_price":
        prices = []
    elif damage == "duplicate_price":
        prices.append(refusal)
    elif damage == "extra_price":
        prices.append({**refusal, "ply": 1})
    first.write(logs[0])
    with pytest.raises(ValueError, match=message):
        capture_census.read_census(roster, base_dir=tmp_path, prices=prices)


def test_actual_saved_price_from_the_fallback_cli_reaches_capture_analysis(fallback, room, tmp_path, capsys):
    log, paths, policy, position = fallback
    # The fallback uses the real policy and room logger. The fixture fills its
    # other calls with legal complete records to exercise the full-round census.
    room.events[0]["bot_policy"] = policy
    for event in room.events:
        if event["e"] == "play" and "decision" not in event:
            event.update(bot=True, decision=_complete_record(policy, event.get("attempted_cards", event["cards"])))
    _round_tape(room, policy)
    room.write(log)

    argv = ["--log", str(log), "--round", "1", "--ply", "52", "--policy", policy]
    for path in paths:
        argv.extend(["--inputs", path])
    assert fallback_draw.main(argv) == 0
    price = json.loads(capsys.readouterr().out)
    roster = {"policy": policy, "budget_seconds": BUDGET, "deals": [_spec(room, log)]}
    result = capture_census.read_census(roster, base_dir=tmp_path, prices=[price])
    assert result["calls"]["lead"]["timeout_post_policy"] == 1
    assert result["mean_delta"] == price["policy_minus_heuristic"]
    assert result["withheld_reason"] == "fewer_than_two_contributing_deals"
    tampered = {**price, "policy_top": price["heuristic_anchor"]}
    assert tuple(sorted(price["policy_top"])) == position.policy_top
    with pytest.raises(ValueError, match="saved price actions differ"):
        capture_census.read_census(roster, base_dir=tmp_path, prices=[tampered])
    with pytest.raises(ValueError, match="R55 reference packages"):
        capture_census.read_census(roster, base_dir=tmp_path,
                                   prices=[{**price, "belief_sha256": "0" * 64}])
