"""DEV exact-follow reranking keeps the normal ballot atomic."""

import random
import copy
import time
import asyncio
import json
import os
import subprocess
import sys
import tomllib
from dataclasses import replace
from pathlib import Path
import numpy as np

import pytest

from shengji.ai.endgame import exhaustive_legal_actions
from shengji.engine.cards import Ordering
from shengji.engine.round import Round, Trick, TrickPlay
from shengji.train.pv_exact_follow import (ExactFollowRefusal, ExactFollowResult,
                                           PointsTieBreakResult,
                                           rerank_follow, rerank_follow_points)
from shengji.train import pv_search_policy as pv
from test_pv_admission_rules import predict, ZeroEvaluator
from test_endgame import _round
from test_encoder_round_compat import pinned_production_package  # noqa: F401
from test_pv_search_serving import _play_state
from test_release46_fly_config import without_combo
from shengji.ai.heuristic import HeuristicBot
from shengji.api import server as srv
from shengji.engine.game import Game


class FollowDevBot(pv.PVSearchBuryBot):
    """Keep the reference-solver diagnostic fixture's small node limit."""
    def __init__(self, *args, config, **kwargs):
        super().__init__(*args, config=replace(config, exact_follow=True,
                                               exact_follow_max_nodes=10000), **kwargs)


@pytest.mark.parametrize('hand_cap', [3, 4])
def test_pinned_model_follow_snapshot_and_commit(pinned_production_package, tmp_path, hand_cap):
    # the release-45 base (production's fly.toml without release 46's twelve combo lines):
    # the baseline bot runs no exact stage and the dev bot sets its own
    env = without_combo(tomllib.loads((Path(__file__).resolve().parents[2] / 'fly.toml')
                                      .read_text())['env'])
    env['SHENGJI_PV_CKPT'] = str(pinned_production_package)
    recipe = pv.pv_env_recipe(env)
    rnd = _play_state()
    heuristic = HeuristicBot()
    while rnd.phase == 'play':
        if rnd.trick.plays and max(map(len, rnd.hands)) <= hand_cap:
            break
        rnd.play(rnd.turn, heuristic.decide_play(rnd, rnd.turn))
    assert rnd.phase == 'play'
    baseline = pv.make_pv_search_bot(**recipe, seed=7)
    expected = baseline.decide_play(copy.deepcopy(rnd), rnd.turn)
    assert baseline.last_decision_record['work_complete']
    bot = pv.make_pv_search_bot(**recipe, seed=7, bot_factory=FollowDevBot)
    bot.policy_name = 'pv-search-exact-follow-dev'

    async def scenario():
        game = Game(random.Random(7))
        game.round = rnd
        room = srv.Room(code='EFDEV', game=game, bot=bot,
            seats=[srv.Seat(str(i), is_bot=True) for i in range(4)], log_dir=tmp_path)
        room.ids = [dict(enumerate(hand)) for hand in rnd.hands]
        room._kitty_given = True
        room.log_event = lambda *args, **kwargs: None
        seat = rnd.turn
        before = list(rnd.hands[seat])
        rng = bot.sampler.rng.getstate()
        prepared = await srv._paced_bot_step(room, seat, minimum_turn_seconds=0)
        assert prepared is not None
        assert rnd.hands[seat] == before and bot.sampler.rng.getstate() == rng
        record = prepared.decision.snapshot.bot_copy.last_decision_record
        assert record['work_complete'] and record['exact_follow_attempted']
        assert list(prepared.decision.cards) == expected
        if hand_cap == 3:
            assert record['exact_follow_worlds'] == 64
            assert len(set(record['exact_follow_scores'])) == 1
            assert not record['exact_follow_applied']
        else:
            assert record['exact_follow_abandoned'] is not None
        assert srv._commit_bot_turn(room, prepared)
        assert len(rnd.hands[seat]) == len(before) - len(expected)

    asyncio.run(scenario())


def follow_env(path, exact_cards=6):
    # the release-45 base with the exact stages set here, so the follow stage is the only
    # rule under test
    env = without_combo(tomllib.loads((Path(__file__).resolve().parents[2] / 'fly.toml')
                                      .read_text())['env'])
    env.update(SHENGJI_PV_CKPT=str(path), SHENGJI_PV_EXACT_LEAD_ENDGAME='1',
               SHENGJI_PV_EXACT_DEEP_CARDS=str(exact_cards), SHENGJI_PV_EXACT_FOLLOW='1',
               SHENGJI_PV_EXACT_FOLLOW_SOLVER='compact-level',
               SHENGJI_PV_EXACT_FOLLOW_MAX_CARDS=str(exact_cards),
               SHENGJI_PV_EXACT_FOLLOW_MAX_NODES='50000000')
    return env


@pytest.mark.parametrize('hand_cap,node_cap,cancel_partial,exact_cards', [
    (3, 50_000_000, False, 6), (6, 50_000_000, False, 6),
    (6, 1, False, 6), (3, 50_000_000, True, 6),
    (7, 50_000_000, False, 7),
])
def test_registry_follow_reaches_server_snapshot_and_commit(
        pinned_production_package, tmp_path, monkeypatch, hand_cap, node_cap,
        cancel_partial, exact_cards):
    sessions = []
    if cancel_partial:
        from shengji.train import pv_exact_follow
        from shengji.ai.endgame_compact import CompactWorldSession, default_backend
        clock = [0.0]
        monkeypatch.setattr(pv.time, 'perf_counter', lambda: clock[0])

        class ExpireAfterOneCandidate(CompactWorldSession):
            def __init__(self, *args, check_budget, **kwargs):
                self.completed = 0
                def guard():
                    if self.completed:
                        clock[0] = 4.0  # real 3-second serving deadline, not a solver refusal
                    check_budget()
                super().__init__(*args, check_budget=guard, **kwargs)
                sessions.append(self)

            def solve_level(self, *args, **kwargs):
                result = super().solve_level(*args, **kwargs)
                self.completed += 1
                return result

        monkeypatch.setattr(pv_exact_follow, 'CompactWorldSession', ExpireAfterOneCandidate)
    env = follow_env(pinned_production_package, exact_cards)
    env['SHENGJI_PV_EXACT_FOLLOW_MAX_NODES'] = str(node_cap)
    recipe = pv.pv_env_recipe(env)
    entries = pv.pv_registry_entries(**recipe)
    name, factory = next(iter(entries.items()))
    bot = factory(seed=7)
    assert bot.policy_name == name and bot.config.exact_follow
    assert bot.exact_follow_solver == 'compact-level'
    assert bot.exact_follow_max_cards == bot.exact_deep_cards == exact_cards
    assert f'-ed{exact_cards}' in name and f'-xf{exact_cards}' in name
    assert bot.exact_follow_max_nodes == node_cap
    assert bot.worlds == 64 and bot.candidates == 8 and bot.serving_budget_seconds == 3
    rnd, heuristic = _play_state(), HeuristicBot()
    while not (rnd.trick.plays and max(map(len, rnd.hands)) <= hand_cap):
        rnd.play(rnd.turn, heuristic.decide_play(rnd, rnd.turn))
    baseline_recipe = dict(recipe, exact_follow=False)
    baseline = pv.make_pv_search_bot(**baseline_recipe, seed=7)
    expected = baseline.decide_play(copy.deepcopy(rnd), rnd.turn)
    assert baseline.last_decision_record['work_complete']

    async def scenario():
        game = Game(random.Random(7))
        game.round = rnd
        room = srv.Room(code='EFFACTORY', game=game, bot=bot,
            seats=[srv.Seat(str(i), is_bot=True) for i in range(4)], log_dir=tmp_path)
        room.ids = [dict(enumerate(hand)) for hand in rnd.hands]
        room._kitty_given = True
        room.log_event = lambda *args, **kwargs: None
        seat, hands, rng = rnd.turn, copy.deepcopy(rnd.hands), bot.sampler.rng.getstate()
        prepared = await srv._paced_bot_step(room, seat, minimum_turn_seconds=0)
        assert prepared is not None
        assert rnd.hands == hands and bot.sampler.rng.getstate() == rng
        copied = prepared.decision.snapshot.bot_copy
        assert copied.policy_name == name and copied.exact_follow_solver == 'compact-level'
        record = copied.last_decision_record
        assert record['work_complete'] and record['exact_follow_attempted']
        if cancel_partial or node_cap == 1 or record['exact_follow_abandoned'] is not None:
            if node_cap == 1:
                assert record['exact_follow_abandoned'] == 'error'
                assert record['exact_follow_error'] == 'ExactFollowRefusal'
            elif cancel_partial:
                assert len(sessions) == 1 and sessions[0].completed == 1
                assert sessions[0].nodes > 0
                assert sessions[0].backend == default_backend()
                assert record['exact_follow_abandoned'] == 'hard_budget'
                assert record['exact_follow_error'] == 'PVSearchBudgetExceeded'
                assert 'exact_follow_worlds' not in record
            else:
                # Slower hosts may exhaust the real serving deadline.  That
                # must preserve the baseline, never publish partial means.
                assert hand_cap in (6, 7)
                assert record['exact_follow_abandoned'] in ('soft_budget', 'hard_budget')
            assert not record['exact_follow_applied']
            assert 'exact_follow_scores' not in record
            assert list(prepared.decision.cards) == expected
            for key in ('admitted', 'selected_index', 'value_means', 'played',
                        'value_evaluations', 'value_batches'):
                assert record[key] == baseline.last_decision_record[key]
        else:
            assert record['exact_follow_abandoned'] is None
            assert record['exact_follow_worlds'] == 64
        from shengji.train.search_screen import trace_fields, exact_follow_summary
        persisted = trace_fields(record)
        for key in ('exact_follow_attempted', 'exact_follow_abandoned',
                    'exact_follow_applied', 'exact_follow_worlds', 'exact_follow_scores',
                    'exact_follow_error'):
            if key in record:
                assert persisted[key] == record[key]
        summary = exact_follow_summary([{'decision_traces': [
            {'side': 'arm', 'decisions': [persisted]},
            {'side': 'baseline', 'decisions': [trace_fields(baseline.last_decision_record)]}]}])
        assert summary['valid']
        counts = summary['sides']['arm']
        assert counts['attempted'] == 1 and counts['missing'] == 0
        reason = record['exact_follow_abandoned']
        outcome = ('complete' if reason is None else
                   'refusal' if record.get('exact_follow_error') == 'ExactFollowRefusal'
                   else reason)
        assert counts[outcome] == 1
        assert counts['applied'] == int(record['exact_follow_applied'])
        assert summary['sides']['baseline']['missing'] == 1
        assert summary['sides']['baseline']['attempted'] == 0
        assert srv._commit_bot_turn(room, prepared)
        assert not srv._commit_bot_turn(room, prepared)
        assert len(rnd.hands[seat]) == len(hands[seat]) - len(prepared.decision.cards)

    asyncio.run(scenario())


@pytest.mark.parametrize('key,value', [('EXACT_FOLLOW', 'yes'),
    ('EXACT_FOLLOW_MAX_CARDS', '9'), ('EXACT_FOLLOW_MAX_CARDS', '2.5'),
    ('EXACT_FOLLOW_MAX_NODES', '0'), ('EXACT_FOLLOW_SOLVER', 'other')])
def test_follow_env_rejects_invalid_parameters(key, value):
    env = follow_env('/unused')
    env['SHENGJI_PV_' + key] = value
    with pytest.raises(pv.PVSearchPolicyError):
        recipe = pv.pv_env_recipe(env)
        pv.pv_registry_entries(**recipe)


@pytest.mark.parametrize('key,value', [('EXACT_FOLLOW_MAX_CARDS', '6'),
    ('EXACT_FOLLOW_MAX_NODES', '100'), ('EXACT_FOLLOW_SOLVER', 'compact-level')])
def test_follow_parameters_require_enabled_rule(key, value):
    env = follow_env('/unused')
    for name in list(env):
        if name.startswith('SHENGJI_PV_EXACT_FOLLOW'):
            del env[name]
    env['SHENGJI_PV_' + key] = value
    with pytest.raises(pv.PVSearchPolicyError):
        pv.pv_env_recipe(env)


def test_follow_solver_contract_matches_lazy_implementation():
    from shengji.train import pv_exact_follow

    assert pv._EXACT_FOLLOW_SOLVERS == pv_exact_follow.SOLVERS


def test_follow_off_recipe_does_not_import_optional_solver(pinned_production_package):
    # the release-45 base: production's fly.toml without release 46's twelve combo lines
    fly_env = without_combo(tomllib.loads(
        (Path(__file__).resolve().parents[2] / 'fly.toml').read_text())['env'])
    source = """
import json
import sys
from shengji.train import pv_search_policy as pv
env = json.loads(sys.argv[1])
env['SHENGJI_PV_CKPT'] = sys.argv[2]
env['SHENGJI_PV_SHA256'] = sys.argv[3]
recipe = pv.pv_env_recipe(env)
assert not recipe.get('exact_follow', False)
name, factory = next(iter(pv.pv_registry_entries(**recipe).items()))
bot = factory(seed=7)
assert bot.policy_name == name
assert 'shengji.train.pv_exact_follow' not in sys.modules
assert 'shengji.ai._endgame_fast' not in sys.modules
"""
    env = dict(os.environ)
    env['PYTHONPATH'] = str(Path(__file__).resolve().parents[1])
    result = subprocess.run(
        [sys.executable, '-P', '-B', '-c', source, json.dumps(fly_env),
         str(pinned_production_package),
         '491ee4bf81abe783d14f1e004d31ceda1ff2679bd2e14b60a5a9fa96b57c2670'],
        cwd=Path(__file__).resolve().parents[1], env=env,
        capture_output=True, text=True)
    assert result.returncode == 0, result.stderr[-2000:]


def test_follow_identity_off_preserved_and_parameters_distinct():
    config = pv.PVSearchConfig(checkpoint_sha256='f' * 64)
    base = pv.pv_policy_name('ffffffff', config)
    assert pv.pv_policy_name('ffffffff', replace(config, exact_follow=False)) == base
    on = replace(config, exact_follow=True)
    variants = [on, replace(on, exact_follow_max_cards=6),
                replace(on, exact_follow_solver='compact-level'),
                replace(on, exact_follow_max_nodes=50_000_000)]
    names = {pv.pv_policy_name('ffffffff', c) for c in variants}
    assert len(names) == len(variants) and base not in names


def test_pinned_model_singleton_follow_does_not_solve(pinned_production_package, monkeypatch):
    from shengji.train import pv_exact_follow
    env = follow_env(pinned_production_package)
    recipe = pv.pv_env_recipe(env)
    rnd, heuristic = _play_state(), HeuristicBot()
    while not (rnd.trick.plays and max(map(len, rnd.hands)) <= 3):
        rnd.play(rnd.turn, heuristic.decide_play(rnd, rnd.turn))
    rnd.play(rnd.turn, heuristic.decide_play(rnd, rnd.turn))
    def forbidden(*args, **kwargs):
        pytest.fail('a singleton ballot cannot benefit from exact reranking')
    monkeypatch.setattr(pv_exact_follow, 'rerank_follow', forbidden)
    bot = pv.make_pv_search_bot(**recipe, seed=7)
    assert bot.decide_play(copy.deepcopy(rnd), rnd.turn) == ['D5']
    assert bot.last_decision_record['work_complete']
    assert not bot.last_decision_record.get('exact_follow_attempted', False)
    assert bot.last_decision_record['admitted'] == [['D5']]


def test_registry_ineligible_follow_does_not_enter_exact_stage(
        pinned_production_package, monkeypatch):
    from shengji.train import pv_exact_follow
    recipe = pv.pv_env_recipe(follow_env(pinned_production_package))
    _, factory = next(iter(pv.pv_registry_entries(**recipe).items()))
    bot = factory(seed=7)
    rnd, heuristic = _play_state(), HeuristicBot()
    while not (rnd.trick.plays and max(map(len, rnd.hands)) <= 7):
        rnd.play(rnd.turn, heuristic.decide_play(rnd, rnd.turn))
    assert max(map(len, rnd.hands)) > bot.exact_follow_max_cards
    baseline = pv.make_pv_search_bot(**dict(recipe, exact_follow=False), seed=7)
    expected = baseline.decide_play(copy.deepcopy(rnd), rnd.turn)

    def forbidden(*args, **kwargs):
        pytest.fail('ineligible follow must not enter the exact solver')

    monkeypatch.setattr(pv_exact_follow, 'rerank_follow', forbidden)
    assert bot.decide_play(copy.deepcopy(rnd), rnd.turn) == expected
    record = bot.last_decision_record
    assert record['work_complete'] and len(record['admitted']) > 1
    assert not any(k.startswith('exact_follow_') for k in record)
    for key in ('admitted', 'selected_index', 'value_means', 'played',
                'value_evaluations', 'value_batches'):
        assert record[key] == baseline.last_decision_record[key]


def disagreement():
    return _round([["C5", "C10"], ["S8", "D3", "HJ"],
                   ["HA", "H4", "CK"], ["D2", "SJ", "SK"]],
                  plays=[(0, ["C5"])], attacker_points=35)


def search_case(deadline=None, on=True, max_nodes=10000, preferred='D3',
                exact_follow_points=False, attacker_points=35, solver="reference"):
    """Real enumeration/admission/search/engine, with a controlled value head.

    This isolates the mechanism; it is not a measured production-model mistake.
    """
    rnd = disagreement()
    rnd.attacker_points = attacker_points
    policy = pv.PVSearchBot(predict, evaluator=ZeroEvaluator(), version=2,
        config=pv.PVSearchConfig(checkpoint_sha256='f' * 64, worlds=2,
            candidates=8, cap=4000, exact_follow=on,
            exact_follow_max_nodes=max_nodes, exact_follow_points=exact_follow_points,
            exact_follow_solver=solver),
        checkpoint='/dev/null', seed=7)
    worlds = [(copy.deepcopy(rnd.hands), []) for _ in range(2)]
    policy._worlds = lambda *args: (worlds, 2)
    policy.scores = lambda r, s, actions, w: np.zeros((len(w), len(actions)))
    policy._value_means = lambda r, s, actions, w, check: (
        np.asarray([1.0 if a == [preferred] else 0.0 for a in actions]), 1)
    before = copy.deepcopy(rnd.__dict__, {id(rnd.ordering): rnd.ordering})
    played = policy._search(rnd, 1, ['D3'], time.perf_counter(), deadline)
    assert rnd.__dict__ == before
    record = policy.last_decision_record
    assert record['admitted'][record['admitted_indices'].index(record['selected_index'])] == played
    rnd.play(1, played)
    assert rnd.trick.plays[-1].cards == played
    comparable = {k: v for k, v in record.items()
                  if not k.startswith('exact_follow_') and k != 'seconds'}
    return policy, (played, comparable)


def test_real_search_changes_wrong_ranking_without_changing_ballot():
    off, (base, base_record) = search_case(on=False)
    on, (changed, changed_record) = search_case()
    assert base == ['D3'] and changed == ['HJ']
    assert base_record['admitted'] == changed_record['admitted']
    record = on.last_decision_record
    values = dict(zip(map(tuple, record['admitted']), record['exact_follow_scores']))
    assert values[('HJ',)] > values[('D3',)]
    assert record['exact_follow_worlds'] == 2
    assert record['exact_follow_applied']


def test_incomplete_exact_search_preserves_finalized_baseline():
    _, base = search_case(on=False)
    policy, failed = search_case(max_nodes=1)
    assert failed == base
    assert policy.last_decision_record['exact_follow_abandoned'] == 'error'


@pytest.mark.parametrize('preferred', ['D3', 'HJ'])
def test_exact_follow_publication_checks_deadline_even_if_action_unchanged(monkeypatch, preferred):
    from shengji.train import pv_exact_follow
    _, baseline = search_case(on=False, preferred=preferred)
    original = pv_exact_follow.rerank_follow
    expired = False
    results = []

    def finish_then_expire(*args, **kwargs):
        nonlocal expired
        result = original(*args, **kwargs)
        results.append((result.winner, kwargs['baseline_index']))
        expired = True
        return result

    def check():
        if expired:
            raise pv.PVSearchBudgetExceeded('expired before exact publication')

    monkeypatch.setattr(pv_exact_follow, 'rerank_follow', finish_then_expire)
    bot, actual = search_case(deadline=check, preferred=preferred)
    assert len(results) == 1
    assert (results[0][0] == results[0][1]) == (preferred == 'HJ')
    assert actual == baseline
    record = bot.last_decision_record
    assert record['exact_follow_abandoned'] == 'hard_budget'
    assert record['exact_follow_aborted_worlds_completed'] == record['exact_follow_aborted_worlds_requested'] == 2
    assert record['exact_follow_error'] == 'PVSearchBudgetExceeded'
    assert not record['exact_follow_applied']
    assert 'exact_follow_scores' not in record
    assert 'exact_follow_worlds' not in record


@pytest.mark.parametrize("completed", [0, 1])
def test_aborted_follow_counts_only_complete_worlds_through_consumers(monkeypatch, completed):
    from shengji.harvest.trajectory import pv_fields_from_record
    from shengji.train import pv_exact_follow
    from shengji.train.search_screen import exact_follow_summary, trace_fields

    _, baseline = search_case(on=False)
    solve = pv_exact_follow._world_scores
    calls = 0

    def interrupt(*args, **kwargs):
        nonlocal calls
        if calls == completed:
            raise pv.PVSearchBudgetExceeded('deadline during world solve')
        calls += 1
        return solve(*args, **kwargs)

    monkeypatch.setattr(pv_exact_follow, '_world_scores', interrupt)
    bot, actual = search_case()
    assert actual == baseline
    from types import SimpleNamespace
    from shengji.api.server import _log_play

    events = []
    room = SimpleNamespace(bot=bot, round=None, log_event=lambda kind, **event: events.append(event))
    _log_play(room, 1, actual[0], True, None)
    record = events[0]['decision']
    assert 'exact_follow_scores' not in record and 'exact_follow_worlds' not in record
    _, _, values = pv_fields_from_record(record, record['admitted'], capture_served_budget=True)
    assert values['exact_search']['exact_follow_aborted_worlds_completed'] == completed
    assert values['exact_search']['exact_follow_aborted_worlds_requested'] == 2
    summary = exact_follow_summary([{'decision_traces': [
        {'side': 'arm', 'decisions': [trace_fields(record)]}]}])
    assert summary['valid']
    arm = summary['sides']['arm']
    assert arm['abort_progress_known'] == 1
    assert (arm['aborted_worlds_completed'], arm['aborted_worlds_requested']) == (completed, 2)


@pytest.mark.parametrize("solver", ["reference", "compact-level"])
def test_points_stage_real_search_changes_tie_without_changing_levels(solver):
    off, (before, _) = search_case(attacker_points=5, solver=solver)
    on, (after, _) = search_case(attacker_points=5, exact_follow_points=True, solver=solver)
    assert before == ['D3'] and after == ['HJ']
    assert on.last_decision_record['exact_follow_points_applied']
    assert on.last_decision_record['exact_follow_scores'] == off.last_decision_record['exact_follow_scores']
    assert on.last_decision_record['admitted'] == off.last_decision_record['admitted']
    assert on.last_decision_record['worlds'] == off.last_decision_record['worlds']
    record = on.last_decision_record
    assert record['exact_follow_points_seconds'] >= 0
    from shengji.train.search_screen import exact_follow_points_summary, trace_fields
    summary = exact_follow_points_summary([{'decision_traces': [
        {'side': 'arm', 'decisions': [trace_fields(record)]},
        {'side': 'baseline', 'decisions': [trace_fields(off.last_decision_record)]},
    ]}])
    assert summary['valid'] and summary['cost_valid'] and summary['cost_complete']
    assert summary['sides']['arm']['complete'] == 1
    assert summary['sides']['arm']['changed'] == 1
    assert summary['sides']['baseline']['missing'] == 1


def test_points_stage_refusal_preserves_completed_primary_winner(monkeypatch):
    from shengji.train import pv_exact_follow
    original = pv_exact_follow.rerank_follow

    def force_level_tie(*args, **kwargs):
        result = original(*args, **kwargs)
        return replace(result, scores=(1.0,) * len(result.scores))

    def refuse_points(*args, **kwargs):
        raise ExactFollowRefusal('secondary point solve refused')

    monkeypatch.setattr(pv_exact_follow, 'rerank_follow', force_level_tie)
    monkeypatch.setattr(pv_exact_follow, 'rerank_follow_points', refuse_points)
    bot, result = search_case(preferred='D3', exact_follow_points=True)
    # The primary exact stage picked HJ; the secondary stage must not roll back
    # to the pre-exact D3 decision when its own solve refuses.
    assert result[0] == ['HJ']
    record = bot.last_decision_record
    assert record['exact_follow_applied']
    assert record['exact_follow_points_attempted']
    assert record['exact_follow_points_applied'] is False
    assert record['exact_follow_points_abandoned'] == 'error'
    assert record['exact_follow_points_error'] == 'ExactFollowRefusal'
    from shengji.train.search_screen import exact_follow_points_summary, trace_fields
    summary = exact_follow_points_summary([{'decision_traces': [
        {'side': 'arm', 'decisions': [trace_fields(record)]}]}])
    assert summary['valid'] and summary['cost_valid'] and summary['cost_complete']
    assert summary['sides']['arm']['refusal'] == 1
    assert summary['sides']['arm']['stage_cost']['abandoned']['count'] == 1


def test_recipe_identity_and_own_hand_multiset():
    config = pv.PVSearchConfig(checkpoint_sha256='f' * 64)
    assert 'exact_follow' not in pv.recipe_payload(config)
    config = pv.PVSearchConfig(checkpoint_sha256='f' * 64, exact_follow=True)
    assert pv.recipe_payload(config)['exact_follow'] is True
    rnd = disagreement()
    hands = copy.deepcopy(rnd.hands)
    hands[1].reverse()
    actions = [['D3'], ['HJ']]
    result = rerank_follow(rnd, 1, actions, [(hands, [])])
    assert result.winner == 1
    hands[1][0] = 'C2'
    with pytest.raises(ExactFollowRefusal, match='acting hand'):
        rerank_follow(rnd, 1, actions, [(hands, [])])


def test_points_tiebreak_is_opt_in_and_keeps_default_identity():
    off = pv.PVSearchConfig(checkpoint_sha256='f' * 64, exact_follow=True)
    on = replace(off, exact_follow_points=True)
    assert pv.recipe_payload(off) == pv.recipe_payload(replace(off, exact_follow_points=False))
    assert 'xfpt' not in pv.pv_policy_name('ffffffff', off)
    assert pv.pv_policy_name('ffffffff', on).split('-').count('xfpt') == 1
    with pytest.raises(pv.PVSearchPolicyError, match='needs exact_follow'):
        pv.recipe_payload(replace(off, exact_follow=False, exact_follow_points=True))


def test_points_tiebreak_uses_real_engine_and_retains_primary_levels():
    rnd = _follow_round()
    # Duplicate admitted actions are a small synthetic tie fixture: the real
    # engine still validates and solves each candidate independently.
    actions = [['C4'], ['C4']]
    worlds = [([list(hand) for hand in rnd.hands], [])]
    primary = rerank_follow(rnd, 1, actions, worlds, max_nodes=10_000,
                            solver='compact-level', retain_world_scores=True)
    assert primary.scores[0] == primary.scores[1]
    points = rerank_follow_points(primary, rnd, 1, actions, worlds,
                                  max_nodes=10_000, solver='compact-level')
    assert isinstance(points, PointsTieBreakResult)
    assert points.winner == primary.winner == 0
    assert points.point_scores[0] == points.point_scores[1]


def test_points_tiebreak_rejects_primary_without_world_witness():
    rnd = _follow_round()
    actions = [['C4'], ['C4']]
    worlds = [([list(hand) for hand in rnd.hands], [])]
    primary = rerank_follow(rnd, 1, actions, worlds, max_nodes=10_000,
                            solver='compact-level')
    with pytest.raises(ExactFollowRefusal, match='per-world'):
        rerank_follow_points(primary, rnd, 1, actions, worlds,
                             max_nodes=10_000, solver='compact-level')


def test_env_registry_wires_points_flag_into_bot(pinned_production_package):
    env = follow_env(pinned_production_package, exact_cards=6)
    env['SHENGJI_PV_EXACT_FOLLOW_POINTS'] = '1'
    recipe = pv.pv_env_recipe(env)
    assert recipe['exact_follow_points'] is True
    name, factory = next(iter(pv.pv_registry_entries(**recipe).items()))
    bot = factory(seed=7)
    assert bot.exact_follow_points is True
    assert '-xfpt' in name


@pytest.mark.parametrize('seat, expected, winner', [(1, -2.5, 1), (2, 2.5, 0)])
def test_points_tiebreak_sign_prefers_attacker_max_or_defender_min(monkeypatch,
                                                                    seat, expected, winner):
    """The secondary objective is side-signed while level remains unchanged."""
    from shengji.train import pv_exact_follow

    rnd = _follow_round()
    rnd.hands[seat] = ['C4', 'C5']
    rnd.turn = seat
    rnd.deck = sum(rnd.hands, [])
    actions = [['C4'], ['C5']]
    worlds = [([list(hand) for hand in rnd.hands], [])]
    primary = ExactFollowResult(winner=0, scores=(expected, expected), worlds=1,
                                nodes=0, world_scores=((expected, expected),))

    class PointSession:
        def __init__(self, *args, **kwargs):
            self.nodes = 0

        def solve_points(self, child):
            self.nodes += 1
            return 5 if child.trick.plays[-1].cards == ['C4'] else 10

    monkeypatch.setattr(pv_exact_follow, 'CompactWorldSession', PointSession)
    result = rerank_follow_points(primary, rnd, seat, actions, worlds,
                                  max_nodes=10_000, solver='compact-level')
    assert result.winner == winner
    assert result.point_scores == (5.0, 10.0)


def test_points_tiebreak_checks_each_world_level_witness():
    from shengji.train import pv_exact_follow

    rnd = _follow_round()
    actions = [['C4'], ['C4']]
    worlds = [([list(hand) for hand in rnd.hands], [])]
    primary = ExactFollowResult(winner=0, scores=(-3.5, -3.5), worlds=1,
                                nodes=0, world_scores=((-3.5, -2.5),))
    with pytest.raises(ExactFollowRefusal, match='disagrees'):
        rerank_follow_points(primary, rnd, 1, actions, worlds,
                             max_nodes=10_000, solver='compact-level')


def _follow_round():
    rnd = Round("7", banker=0, rng=random.Random(0))
    rnd.phase = "play"
    rnd.ordering = Ordering("H", "7")
    rnd.trump_suit = "H"
    rnd.hands = [["C3"], ["C4", "C5"], ["C6", "C7"], ["C8", "C9"]]
    rnd.buried = []
    rnd.trick = Trick(leader=0, plays=[TrickPlay(0, ["C3"])])
    rnd.turn = 1
    rnd.deck = [c for hand in rnd.hands for c in hand]
    return rnd


def test_actual_follow_rerank_is_complete_and_legal():
    rnd = _follow_round()
    legal = exhaustive_legal_actions(rnd, 1)
    result = rerank_follow(rnd, 1, legal, [( [list(h) for h in rnd.hands], [])],
                           max_nodes=10_000)
    assert 0 <= result.winner < len(legal)
    assert tuple(legal[result.winner]) in {tuple(action) for action in legal}
    assert result.worlds == 1 and result.nodes > 0
    assert rnd.hands[1] == ["C4", "C5"]


def test_compact_follow_grouping_preserves_candidate_scores(monkeypatch):
    from shengji.ai.endgame_compact import HAVE_FAST, CompactWorldSession
    from shengji.train import pv_exact_follow
    if not HAVE_FAST:
        pytest.skip("compiled exact backend is not built")
    rnd = _follow_round()
    rnd.hands[1] = ["C8", "C9"]
    rnd.hands[2] = ["C6", "C7"]
    rnd.hands[3] = ["D8", "D9"]
    rnd.deck = [c for hand in rnd.hands for c in hand]
    legal = exhaustive_legal_actions(rnd, 1)
    worlds = [([list(hand) for hand in rnd.hands], [])]
    real = CompactWorldSession
    probe = real(rnd, backend="compiled", level=True, max_nodes=10_000)
    assert len({probe.play_key(rnd, action) for action in legal}) < len(legal)
    clones = []
    real_root_clone = pv_exact_follow.root_clone
    grouped_solves = []

    def tracked_root_clone(*args, **kwargs):
        clones.append(True)
        return real_root_clone(*args, **kwargs)

    class GroupedSession(real):
        def solve_level(self, *args, **kwargs):
            grouped_solves.append(True)
            return super().solve_level(*args, **kwargs)

    monkeypatch.setattr(pv_exact_follow, "root_clone", tracked_root_clone)
    monkeypatch.setattr(
        pv_exact_follow, "CompactWorldSession",
        lambda *args, **kwargs: GroupedSession(*args, backend="compiled", **kwargs))
    grouped = rerank_follow(rnd, 1, legal, worlds, max_nodes=10_000,
                            solver="compact-level")
    assert len(clones) == len(legal) + 1
    assert len(grouped_solves) == 1

    ungrouped_solves = []

    class UngroupedSession(real):
        def play_key(self, rnd, cards):
            return None

        def solve_level(self, *args, **kwargs):
            ungrouped_solves.append(True)
            return super().solve_level(*args, **kwargs)

    monkeypatch.setattr(
        pv_exact_follow, "CompactWorldSession",
        lambda *args, **kwargs: UngroupedSession(*args, backend="compiled", **kwargs))
    ungrouped = rerank_follow(rnd, 1, legal, worlds, max_nodes=10_000,
                              solver="compact-level")
    assert grouped.winner == ungrouped.winner
    assert grouped.scores == ungrouped.scores
    assert len(ungrouped_solves) == 2


def test_group_reuse_does_not_bypass_engine_validation(monkeypatch):
    from shengji.ai.endgame_compact import CompactWorldSession
    from shengji.engine.legal import IllegalPlay
    from shengji.train import pv_exact_follow

    class SameKeySession(CompactWorldSession):
        def play_key(self, rnd, cards):
            return 1

    monkeypatch.setattr(pv_exact_follow, 'CompactWorldSession', SameKeySession)
    rnd = _follow_round()
    hands = copy.deepcopy(rnd.hands)
    with pytest.raises(IllegalPlay):
        rerank_follow(rnd, 1, [['C4'], ['SA']], [(hands, [])],
                      max_nodes=10_000, solver='compact-level')
    assert rnd.hands == hands


def test_follow_refuses_leads_and_node_caps_without_partial_result():
    rnd = _follow_round()
    with pytest.raises(ExactFollowRefusal, match="follow root"):
        lead = Round("7", banker=0, rng=random.Random(0))
        lead.phase, lead.ordering = "play", rnd.ordering
        rerank_follow(lead, 0, [["C3"]], [([ ["C3"]] * 4, [])])
    with pytest.raises(ExactFollowRefusal):
        rerank_follow(rnd, 1, exhaustive_legal_actions(rnd, 1),
                      [([list(h) for h in rnd.hands], [])], max_nodes=1)


def test_budget_callback_cancels_before_exact_result():
    rnd = _follow_round()
    def cancel():
        raise RuntimeError("cancel")
    with pytest.raises(RuntimeError, match="cancel"):
        rerank_follow(rnd, 1, exhaustive_legal_actions(rnd, 1),
                      [([list(h) for h in rnd.hands], [])], check_budget=cancel)


def eight_card_last_seat():
    return _round([["CA"], ["DA"], ["HA"], ["S" + rank for rank in "2345689"] + ["S10"]],
                  plays=[(0, ["C" + rank for rank in "2345689"]),
                         (1, ["D" + rank for rank in "2345689"]),
                         (2, ["H" + rank for rank in "2345689"])])


def test_anytime_eight_search_publishes_complete_rows_and_commits():
    rnd = eight_card_last_seat()
    worlds = [(rnd.hands, [])] * 64
    policy = pv.PVSearchBot(predict, evaluator=ZeroEvaluator(), version=2,
        config=pv.PVSearchConfig(checkpoint_sha256='f' * 64, worlds=64,
                                 candidates=8, cap=4000, exact_follow=True, exact_follow_max_cards=7,
                                 exact_follow_solver="compact-level", exact_follow_anytime_eight=True),
        checkpoint='/dev/null', seed=7)
    policy._worlds = lambda *args: (worlds, 64)
    policy.scores = lambda r, s, actions, w: np.zeros((len(w), len(actions)))
    policy._value_means = lambda r, s, actions, w, check: (np.arange(len(actions)), 1)
    seat = rnd.turn
    anchor = exhaustive_legal_actions(rnd, seat, max_hand_cards=8)[0]
    played = policy._search(rnd, seat, anchor, time.perf_counter())
    rec = policy.last_decision_record
    from shengji.train.search_screen import exact_follow_summary, trace_fields
    summary = exact_follow_summary([{"decision_traces": [{"side": "arm", "decisions": [trace_fields(rec)]}]}])
    assert summary["sides"]["arm"]["complete"] == 1
    assert rec["exact_follow_abandoned"] is None
    retained = rec["exact_follow_retained"]
    assert len(retained) == len(rec["admitted"]) - round(0.2 * len(rec["admitted"]))
    assert len(retained) < len(rec["admitted"])
    assert retained != tuple(range(len(retained)))
    solved = [worlds[i] for i in rec["exact_follow_completed"]]
    actions = [rec["admitted"][i] for i in retained]
    ref = rerank_follow(rnd, seat, actions, solved, baseline_index=len(retained)-1,
                        max_hand_cards=8, solver="compact-level")
    from shengji.api.debug_play import play_analysis
    policy.evaluator.identity = lambda: {}
    rows, _ = play_analysis(policy, played, is_attacker=rnd.is_attacker(seat), elapsed=0.1)
    by_play = dict(zip(map(tuple, actions), ref.scores, strict=True))
    expected = [by_play.get(tuple(play)) for play in rec["admitted"]]
    assert [row.get("exact_score") for row in rows] == expected
    trace = trace_fields(rec)
    assert trace["exact_follow_scores"] == expected
    assert trace["exact_follow_baseline_index"] == len(rec["admitted"]) - 1
    trace["exact_follow_retained"] = list(range(len(retained)))
    assert not exact_follow_summary([{"decision_traces": [
        {"side": "arm", "decisions": [trace]}]}])["valid"]
    assert played == actions[ref.winner] == rec["admitted"][rec["admitted_indices"].index(rec["selected_index"])]
    rnd.play(seat, played)


@pytest.mark.parametrize("count", [11, 12])
def test_anytime_eight_discards_interrupted_worlds(monkeypatch, count):
    from shengji.train import pv_exact_follow as exact
    now = [0.]
    def score(rnd, seat, actions, w, cards, nodes, guard, solver, attacker):
        now[0] += 0.26 if w == 1 else (2. if w == count + 1 else 0.01)
        guard()
        return [1., 2.], 1
    monkeypatch.setattr(exact, "_world_scores", score)
    result = exact.rerank_eight_card_follow(
        eight_card_last_seat(), 3, [["a"], ["b"]], range(64), baseline_index=0,
        value_means=[0, 1], max_nodes=100, clock=lambda: now[0])
    assert result.skipped == (1,)
    assert result.completed == (0, *range(2, count + 1))
    assert result.abandoned == (count < 12)
    assert result.winner == int(count >= 12)


@pytest.mark.parametrize("external_limit", [0.15, 1.0])
@pytest.mark.parametrize("count", [11, 12])
def test_anytime_eight_wall_budget_keeps_only_complete_worlds(monkeypatch, external_limit, count):
    from shengji.train import pv_exact_follow as exact

    started = 10.0
    now = started
    visited = []

    def score(rnd, seat, actions, world, cards, nodes, guard, solver, attacker):
        nonlocal now
        visited.append(world)
        if world == 1:
            now += 0.06
        elif world == count + 1:
            now = started + min(external_limit, 0.35) + 0.001
        else:
            now += 0.005
        return [1.0, 2.0], 3

    monkeypatch.setattr(exact.time, "monotonic", lambda: now)
    monkeypatch.setattr(exact, "_world_scores", score)
    result = exact.rerank_eight_card_follow(
        eight_card_last_seat(), 3, [["a"], ["b"]], range(64), baseline_index=0,
        value_means=[0, 1], max_nodes=100, wall_deadline=started + external_limit)
    assert visited == list(range(count + 2))
    assert result.skipped == (1,)
    assert result.completed == (0, *range(2, count + 1))
    assert result.nodes == count * 3
    assert result.abandoned == (count < 12)
    assert result.winner == int(count >= 12)
    assert result.scores == ((1.0, 2.0) if count == 12 else ())


def test_anytime_eight_expired_wall_deadline_never_starts_scoring(monkeypatch):
    from shengji.train import pv_exact_follow as exact

    def score(*args):
        pytest.fail("expired stage started scoring a world")

    def hard_check():
        raise pv.PVSearchBudgetExceeded("decision deadline")

    monkeypatch.setattr(exact, "_world_scores", score)
    kwargs = dict(baseline_index=0, value_means=[0, 1], max_nodes=100,
                  clock=lambda: 10.0, wall_deadline=10.0)
    args = (eight_card_last_seat(), 3, [["a"], ["b"]], range(64))
    result = exact.rerank_eight_card_follow(*args, **kwargs)
    assert result.abandoned and result.winner == 0 and result.completed == ()
    with pytest.raises(pv.PVSearchBudgetExceeded, match="decision deadline"):
        exact.rerank_eight_card_follow(*args, **kwargs, check_budget=hard_check)


def test_anytime_eight_env_registry_reaches_factory(pinned_production_package):
    env = follow_env(pinned_production_package, exact_cards=7)
    baseline, = pv.pv_registry_entries(**pv.pv_env_recipe(env))
    env["SHENGJI_PV_EXACT_FOLLOW_ANYTIME_EIGHT"] = "1"
    name, factory = next(iter(pv.pv_registry_entries(**pv.pv_env_recipe(env)).items()))
    bot = factory(seed=7)
    assert name != baseline and "-xf8any" in name
    assert bot.exact_follow_anytime_eight and bot.exact_follow_max_cards == 7
    env["SHENGJI_PV_EXACT_FOLLOW_EIGHT_WALL"] = "1"
    wall_name, wall_factory = next(iter(pv.pv_registry_entries(**pv.pv_env_recipe(env)).items()))
    assert wall_name != name and "-xf8any-wall350w50-" in wall_name
    assert wall_factory(seed=7).exact_follow_eight_wall
    assert not bot.exact_follow_eight_wall
    env["SHENGJI_PV_EXACT_FOLLOW_ANYTIME_EIGHT"] = "0"
    with pytest.raises(pv.PVSearchPolicyError, match="requires anytime eight"):
        pv.pv_env_recipe(env)
    env["SHENGJI_PV_EXACT_FOLLOW_ANYTIME_EIGHT"] = "1"
    env["SHENGJI_PV_WORLDS"] = "12"
    with pytest.raises(pv.PVSearchPolicyError, match="all 64 worlds"):
        pv.pv_env_recipe(env)


def test_eight_wall_follow_preserves_ballot_after_play_allowance():
    rnd = eight_card_last_seat()
    seat = rnd.turn
    worlds = [(rnd.hands, [])] * 64
    policy = pv.PVSearchBot(predict, evaluator=ZeroEvaluator(), version=2, checkpoint="/dev/null", seed=7,
        config=pv.PVSearchConfig(checkpoint_sha256="f" * 64, worlds=64, candidates=8, cap=4000,
                                 exact_follow=True, exact_follow_max_cards=7, exact_follow_solver="compact-level",
                                 exact_follow_anytime_eight=True, exact_follow_eight_wall=True,
                                 serving_budget_seconds=3))
    policy._worlds = lambda *args: (worlds, 64)
    policy.scores = lambda r, s, actions, w: np.zeros((len(w), len(actions)))
    policy._value_means = lambda r, s, actions, w, check: (np.arange(len(actions)), 1)
    anchor = exhaustive_legal_actions(rnd, seat, max_hand_cards=8)[0]
    played = policy._search(rnd, seat, anchor, time.perf_counter() - 2.5)
    rec = policy.last_decision_record
    assert rec["exact_follow_completed_count"] == 0
    assert rec["exact_follow_abandoned"] == "soft_budget"
    assert played == rec["admitted"][rec["exact_follow_baseline_index"]]
    rnd.play(seat, played)


def test_anytime_eight_hard_deadline_invalidates_completed_worlds(monkeypatch):
    from shengji.train import pv_exact_follow as exact

    def score(rnd, seat, actions, w, cards, nodes, guard, solver, attacker):
        if w == 13:
            raise pv.PVSearchBudgetExceeded("decision deadline")
        return [0., 1.], 1

    monkeypatch.setattr(exact, "_world_scores", score)
    with pytest.raises(pv.PVSearchBudgetExceeded):
        exact.rerank_eight_card_follow(eight_card_last_seat(), 3, [["a"], ["b"]],
                                      range(64), baseline_index=0, value_means=[0, 1],
                                      max_nodes=100)
