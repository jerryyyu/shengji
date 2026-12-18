"""The OPTIONAL S17 belief proposal of the pv-search bot (``belief_worlds``,
`ai.belief_numpy.BeliefProposal` inside `ai.history_legality`).

Witnesses: off, the production and release-45 names and the history-legal
digest are unchanged; on, the name gains ``-bw`` after ``-whl`` and the digest
the package sha; the flag needs ``world_history_legal`` and the package pair;
the served draw returns W worlds that keep sizes, voids and pins and pass the
history test, records the rule's fields, and falls back to the history-legal
production draw on any error; the model is shared across a bot snapshot.
"""
import copy
import json
import time
from dataclasses import replace

import numpy as np
import pytest

from shengji.ai import belief_numpy as bn
from shengji.ai import history_legality as HL
from shengji.ai.memory import Memory
from shengji.train import pv_native, pv_search_policy as pv
from test_refusal_constraints import PRODUCTION_ENV, PRODUCTION_NAME, PRODUCTION_SHA
from test_world_history_legal import RELEASE45_ENV, RELEASE45_NAME, W, fixture, served
from test_encoder_round_compat import pinned_production_package  # noqa: F401

BELIEF_KEYS = {"belief_fallback", "belief_proposed", "belief_ms"}


@pytest.fixture(scope="module")
def package(tmp_path_factory):
    torch = pytest.importorskip("torch")
    from shengji.train import belief_seq as bs
    from shengji.train.belief_sampler import export
    torch.manual_seed(5)
    model = bs.build_model(d=16, heads=2, enc_layers=1, xattn_layers=1, x_hidden=16).eval()
    root = tmp_path_factory.mktemp("bw")
    torch.save({"model": model.state_dict(), "config": model.config,
                "args": {"no_history": False}, "epoch": 1, "calib_ll": 1.0}, root / "best.pt")
    info = export(str(root / "best.pt"), str(root / "s17.npz"), temperature=1.0)
    return {"path": str(root / "s17.npz"), "sha256": info["sha256"]}


@pytest.fixture
def production_package(monkeypatch):
    import shengji.ai.cwv_policy as cwv
    monkeypatch.setattr(cwv, "checkpoint_id", lambda path: PRODUCTION_SHA[:8])
    monkeypatch.setattr(pv, "file_sha256", lambda path: _SHAS.get(str(path), PRODUCTION_SHA))


_SHAS: dict = {}


def names(env):
    return list(pv.pv_registry_entries(**pv.pv_env_recipe(env)))


def test_names_unchanged_off_and_distinct_on(production_package, package):
    _SHAS[package["path"]] = package["sha256"]
    assert names(PRODUCTION_ENV) == [PRODUCTION_NAME]
    assert names(RELEASE45_ENV) == [RELEASE45_NAME]
    off = {**RELEASE45_ENV, "SHENGJI_PV_WORLD_HISTORY_LEGAL": "1",
           "SHENGJI_PV_WORLD_HISTORY_DRAW": "1"}
    whl, = names(off)
    assert names({**off, "SHENGJI_PV_BELIEF_WORLDS": "0"}) == [whl]
    on = {**off, "SHENGJI_PV_BELIEF_WORLDS": "1", "SHENGJI_PV_BELIEF_CKPT": package["path"],
          "SHENGJI_PV_BELIEF_SHA256": package["sha256"]}
    bw, = names(on)
    assert "-rc-whl-whd-bw-tb-" in bw and bw != whl
    base = pv.PVSearchConfig(checkpoint_sha256=PRODUCTION_SHA, serving_budget_seconds=3.0,
                             world_history_legal=True, world_history_draw=True)
    assert "belief_worlds" not in pv.recipe_payload(base)
    assert "belief_sha256" not in pv.recipe_payload(base)
    a = pv.PVSearchConfig(checkpoint_sha256=PRODUCTION_SHA, serving_budget_seconds=3.0,
                          world_history_legal=True, world_history_draw=True, belief_worlds=True,
                          belief_sha256="a" * 64)
    b = pv.PVSearchConfig(checkpoint_sha256=PRODUCTION_SHA, serving_budget_seconds=3.0,
                          world_history_legal=True, world_history_draw=True, belief_worlds=True,
                          belief_sha256="b" * 64)
    pa = pv.recipe_payload(a)
    assert pa["belief_worlds"] is True and pa["belief_worlds_package"]["sha256"] == "a" * 64
    assert len({pv.recipe_digest(base), pv.recipe_digest(a), pv.recipe_digest(b)}) == 3


def test_flag_contract(production_package, package):
    with pytest.raises(pv.PVSearchPolicyError, match="requires world_history_legal and"):
        pv.recipe_payload(pv.PVSearchConfig(checkpoint_sha256=PRODUCTION_SHA, belief_worlds=True,
                                            belief_sha256="a" * 64))
    with pytest.raises(pv.PVSearchPolicyError, match="requires world_history_legal and"):
        pv.recipe_payload(pv.PVSearchConfig(checkpoint_sha256=PRODUCTION_SHA, belief_worlds=True,
                                            world_history_legal=True, belief_sha256="a" * 64))
    with pytest.raises(pv.PVSearchPolicyError, match="full sha256"):
        pv.recipe_payload(pv.PVSearchConfig(checkpoint_sha256=PRODUCTION_SHA, belief_worlds=True,
                                            world_history_legal=True, world_history_draw=True))
    with pytest.raises(pv.PVSearchPolicyError, match="needs belief_worlds"):
        pv.recipe_payload(pv.PVSearchConfig(checkpoint_sha256=PRODUCTION_SHA,
                                            belief_sha256="a" * 64))
    with pytest.raises(pv.PVSearchPolicyError, match="go together"):
        pv.pv_env_recipe({**PRODUCTION_ENV, "SHENGJI_PV_BELIEF_CKPT": package["path"]})
    with pytest.raises(pv.PVSearchPolicyError, match="must be 0 or 1"):
        pv.pv_env_recipe({**PRODUCTION_ENV, "SHENGJI_PV_BELIEF_WORLDS": "yes"})
    with pytest.raises(pv.PVSearchPolicyError, match="BELIEF_(CKPT|SHA256)"):
        names({**PRODUCTION_ENV, "SHENGJI_PV_WORLD_HISTORY_LEGAL": "1",
               "SHENGJI_PV_WORLD_HISTORY_DRAW": "1", "SHENGJI_PV_BELIEF_WORLDS": "1"})
    _SHAS[package["path"]] = "c" * 64
    with pytest.raises(pv.PVSearchPolicyError, match="does not match"):
        names({**PRODUCTION_ENV, "SHENGJI_PV_WORLD_HISTORY_LEGAL": "1",
               "SHENGJI_PV_WORLD_HISTORY_DRAW": "1", "SHENGJI_PV_BELIEF_WORLDS": "1", "SHENGJI_PV_BELIEF_CKPT": package["path"],
               "SHENGJI_PV_BELIEF_SHA256": package["sha256"]})
    _SHAS.pop(package["path"])


def belief_bot(package, seed=7, **rules):
    bot = served(seed=seed, world_history_legal=True, world_history_draw=True, belief_worlds=True,
                 belief_sha256=package["sha256"], **rules)
    bot.belief_model = bn.load_belief_numpy(package["path"], package["sha256"])
    return bot


def test_served_draw_is_belief_proposed_and_history_legal(package):
    _, now, seat = fixture()
    bot = belief_bot(package)
    worlds, _ = bot._worlds(copy.deepcopy(now), seat)
    stats = bot._last_sampling
    assert len(worlds) == W
    assert stats["belief_fallback"] == 0 and stats["belief_proposed"] >= W
    constraints = HL.draw_constraints(now, seat)
    assert stats["history_draw_constraints"] == len(constraints) >= 1
    mem = Memory(now, seat, own_kitty=True)
    hidden = sum((__import__("collections").Counter(h) for s, h in enumerate(worlds[0][0])
                  if s != seat), __import__("collections").Counter())
    for hands, buried in worlds:
        assert hands[seat] == sorted(now.hands[seat])
        for s in range(4):
            assert len(hands[s]) == len(now.hands[s])
            if s != seat:
                assert not any(now.ordering.eff_suit(c) in mem.voids[s] for c in hands[s])
        assert HL.history_legal(now, seat, hands)
    assert sum(hidden.values()) == sum(len(now.hands[s]) for s in range(4) if s != seat)
    # the same seed draws the same worlds
    again, _ = belief_bot(package)._worlds(copy.deepcopy(now), seat)
    assert again == worlds


@pytest.mark.parametrize("telemetry", [False, True])
def test_any_error_falls_back_to_the_history_legal_draw(package, monkeypatch, telemetry):
    _, now, seat = fixture()
    bot = belief_bot(package, belief_prep_telemetry=telemetry)
    monkeypatch.setattr(bn.BeliefNumpy, "marginals",
                        lambda self, inp: (_ for _ in ()).throw(RuntimeError("boom")))
    worlds, _ = bot._worlds(copy.deepcopy(now), seat)
    assert len(worlds) == W
    assert bot._last_sampling["belief_fallback"] == 1
    assert bot._last_sampling["belief_error"] == "RuntimeError"
    if telemetry:
        assert bot._last_sampling["belief_error_stage"] == "preparation"
    assert all(HL.history_legal(now, seat, hands) for hands, _ in worlds)
    unbound = served(world_history_legal=True, world_history_draw=True, belief_worlds=True,
                     belief_sha256=package["sha256"])
    worlds, _ = unbound._worlds(copy.deepcopy(now), seat)
    assert len(worlds) == W and unbound._last_sampling["belief_fallback"] == 1


def test_draw_exception_is_still_a_belief_fallback_with_telemetry(package, monkeypatch):
    _, now, seat = fixture()
    sample = pv.sample_worlds_history_legal

    def fail_proposal(*args, **kwargs):
        if kwargs.get("propose") is not None:
            raise RuntimeError("draw failed")
        return sample(*args, **kwargs)

    monkeypatch.setattr(pv, "sample_worlds_history_legal", fail_proposal)
    bot = belief_bot(package, belief_prep_telemetry=True)
    worlds, _ = bot._worlds(now, seat)
    assert len(worlds) == W
    assert bot._last_sampling["belief_fallback"] == 1
    assert bot._last_sampling["belief_error"] == "RuntimeError"
    assert bot._last_sampling["belief_error_stage"] == "draw"
    assert all(HL.history_legal(now, seat, hands) for hands, _ in worlds)


@pytest.mark.parametrize("missing_model,expected_error", [
    (False, "BeliefPreparationTimeout"),
    (True, "BeliefNumpyError"),
])
def test_decision_record_distinguishes_slow_preparation_from_missing_model(
        package, monkeypatch, missing_model, expected_error):
    _, now, seat = fixture()
    bot = belief_bot(package)
    if missing_model:
        bot.belief_model = None
    monkeypatch.setattr(bn, "PREP_SECONDS", 0.)
    bot.decide_play(now, seat)
    record = bot.last_decision_record
    assert record["belief_fallback"] == 1
    assert record["belief_error"] == expected_error
    assert record["worlds"] == W


def test_slow_preparation_telemetry_keeps_the_same_worlds_and_move(package, monkeypatch):
    from scripts import belief_debug
    from shengji.harvest.trajectory import pv_fields_from_record
    from shengji.api.debug_play import play_analysis
    from shengji.harvest.room_log import _allocation_from_decision

    _, now, seat = fixture()
    clock = 100.0
    delay = 0.0
    original = bn.BeliefNumpy.marginals

    def delayed(self, inputs):
        nonlocal clock
        result = original(self, inputs)
        clock += delay
        return result

    monkeypatch.setattr(time, "perf_counter", lambda: clock)
    monkeypatch.setattr(bn.BeliefNumpy, "marginals", delayed)

    def play(enabled):
        bot = belief_bot(package, belief_prep_telemetry=enabled)
        draws = []
        original_worlds = bot._worlds

        def capture(*args, **kwargs):
            worlds, attempts = original_worlds(*args, **kwargs)
            draws.extend(worlds)
            return worlds, attempts

        monkeypatch.setattr(bot, "_worlds", capture)
        move = bot.decide_play(copy.deepcopy(now), seat)
        return bot, move, draws, bot.last_decision_record

    _, idle_move, idle_worlds, idle = play(True)
    assert idle["belief_prep_slow"] == 0 and idle["belief_prep_ms"] == 0
    delay = 0.26
    candidate, delayed_move, delayed_worlds, slow = play(True)
    assert len(delayed_worlds) == W
    assert delayed_worlds == idle_worlds and delayed_move == idle_move
    assert all(HL.history_legal(now, seat, hands) for hands, _ in delayed_worlds)
    assert slow["belief_prep_slow"] == 1 and slow["belief_prep_ms"] == pytest.approx(260)
    assert slow["belief_fallback_any"] == 0 and slow["belief_proposed"] >= W
    monkeypatch.setattr(candidate.evaluator, "identity", dict, raising=False)
    _, debug = play_analysis(candidate, delayed_move, is_attacker=True, elapsed=0.26)
    allocation = _allocation_from_decision(slow)
    for key in ("belief_prep_slow", "belief_prep_ms"):
        assert debug["stages"]["belief"][key] == allocation[key] == slow[key]

    for record in (idle, slow):
        allocation, _, values = pv_fields_from_record(record, record["admitted"])
        stored = belief_debug.shard_fields({"allocation": allocation, "action_values": values})
        replay = belief_debug.report(now, seat, stored, model=candidate.belief_model)
        assert replay["snapshot_diff"] == replay["fill"] == 0
        assert replay["worlds"] == idle_worlds

    _, _, legacy_worlds, legacy = play(False)
    assert len(legacy_worlds) == W
    assert legacy["belief_fallback_any"] == 1
    assert legacy["belief_error"] == "BeliefPreparationTimeout"
    assert {"belief_prep_slow", "belief_prep_ms"}.isdisjoint(legacy)
    assert {"belief_prep_slow", "belief_prep_ms"}.isdisjoint(_allocation_from_decision(legacy))


def test_prep_telemetry_is_an_opt_in_served_identity(monkeypatch):
    from shengji.ai import cwv_policy
    from shengji.eval import served_config
    from shengji.train import unified_serving
    from release_fixtures import (PRIOR_SHA, PRIOR_VOLUME_PATH, VALUE_SHA, VALUE_VOLUME_PATH, release_env, RELEASE55,
                                  RT4_BELIEF_SHA, RT4_BELIEF_VOLUME_PATH)

    by_path = {VALUE_VOLUME_PATH: VALUE_SHA, PRIOR_VOLUME_PATH: PRIOR_SHA,
               RT4_BELIEF_VOLUME_PATH: RT4_BELIEF_SHA}
    monkeypatch.setattr(cwv_policy, "checkpoint_id", lambda path: by_path[str(path)][:8])
    monkeypatch.setattr(pv, "file_sha256", lambda path: by_path[str(path)])
    flag = "SHENGJI_PV_BELIEF_PREP_TELEMETRY"
    env = release_env(55)

    def name(recipe_env):
        singleton, = pv.singleton_registry_entries(**pv.pv_env_recipe(recipe_env))
        _, sha = unified_serving.unified_env(recipe_env)
        return unified_serving.unified_name(singleton, sha, fast=unified_serving.unified_fast(recipe_env))

    assert name(env) == name({**env, flag: "0"}) == RELEASE55
    modified = served_config.apply_overrides(env, ["bwpt"])
    assert modified == {**env, flag: "1"}
    assert "-bw-bwpt-tb-" in name(modified)
    with pytest.raises(pv.PVSearchPolicyError, match="must be 0 or 1"):
        pv.pv_env_recipe({**env, flag: "true"})

    base = pv.PVSearchConfig(checkpoint_sha256=VALUE_SHA, world_history_legal=True,
                             world_history_draw=True, belief_worlds=True, belief_sha256=RT4_BELIEF_SHA)
    enabled = replace(base, belief_prep_telemetry=True)
    assert pv.recipe_digest(base) != pv.recipe_digest(enabled)
    assert "belief_prep_telemetry" not in pv.recipe_payload(base)
    enabled_payload = pv.recipe_payload(enabled)
    assert enabled_payload["belief_worlds_package"]["prep_slow_seconds"] == bn.PREP_SECONDS
    assert "prep_seconds" not in enabled_payload["belief_worlds_package"]


def test_budget_expiry_is_not_swallowed(package):
    _, now, seat = fixture()
    bot = belief_bot(package)

    def expired():
        raise pv.PVSearchBudgetExceeded("pv-search serving budget expired")
    with pytest.raises(pv.PVSearchBudgetExceeded):
        bot._worlds(copy.deepcopy(now), seat, check_budget=expired)


@pytest.mark.parametrize('stage', ['entry', 'features', 'model'])
@pytest.mark.parametrize('error', [pv.PVSearchBudgetExceeded, pv._AdaptiveWorldsExpired])
@pytest.mark.parametrize('telemetry', [False, True])
def test_expired_belief_preparation_stops_before_next_stage(package, monkeypatch, stage, error, telemetry):
    _, now, seat = fixture()
    bot = belief_bot(package, belief_prep_telemetry=telemetry)
    expired = stage == 'entry'
    calls = []
    rng_before = bot.sampler.rng.getstate()
    original_inputs, original_model = bn.decision_inputs, bn.BeliefNumpy.marginals

    def check():
        if expired:
            raise error('expired')

    def inputs(*args, **kwargs):
        nonlocal expired
        calls.append('features')
        result = original_inputs(*args, **kwargs)
        expired = stage == 'features'
        return result

    def model(self, inp):
        nonlocal expired
        calls.append('model')
        result = original_model(self, inp)
        expired = stage == 'model'
        return result

    def forbidden(*args, **kwargs):
        pytest.fail('expired preparation must not project or start either sampler')

    from shengji.train import belief_seq
    monkeypatch.setattr(bn, 'decision_inputs', inputs)
    monkeypatch.setattr(bn.BeliefNumpy, 'marginals', model)
    monkeypatch.setattr(belief_seq, 'project_sizes', forbidden)
    monkeypatch.setattr(pv, 'sample_worlds_history_legal', forbidden)
    with pytest.raises(error):
        bot._worlds(copy.deepcopy(now), seat, check_budget=check)
    assert calls == {'entry': [], 'features': ['features'], 'model': ['features', 'model']}[stage]
    if stage == 'entry':
        assert bot.sampler.rng.getstate() == rng_before


def test_record_and_snapshot(package):
    _, now, seat = fixture()
    bot = belief_bot(package)
    bot.decide_play(copy.deepcopy(now), seat)
    record = bot.last_decision_record
    assert BELIEF_KEYS <= set(record) and record["belief_fallback"] == 0
    json.dumps(record)
    snap = copy.deepcopy(bot)
    assert snap.belief_model is bot.belief_model
    off = served(world_history_legal=True, world_history_draw=True)
    off.decide_play(copy.deepcopy(now), seat)
    assert not BELIEF_KEYS & set(off.last_decision_record)


def test_pinned_serving_factory_snapshot_and_commit(pinned_production_package, package, tmp_path):
    """No stub model or sampler: the enabled env recipe reaches the live
    consumer through the server's snapshot and commit path."""
    import asyncio
    import random
    import tomllib
    from pathlib import Path
    from shengji.api import server as srv
    from shengji.engine.game import Game
    env = _r49_env()
    env.update(SHENGJI_PV_CKPT=str(pinned_production_package),
               SHENGJI_PV_WORLD_HISTORY_LEGAL="1", SHENGJI_PV_WORLD_HISTORY_DRAW="1",
               SHENGJI_PV_BELIEF_WORLDS="1",
               SHENGJI_PV_BELIEF_CKPT=package["path"], SHENGJI_PV_BELIEF_SHA256=package["sha256"])
    entries = pv.pv_registry_entries(**pv.pv_env_recipe(env))
    name, = entries
    bot = entries[name](seed=7)
    assert bot.belief_worlds and "-whl-whd-bw-" in name
    assert bot.belief_model.package_sha256 == package["sha256"]
    _, rnd, seat = fixture()

    async def scenario():
        game = Game(random.Random(0))
        game.round = rnd
        room = srv.Room(code="BW", game=game, bot=bot,
                        seats=[srv.Seat(str(s), is_bot=True) for s in range(4)], log_dir=tmp_path)
        room.ids = [dict(enumerate(hand)) for hand in rnd.hands]
        room._kitty_given = True
        room.log_event = lambda kind, **data: None
        before = list(rnd.hands[seat])
        prepared = await srv._paced_bot_step(room, seat, minimum_turn_seconds=0)
        assert prepared is not None
        record = prepared.decision.snapshot.bot_copy.last_decision_record
        assert record["schema"] == pv.RECORD_SCHEMA and record["work_complete"]
        assert record["worlds"] == 64 and BELIEF_KEYS <= record.keys()
        assert record["belief_fallback"] == 0 and record["belief_proposed"] >= 64
        assert srv._commit_bot_turn(room, prepared)
        assert len(rnd.hands[seat]) == len(before) - len(prepared.decision.cards)

    asyncio.run(scenario())


def test_the_proposal_never_deals_a_forbidden_twin(package, monkeypatch):
    """Every proposed hand (not only the accepted ones) honours the draw-time
    constraints, on states with follow history; the truth always does."""
    from test_world_history_draw import breaks_constraints, states
    model = bn.load_belief_numpy(package["path"], package["sha256"])
    monkeypatch.setattr(bn, "PREP_SECONDS", float("inf"))
    checked = constrained = 0
    for rnd, seat in states(n_games=4):
        constraints = HL.draw_constraints(rnd, seat)
        assert not breaks_constraints(constraints, rnd.hands, rnd.ordering)
        propose = bn.BeliefProposal(model, rnd, seat, (), seed=3, batch=16, forbidden=constraints)
        mem = Memory(rnd, seat, own_kitty=True)
        for _ in range(16):
            hands, _ = propose(rnd, seat, mem)
            full = [hands.get(s, rnd.hands[s]) for s in range(4)]
            assert not breaks_constraints(constraints, full, rnd.ordering)
            checked += 1
        constrained += bool(constraints)
    assert checked > 100 and constrained > 3


def _r49_env():
    """Release 49's ``fly.toml`` env: the repo's, with release 50 rolled back (the
    release-49 recipe the identities in this module are derived from)."""
    from release_fixtures import release_env
    return release_env(49)


@pytest.mark.skipif(not pv_native.HAVE_NATIVE, reason="requires the compiled projection")
def test_native_projection_preserves_proposal_and_draw_stream(monkeypatch):
    from shengji.ai.belief_numpy import BeliefProposal
    from shengji.train import _pv_fast
    from test_world_history_draw import states

    calls = []
    kernel = _pv_fast.project_receivers

    def counted(*args):
        calls.append(1)
        return kernel(*args)

    monkeypatch.setattr(_pv_fast, "project_receivers", counted)
    rng = np.random.default_rng(112)

    class Model:
        def marginals(self, inp):
            return table

    positions = states(n_games=1, every=1)
    for rnd, seat in positions:
        table = rng.random((54, 4)) ** 12
        table.flags.writeable = False
        ref, fast = (BeliefProposal(Model(), rnd, seat, seed=3, batch=7, native=flag,
                                    prep_telemetry=True) for flag in (False, True))
        assert ref.Q.tobytes() == fast.Q.tobytes()
        assert ref.P is fast.P is table
        ref._refill()
        fast._refill()
        assert ref.rng.bit_generator.state == fast.rng.bit_generator.state
        assert ref.queue == fast.queue
    assert len(calls) == len(positions) > 50


def test_projection_preserves_replaced_reference(monkeypatch):
    from shengji.train import belief_seq
    table = np.ones((54, 4))
    seen = []
    monkeypatch.setattr(belief_seq, "project_sizes", lambda *args: seen.append(True) or table)
    assert pv_native.belief_projection(table, np.ones(54, int), np.ones(4, int), table > 0) is table
    assert seen == [True]


@pytest.mark.skipif(not pv_native.HAVE_NATIVE, reason="requires compiled hand expansion")
@pytest.mark.parametrize("hidden", [True, False])
@pytest.mark.parametrize("dtype", [np.int16, np.int32])
def test_expand_hands_restores_pins_and_keeps_draw_order(monkeypatch, hidden, dtype):
    from types import SimpleNamespace

    cards = bn._codes()
    worlds = np.zeros((64, 54, 4), dtype)
    worlds[:, 1, 1] = 1
    worlds[:, 3, 2] = 2
    worlds[:, 5, 3] = 1
    worlds[np.arange(64), np.arange(64) % 32 + 6, 0] = 1
    pins = np.zeros((54, 4), np.int64)
    pins[1, 1] = 1
    pins[2, 0] = 2
    rnd = SimpleNamespace(buried=[cards[4], cards[0]])
    proposal = bn.BeliefProposal.__new__(bn.BeliefProposal)
    proposal.rnd, proposal.seat = rnd, 2
    proposal.inp, proposal.kitty_hidden = {"K": pins}, hidden
    proposal.native, proposal.queue, proposal.drawn = True, [], 0
    draws = iter([worlds])
    monkeypatch.setattr(proposal, "_draw_world_counts", lambda: next(draws))
    expand = pv_native.expand_belief_hands
    batches = []

    def counted(*args):
        batch = expand(*args)
        batches.append(None if batch is None else len(batch))
        return batch

    monkeypatch.setattr(pv_native, "expand_belief_hands", counted)
    for i in range(64):
        hands, buried = proposal(rnd, 2, None)
        assert list(hands) == [3, 0, 1]
        assert hands == {3: [cards[2], cards[2], cards[i % 32 + 6]], 0: [cards[1]] * 2, 1: [cards[3]] * 2}
        assert buried == ([cards[5]] if hidden else rnd.buried)
        hands[0].clear()
        buried.clear()
    assert rnd.buried == [cards[4], cards[0]]
    assert batches == [64 if dtype is np.int16 else None] and not proposal.queue


@pytest.mark.parametrize("size", [1, 8])
def test_first_lead_batch_matches_each_bankers_scalar_inputs(size):
    from shengji.ai.heuristic import HeuristicBot
    from shengji.ai.unified_numpy import first_lead_inputs
    from test_unified_serving import bury_round

    starts = [bury_round(seed) for seed in range(size)]
    for rnd in starts:
        rnd.bury(rnd.banker, HeuristicBot().decide_bury(rnd, rnd.banker))
    actual = first_lead_inputs(starts)
    expected = first_lead_inputs(starts, bn.decision_inputs)
    for got, want in zip(actual, expected, strict=True):
        assert got.keys() == want.keys()
        for key, value in want.items():
            if isinstance(value, np.ndarray):
                assert got[key].dtype == value.dtype
                assert got[key].shape == value.shape
                assert got[key].tobytes() == value.tobytes(), key
            else:
                assert got[key] == value
