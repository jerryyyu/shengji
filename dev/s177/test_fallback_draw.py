from copy import deepcopy
from dataclasses import replace
import json

import pytest

from dev.s171 import census
from dev.s177 import fallback_draw, fallback_price, fallback_replay
from dev.s177.test_fallback_price import _advance, _swap, room
from dev.s178.test_reply_inventory import _r55_package_paths
from shengji.ai.refusal import RefusalLedger
from shengji.eval.served_config import process_env
from shengji.train import pv_search_policy as pv


@pytest.mark.parametrize("seed", [-1, 2**63, True, 1.0])
def test_seed_requires_the_exact_proposal_domain(seed):
    with pytest.raises(ValueError, match="63-bit nonnegative integer"):
        fallback_draw.draw_r55(None, None, seed=seed)


def test_actor_view_keeps_the_bankers_known_burial(room):
    rnd = room.round
    assert rnd.turn == rnd.banker
    position = fallback_replay.FallbackPosition(rnd, RefusalLedger(), (), None, (), "budget")
    masked, _ = fallback_draw._actor_view(position)
    assert masked.hands[rnd.turn] == rnd.hands[rnd.turn]
    assert masked.buried == rnd.buried
    assert masked.kitty == [None] * len(rnd.kitty)
    assert masked.deck == sorted(rnd.deck)
    assert masked.deck != rnd.deck
    for other in range(4):
        if other != rnd.turn:
            assert masked.hands[other] == [None] * len(rnd.hands[other])


@pytest.fixture
def fallback(room, tmp_path, monkeypatch):
    paths = _r55_package_paths()
    env = census.served_env(paths, overrides=("pfb",))
    capture_side = census.Side(env)
    _advance(room)
    bot, rnd = capture_side.make(0), room.round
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
    position = fallback_replay.replay_fallback(log, 1, 52, expected_policy=capture_side.name)
    assert position.policy_top != position.heuristic_anchor
    return log, paths, capture_side.name, position


def test_public_draw_and_paired_price_are_invariant_to_the_private_world(fallback, monkeypatch, capsys):
    log, paths, capture_policy, position = fallback
    side = census.Side(census.served_env(paths, overrides=("teacher-unbudgeted",)))
    seed = 177
    original = position.round
    assert original.turn == 0 and original.banker == 3
    assert len(position.refusals.refusals) == 1
    private_twin = deepcopy(original)
    _swap(private_twin.hands, (1, "SJ"), (2, "C2"))
    private_twin.hands[1][private_twin.hands[1].index("D7")] = "D8"
    private_twin.buried[private_twin.buried.index("D8")] = "D7"
    assert private_twin.hands != original.hands and private_twin.buried != original.buried
    twins = replace(position, round=private_twin)
    bot = side.make(0)
    fallback_price._checked_worlds(bot.sampler, original, [(private_twin.hands, private_twin.buried)],
                                   position.refusals.refusals)
    bot_type = type(bot)
    draw_worlds = bot_type._worlds
    received = []

    def trace(bot, rnd, seat, check_budget=None):
        assert rnd.deck == sorted(original.deck)
        assert rnd.hands[seat] == original.hands[seat]
        assert all(rnd.hands[s] == [None] * len(original.hands[s]) for s in range(4) if s != seat)
        assert rnd.buried == rnd.kitty == [None] * 8
        assert bot._refusals.refusals == position.refusals.refusals
        result = draw_worlds(bot, rnd, seat, check_budget)
        received.append(result)
        return result

    monkeypatch.setattr(bot_type, "_worlds", trace)
    common = fallback_draw.draw_r55(side, position, seed=seed)
    changed = fallback_draw.draw_r55(side, twins, seed=seed)
    assert received[0] == received[1]
    assert common == changed
    assert len(common.worlds) == 64 and common.attempts >= 64
    assert common.belief_sha256.startswith("35e225cf")
    assert len({tuple(tuple(hand) for hand in hands) for hands, _ in common.worlds}) > 1

    prices = fallback_price.price_pair(side, position, common.worlds)
    assert prices == fallback_price.price_pair(side, twins, changed.worlds)
    assert prices["root_value_rows"] == 128
    assert prices["reply_plays"] == 384
    assert position.round is original and original.deck != sorted(original.deck)

    argv = ["--log", str(log), "--round", "1", "--ply", "52", "--policy",
            capture_policy, "--seed", str(seed)]
    for path in paths:
        argv.extend(["--inputs", path])
    assert fallback_draw.main(argv) == 0
    report = json.loads(capsys.readouterr().out)
    assert len(received) == 3 and received[2] == received[0]
    assert report["draw_seed"] == seed and report["draw_attempts"] == common.attempts
    assert report["policy_minus_heuristic"] == prices["policy_minus_heuristic"]


def test_draw_refuses_incomplete_unchecked_or_invalid_worlds_without_asking_again(
        fallback, monkeypatch):
    _log, paths, _capture_policy, position = fallback
    side = census.Side(census.served_env(paths, overrides=("teacher-unbudgeted",)))
    seed = 177
    accepted = fallback_draw.draw_r55(side, position, seed=seed)
    bot_type = type(side.make(0))

    for fault in ("short", "belief_fallback", "history_unchecked_worlds",
                  "history_fill_worlds", "history_resampled_worlds", "wrong_actor", "history"):
        calls = []

        def damaged(bot, rnd, seat):
            calls.append(bot.sampler.rng.getrandbits(63))
            bot._last_sampling = dict(belief_proposed=64, belief_fallback=0,
                                      history_unchecked_worlds=0, history_fill_worlds=0)
            worlds = deepcopy(accepted.worlds)
            if fault == "short":
                worlds.pop()
            elif fault == "wrong_actor":
                worlds[0][0][seat].pop()
            elif fault == "history":
                hands, buried = deepcopy((position.round.hands, position.round.buried))
                _swap(hands, (1, "SJ"), (2, "C6"))
                worlds[0] = hands, buried
            else:
                bot._last_sampling[fault] = 1
            return worlds, accepted.attempts

        with monkeypatch.context() as patch:
            patch.setattr(bot_type, "_worlds", damaged)
            reason = {"wrong_actor": "changes the actor hand", "history": "committed play history"}.get(
                fault, "draw was incomplete")
            with pytest.raises(ValueError, match=reason):
                fallback_draw.draw_r55(side, position, seed=seed)
        assert calls == [seed]


def test_draw_stops_before_the_plain_sampler_can_replace_a_failed_proposal(fallback, monkeypatch):
    _log, paths, _capture_policy, position = fallback
    side = census.Side(census.served_env(paths, overrides=("teacher-unbudgeted",)))
    bot_type = type(side.make(0))

    def fail_preparation(*args, **kwargs):
        raise RuntimeError("unavailable belief proposal")

    monkeypatch.setattr(bot_type, "_make_belief_proposal", fail_preparation)
    with pytest.raises(ValueError, match="requested a replacement world"):
        fallback_draw.draw_r55(side, position, seed=177)
