"""Release 48 as served, against its reference paths: the same decisions.

The served bot is built from ``fly.toml``'s [env] on the hash-pinned production
and release-48 belief packages, with every clock-dependent cut lifted (the
serving budget, the ``lgf`` deadline, the exact lead stage's seconds and the
belief preparation cap) so the host's speed cannot decide.  One seeded round is
played turn by turn through the server's own path: each bury and play turn is
snapshotted by `_snapshot_bot_turn` twice, searched by one bot copy with every
fast path declined (`reference_paths`) and by the other as served, and the
reference result is committed by `_commit_bot_turn`; halfway the committed bot
is replaced by a pickle round trip of itself.  Every turn the two copies play
the same cards and leave the same record (clock fields aside), sampler state
and evaluator counters, and neither carries a finished leaf into the next
turn's snapshot.  The pure engine plays both copies without the exact stages
(its solvers take minutes per endgame unbudgeted).
"""
import copy
import pickle
import random
from contextlib import nullcontext

import pytest

from shengji.ai.heuristic import HeuristicBot
from reference_paths import reference_paths
from test_encoder_round_compat import pinned_production_package  # noqa: F401
from release_fixtures import (release_env, RELEASE48, apply_to_process, r48_local_env as local_env,
                              r48_entries as served_entries)
from release_fixtures import pinned_release48_belief_package  # noqa: F401

CLOCK_SUFFIXES = ("seconds", "_ms")


def _comparable(record):
    if isinstance(record, dict):
        return {k: _comparable(v) for k, v in record.items()
                if not any(k.endswith(s) for s in CLOCK_SUFFIXES)}
    if isinstance(record, list):
        return [_comparable(v) for v in record]
    return record


def _counters(ev):
    return (ev.calls, ev.positions, ev.model_rows, ev.terminal_rows, ev.forward_calls)


def _lift(bot):
    bot.serving_budget_seconds = None
    bot.bury_serving_budget_seconds = None
    bot.leaf_greedy_deadline_ms = 0
    bot.exact_lead_max_seconds = 1e9
    return bot


def _room(bot, seed, log_dir):
    from shengji.api import server as srv
    from shengji.engine.game import Game
    room = srv.Room(code="NATIVE", bot=bot, log_dir=log_dir)
    room.game = Game(random.Random(seed))
    rnd = room.game.start_round()
    helper = HeuristicBot()
    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        card = helper.decide_declare(rnd, seat)
        if card:
            rnd.declare(seat, card)
    for seat in range(4):
        card = helper.decide_declare(rnd, seat, final=True)
        if card:
            rnd.declare(seat, card)
    rnd.finalize_declare()
    room.seats = [srv.Seat(name=f"Bot {seat}", is_bot=True) for seat in range(4)]
    room.ids = [dict(enumerate(hand)) for hand in rnd.hands]
    room._kitty_given = True
    room.log_event = lambda kind, **data: None
    return room


@pytest.mark.parametrize("seed", [1026_301])
def test_release48_decides_exactly_as_its_reference_paths_through_the_server(
        seed, pinned_production_package, pinned_release48_belief_package,  # noqa: F811
        monkeypatch, tmp_path):
    from shengji.ai import belief_numpy as bn
    from shengji.api import server as srv
    from shengji.engine import legal
    from shengji.train import pv_native

    if not pv_native.HAVE_NATIVE:
        pytest.skip("train/_pv_fast is not built")
    compiled = legal.validate_follow.__module__ == "shengji.engine._fast"
    monkeypatch.setattr(bn, "PREP_SECONDS", 1e9)
    apply_to_process(monkeypatch, local_env(pinned_production_package,
                                            pinned_release48_belief_package))
    _, name, factory = served_entries(pinned_production_package, pinned_release48_belief_package)
    assert name == RELEASE48 == release_env(48)["SHENGJI_BOT"]
    bot = _lift(factory(seed=seed))
    if not compiled:
        # the pure engine's exact solvers take minutes per endgame unbudgeted:
        # both copies play without the exact stages there
        bot.exact_lead_endgame = bot.exact_follow = False
    room = _room(bot, seed, tmp_path)
    turns = plays = applied = released = 0

    def take(paths):
        snapshot = srv._snapshot_bot_turn(room, seat, "bot")
        before = _counters(snapshot.bot_copy.evaluator)
        with paths:
            decision = srv._compute_bot_turn(snapshot)
        searched = snapshot.bot_copy
        record = searched.last_bury_record if phase == "bury" else searched.last_decision_record
        delta = [x - y for x, y in zip(_counters(searched.evaluator), before)]
        return decision, (list(decision.cards), _comparable(record),
                          searched.sampler.rng.getstate(), delta), searched

    rnd = room.round
    while rnd.phase in ("bury", "play"):
        phase = rnd.phase
        seat = rnd.banker if phase == "bury" else rnd.turn
        decision, plain, _ = take(reference_paths(monkeypatch))
        _, native, searched = take(nullcontext())
        assert native == plain, (phase, turns)
        if phase == "play":
            applied += bool(plain[1].get("leaf_greedy_finish_applied"))
            if searched._leaf_greedy is not None:
                assert searched._leaf_greedy["cache"] == {}
                released += 1
        prepared = srv._PreparedBotTurn(decision=decision, compute_seconds=0.0,
                                        pacing_seconds=0.0, turn_seconds=0.0)
        assert srv._commit_bot_turn(room, prepared)
        rnd = room.round
        turns += 1
        if phase == "play":
            plays += 1
            if plays == 40:
                room.bot = pickle.loads(pickle.dumps(room.bot))
    print(f"\nrelease 48 against its reference paths: turns={turns} lgf applied={applied}")
    assert turns >= 50 and applied >= 10 and released >= 10


def test_an_instance_completion_override_completes_the_served_bots_worlds(
        pinned_production_package, pinned_release48_belief_package,  # noqa: F811
        monkeypatch):
    """The served bot's world draw (``_belief_worlds`` -> `world_completion` ->
    `sample_worlds_history_legal`): an override set on the sampler instance (a
    bound method, a plain function) is the completion that runs, as on the
    reference paths, and the decision is the same."""
    from types import MethodType
    from shengji.ai import belief_numpy as bn
    from test_pv_search_serving import _play_state

    monkeypatch.setattr(bn, "PREP_SECONDS", 1e9)
    apply_to_process(monkeypatch, local_env(pinned_production_package,
                                            pinned_release48_belief_package))
    _, _, factory = served_entries(pinned_production_package, pinned_release48_belief_package)
    rnd = _play_state(1026_302)
    seat = rnd.turn
    outcomes = {}
    for fast in (False, True):
        for kind in ("bound", "function"):
            bot = _lift(factory(seed=11))
            calls = []
            reference = bot.sampler._complete_determinized_hands

            def counted(*args, **kwargs):
                calls.append(1)
                return reference(*args, **kwargs)
            if kind == "bound":
                bot.sampler._complete_determinized_hands = MethodType(
                    lambda self, *a, **k: counted(*a, **k), bot.sampler)
            else:
                bot.sampler._complete_determinized_hands = counted
            with nullcontext() if fast else reference_paths(monkeypatch):
                cards = bot.decide_play(copy.deepcopy(rnd), seat)
            record = bot.last_decision_record
            assert record["belief_fallback"] == 0 and len(calls) >= record["worlds"]
            outcomes[fast, kind] = (cards, _comparable(record), len(calls),
                                    bot.sampler.rng.getstate())
    for kind in ("bound", "function"):
        assert outcomes[True, kind] == outcomes[False, kind]
