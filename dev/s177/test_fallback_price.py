from collections import Counter
from copy import deepcopy
import json

import pytest

from dev.s171 import census
from dev.s177 import fallback_price, fallback_replay
from dev.s177.test_fallback_replay import _failed_throw, room
from dev.s178.test_reply_inventory import _r55_package_paths
from shengji.ai.heuristic import HeuristicBot
from shengji.ai.mcbot import MCBot
from shengji.ai.refusal import RefusalLedger
from shengji.eval.served_config import process_env
from shengji.train import pv_search_policy as pv


def test_price_refuses_missing_policy_before_using_draw(room):
    rnd = room.round
    anchor = tuple(HeuristicBot().decide_play(rnd, rnd.turn))
    position = fallback_replay.FallbackPosition(rnd, RefusalLedger(), anchor, None, anchor, "budget")
    with pytest.raises(ValueError, match="no completed policy move"):
        fallback_price.price_pair(None, position, [])


def test_supplied_world_validation_reuses_play_and_determinization_guards(room):
    rnd = room.round
    seat = rnd.turn
    worlds = [(rnd.hands, rnd.buried)]
    sampler = MCBot(seed=0)
    normal = fallback_price._checked_worlds(sampler, rnd, worlds, [])
    assert [Counter(h) for h in normal[0][0]] == [Counter(h) for h in rnd.hands]
    assert Counter(normal[0][1]) == Counter(rnd.buried)
    with pytest.raises(ValueError, match="nonempty common"):
        fallback_price._checked_worlds(sampler, rnd, [], [])

    actor, kitty = deepcopy(worlds[0])
    actor[seat][0] = next(card for card in rnd.deck if card not in actor[seat])
    with pytest.raises(ValueError, match="actor hand"):
        fallback_price._checked_worlds(sampler, rnd, [(actor, kitty)], [])

    opponent, kitty = deepcopy(worlds[0])
    opponent[(seat + 1) % 4].pop()
    with pytest.raises(ValueError, match="determinization contract"):
        fallback_price._checked_worlds(sampler, rnd, [(opponent, kitty)], [])

    opponent, kitty = deepcopy(worlds[0])
    assert seat == rnd.banker
    other = opponent[(seat + 1) % 4]
    index = next(i for i, card in enumerate(other) if card != kitty[0])
    other[index], kitty[0] = kitty[0], other[index]
    with pytest.raises(ValueError, match="known kitty"):
        fallback_price._checked_worlds(sampler, rnd, [(opponent, kitty)], [])

    opponent, kitty = deepcopy(worlds[0])
    other = opponent[(seat + 1) % 4]
    other[0] = next(card for card in rnd.deck if card != other[0])
    with pytest.raises(ValueError, match="determinization contract"):
        fallback_price._checked_worlds(sampler, rnd, [(opponent, kitty)], [])

    _advance(room)
    hands, kitty = deepcopy((rnd.hands, rnd.buried))
    assert rnd.turn == 0
    _swap(hands, (1, "SJ"), (2, "C6"))
    with pytest.raises(ValueError, match="committed play history"):
        fallback_price._checked_worlds(sampler, rnd, [(hands, kitty)], [])


def _swap(hands, first, second):
    seat1, card1 = first
    seat2, card2 = second
    hands[seat1][hands[seat1].index(card1)] = card2
    hands[seat2][hands[seat2].index(card2)] = card1


def _advance(room, lead=None):
    rnd = room.round
    room.commit(_failed_throw(rnd))
    heuristic = HeuristicBot()
    while len(rnd.history) < 13:
        room.commit(heuristic.decide_play(rnd, rnd.turn))
    if lead is not None:
        room.commit([lead])


@pytest.mark.parametrize(("lead", "same_move"), [(None, False), ("HJ", False), ("LJ", True)])
def test_prices_one_common_draw_for_an_actual_fallback(room, tmp_path, monkeypatch, capsys, lead, same_move):
    paths = _r55_package_paths()
    env = census.served_env(paths, overrides=("pfb",))
    side = census.Side(env)
    rnd = room.round
    _advance(room, lead)
    follow = lead is not None
    root = deepcopy(rnd)
    bot = side.make(0)
    clock = [0.0]

    def expire_at_admission(*args):
        clock[0] = 100.0
        args[-1]()

    with monkeypatch.context() as patch, process_env(env):
        patch.setattr(pv.time, "perf_counter", lambda: clock[0])
        patch.setattr(bot, "_admission", expire_at_admission)
        picked = bot.decide_play(deepcopy(rnd), rnd.turn)
    assert bot.last_decision_record["reason"] == "budget"
    assert bot.last_decision_record["fallback_source"] == "policy"
    room.commit(picked, bot=bot)
    log = tmp_path / "room.jsonl"
    room.write(log)
    ply = 52 + int(follow)
    position = fallback_replay.replay_fallback(log, 1, ply, expected_policy=side.name)
    assert (position.policy_top == position.heuristic_anchor) == same_move
    alternate = deepcopy(root.hands)
    if follow:
        _swap(alternate, (0, "HJ"), (2, "C6"))
    else:
        _swap(alternate, (1, "SJ"), (2, "C2"))
    worlds = [(root.hands, root.buried), (alternate, root.buried)]
    draw_path = tmp_path / "draw.json"
    draw_path.write_text(json.dumps(worlds))
    traces = []
    bot_type = type(bot)
    value_pass = bot_type._value_means

    def trace(self, rnd, seat, actions, draw, check_budget=None):
        assert self.unified_frame.rnd is rnd and self.unified_frame.seat == seat == root.turn
        assert rnd.history == root.history
        assert self._refusals.refusals == position.refusals.refusals
        assert draw == [(list(map(sorted, hands)), sorted(kitty)) for hands, kitty in worlds]
        assert list(map(tuple, actions)) == list(dict.fromkeys((position.heuristic_anchor, position.policy_top)))
        result = value_pass(self, rnd, seat, actions, draw, check_budget)
        traces.append(result[0].tolist())
        return result

    with monkeypatch.context() as patch:
        patch.setattr(bot_type, "_value_means", trace)
        argv = ["--log", str(log), "--round", "1", "--ply", str(ply),
                "--policy", side.name, "--worlds", str(draw_path)]
        for path in paths:
            argv.extend(["--inputs", path])
        assert fallback_price.main(argv) == 0
        result = json.loads(capsys.readouterr().out)
    assert len(traces) == 1
    h, p = traces[0] * 2 if same_move else traces[0]
    assert result["heuristic_value"] == h and result["policy_value"] == p
    assert result["policy_minus_heuristic"] == p - h
    rows = 2 if same_move else 4
    assert result["worlds"] == 2 and result["root_value_rows"] == rows
    assert result["reply_plays"] == rows * (3 - int(follow))
    assert result["value_package"] == "e2951d35"

    unbudgeted = census.Side(census.served_env(paths, overrides=("teacher-unbudgeted",)))
    singles = [fallback_price.price_pair(unbudgeted, position, [world]) for world in worlds]
    for key in ("heuristic_value", "policy_value", "policy_minus_heuristic"):
        assert result[key] == pytest.approx((singles[0][key] + singles[1][key]) / 2, abs=1e-6)
    assert (result["policy_minus_heuristic"] == 0) == same_move
    assert position.round.hands == root.hands
