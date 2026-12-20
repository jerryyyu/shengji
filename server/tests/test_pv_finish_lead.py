"""The exact lead stage on XMTJ's real late leads, not a strength test.

XMTJ's eight-card late lead is a refused throw; the two-card and five-card
roots of the same round exercise the exact lead stage through the served
wrapper, the server's snapshot and commit, and its budget fallbacks.
"""
import copy
import asyncio
import json
import random
import time
from pathlib import Path

import numpy as np
import pytest

from shengji.rl.replay_log import rebuild_round
from shengji.harvest.legal import resolve_lead
from shengji.train import pv_search_policy as pv
from test_pv_admission_rules import predict, ZeroEvaluator
from test_pv_search_serving import package  # noqa: F401
from test_encoder_round_compat import pinned_production_package, PACKAGE_SHA  # noqa: F401
from release_fixtures import release45_env


def root(cards=8):
    events = json.loads((Path(__file__).parent / 'fixtures/xmtj_round1.json').read_text())
    rnd = rebuild_round(events)
    for event in (e for e in events if e['e'] == 'play'):
        if not rnd.trick.plays and len(rnd.hands[rnd.turn]) == cards:
            return rnd
        rnd.play(event['seat'], event['attempted'])
    raise AssertionError('fixture root missing')


def bot(**kw):
    return pv.PVSearchBot(predict, evaluator=ZeroEvaluator(), version=2,
                         config=pv.PVSearchConfig(checkpoint_sha256='f' * 64,
                             worlds=2, candidates=8, cap=4000, **kw),
                         checkpoint='/dev/null', seed=7)


@pytest.mark.parametrize('expired', [False, True])
def test_tiny_recipe_candidate_survives_server_snapshot_and_commit(package, tmp_path, expired):
    _check_recipe_candidate_snapshot_and_commit(package, tmp_path, expired)


@pytest.mark.parametrize('expired', [False, True])
def test_current_recipe_candidate_survives_server_snapshot_and_commit(pinned_production_package, tmp_path, expired):
    # Do not depend on the Torch-exported tiny fixture: the required production
    # package gate deliberately runs without Torch and must execute both cases.
    _check_recipe_candidate_snapshot_and_commit(
        (str(pinned_production_package), PACKAGE_SHA), tmp_path, expired)


def _check_recipe_candidate_snapshot_and_commit(decision_package, tmp_path, expired):
    """Current serving flags/W64/bury wrapper and actual API consumer.

    Tiny and hash-pinned production packages; not a strength comparison or
    production-host latency measurement. CI's required package gate cannot skip.
    """
    from shengji.api import server as srv
    from shengji.engine.game import Game

    path, sha = decision_package
    env = release45_env()
    recipe = pv.pv_env_recipe({**env, 'SHENGJI_PV_CKPT': path,
                              'SHENGJI_PV_SHA256': sha,
                              'SHENGJI_PV_EXACT_LEAD_ENDGAME': '1'})
    if expired:
        recipe['serving_budget_seconds'] = 1e-9
    entries = pv.pv_registry_entries(**recipe)
    name, = entries

    async def scenario():
        rnd = root(2)
        policy = entries[name](seed=17)
        direct = entries[name](seed=17)
        expected = direct.decide_play(copy.deepcopy(rnd), rnd.turn)
        accepted, _ = resolve_lead(rnd, rnd.turn, expected)
        game = Game(random.Random(7))
        game.round = rnd
        room = srv.Room(code='FINISH', game=game, bot=policy,
                        seats=[srv.Seat(str(s), is_bot=True) for s in range(4)], log_dir=tmp_path)
        room.ids = [dict(enumerate(hand)) for hand in rnd.hands]
        room._kitty_given = True
        events = []
        room.log_event = lambda kind, **data: events.append((kind, data))
        seat = rnd.turn
        before = policy.sampler.rng.getstate()
        hand_before = list(rnd.hands[seat])
        prepared = await srv._paced_bot_step(room, seat, minimum_turn_seconds=0)
        assert prepared is not None and room.bot is policy
        assert policy.sampler.rng.getstate() == before and rnd.hands[seat] == hand_before
        copied = prepared.decision.snapshot.bot_copy
        assert copied is not policy and copied.exact_lead_endgame
        assert isinstance(copied, pv.PVSearchBuryBot)
        record = copied.last_decision_record
        assert record['work_complete'] == (not expired)
        if expired:
            assert record['reason'] == 'budget' and copied.sampler.rng.getstate() == before
        else:
            assert record['worlds'] == 64
            assert record['exact_lead_status'] == 'complete'
            assert record['exact_lead_worlds_completed'] == 64
        assert list(prepared.decision.cards) == expected
        assert any(kind == 'model_search' for kind, _ in events)
        assert srv._commit_bot_turn(room, prepared)
        assert room.bot is copied and room.bot.exact_lead_endgame
        assert len(rnd.hands[seat]) == len(hand_before) - len(accepted)
        assert not srv._commit_bot_turn(room, prepared)  # no duplicate commit

    asyncio.run(scenario())


@pytest.mark.parametrize('release', [44, 45])
def test_portable_qualification_preserves_partial_and_refuses_overwrite(tmp_path, release):
    import runpy
    module = runpy.run_path(str(Path(__file__).parents[1] / 'scripts/qualify_exact_lead.py'))
    main = module['main']
    calls = []
    async def incomplete(checkpoint, dest, selected_release):
        calls.append((checkpoint, selected_release))
        dest.write('{"passed":false}\n')
        dest.flush()
        return 1
    main.__globals__['qualify'] = incomplete
    out = tmp_path / 'qualification.jsonl'
    argv = ['--checkpoint', 'not-opened.npz', '--out', str(out)]
    if release == 45:
        argv += ['--release', '45']
    assert main(argv) == 1
    assert json.loads(out.read_text()) == {'passed': False}
    with pytest.raises(FileExistsError):
        main(argv)
    assert len(calls) == 1
    assert calls[0][1] == release


def test_exact_stage_expiry_preserves_base_through_server_commit(pinned_production_package, tmp_path, monkeypatch):
    _check_exact_stage_expiry_server_commit(
        (str(pinned_production_package), PACKAGE_SHA), tmp_path, monkeypatch)


def test_tiny_exact_stage_expiry_preserves_base_through_server_commit(package, tmp_path, monkeypatch):
    _check_exact_stage_expiry_server_commit(package, tmp_path, monkeypatch)


def _check_exact_stage_expiry_server_commit(decision_package, tmp_path, monkeypatch):
    """Deadline correctness at the real consumer, not a wall-time benchmark."""
    from types import SimpleNamespace
    from shengji.api import server as srv
    from shengji.engine.game import Game
    from shengji.train import pv_exact_endgame as exact

    path, sha = decision_package
    env = release45_env()
    recipe = pv.pv_env_recipe({**env, 'SHENGJI_PV_CKPT': path,
                              'SHENGJI_PV_SHA256': sha,
                              'SHENGJI_PV_EXACT_LEAD_ENDGAME': '0',
                              'SHENGJI_PV_SERVING_BUDGET_SECONDS': '3'})
    clock = [0.0]
    # Replace only the policy's clock reference, not Python's shared time
    # module: asyncio, the worker queue and the server retain real clocks.
    monkeypatch.setattr(pv, 'time', SimpleNamespace(perf_counter=lambda: clock[0]))
    entries = pv.pv_registry_entries(**recipe)
    baseline = next(iter(entries.values()))(seed=17)
    entries = pv.pv_registry_entries(**{**recipe, 'exact_lead_endgame': True})
    policy = next(iter(entries.values()))(seed=17)
    reached = []

    def expire(rnd, seat, actions, worlds, leaf, check, **kwargs):
        reached.append(len(worlds))
        clock[0] = 2.3  # past optional 2.25 s, before whole-search 3 s
        check()
        raise AssertionError('expired exact pass continued')

    monkeypatch.setattr(exact, 'exact_lead_means', expire)

    async def scenario():
        rnd = root(2)
        seat = rnd.turn
        expected = baseline.decide_play(copy.deepcopy(rnd), seat)
        # The production package can attempt a refused throw here. Preserve
        # that baseline choice and let the engine commit its forced subset.
        accepted, _ = resolve_lead(rnd, seat, expected)
        game = Game(random.Random(7))
        game.round = rnd
        room = srv.Room(code='EXPIRY', game=game, bot=policy,
                        seats=[srv.Seat(str(s), is_bot=True) for s in range(4)],
                        log_dir=tmp_path)
        room.ids = [dict(enumerate(hand)) for hand in rnd.hands]
        room._kitty_given = True
        events = []
        room.log_event = lambda kind, **data: events.append((kind, data))
        before = policy.sampler.rng.getstate()
        hands_before = copy.deepcopy(rnd.hands)
        prepared = await srv._paced_bot_step(room, seat, minimum_turn_seconds=0)
        assert prepared is not None and reached == [64]
        assert room.bot is policy and policy.sampler.rng.getstate() == before
        assert rnd.hands == hands_before and rnd.turn == seat and not rnd.trick.plays
        copied = prepared.decision.snapshot.bot_copy
        assert isinstance(copied, pv.PVSearchBuryBot) and copied is not policy
        record = copied.last_decision_record
        assert record['work_complete'] and record['worlds'] == 64
        assert record['exact_lead_status'] == 'abandoned'
        assert record['exact_lead_abandon_reason'] == 'soft_budget'
        assert record['exact_lead_worlds_completed'] is None
        assert 'exact_lead_selected_level_delta' not in record
        assert record['value_means'] == baseline.last_decision_record['value_means']
        assert copied.sampler.rng.getstate() == baseline.sampler.rng.getstate()
        assert list(prepared.decision.cards) == expected
        assert [data['event'] for kind, data in events if kind == 'model_search'] == [
            'queued', 'running', 'completed']
        assert srv._commit_bot_turn(room, prepared) and room.bot is copied
        remaining = list(hands_before[seat])
        for card in accepted:
            remaining.remove(card)
        assert rnd.hands[seat] == remaining
        assert not srv._commit_bot_turn(room, prepared)

    asyncio.run(scenario())


def test_exact_flag_identity_and_incompatible_recipes(package):
    path, sha = package
    env = dict(SHENGJI_PV_CKPT=path, SHENGJI_PV_SHA256=sha)
    off = pv.pv_registry_entries(**pv.pv_env_recipe(env))
    explicit_off = pv.pv_registry_entries(**pv.pv_env_recipe({**env, 'SHENGJI_PV_EXACT_LEAD_ENDGAME':'0'}))
    assert list(off) == list(explicit_off)
    assert 'exact_lead_endgame' not in pv.recipe_payload(pv.PVSearchConfig(checkpoint_sha256=sha))
    on = pv.pv_registry_entries(**pv.pv_env_recipe({**env, 'SHENGJI_PV_EXACT_LEAD_ENDGAME':'1'}))
    name, = on
    assert '-ele-' in name and on[name](seed=1).exact_lead_endgame
    with pytest.raises(pv.PVSearchPolicyError):
        pv.pv_env_recipe({**env, 'SHENGJI_PV_EXACT_LEAD_ENDGAME':'yes'})


def test_exact_failure_preserves_completed_base_and_selection_state(package, monkeypatch):
    from shengji.train import pv_exact_endgame as exact
    path, sha = package
    rnd = root(2)
    off = pv.make_pv_search_bot(path, sha256=sha, worlds=2, candidates=8, seed=17)
    on = pv.make_pv_search_bot(path, sha256=sha, worlds=2, candidates=8, seed=17,
                             exact_lead_endgame=True)
    expected = off.decide_play(copy.deepcopy(rnd), rnd.turn)
    def fail(*args, **kwargs):
        on._tiebreak = {'corrupted': True}
        raise RuntimeError('incomplete exact pass')
    monkeypatch.setattr(exact, 'exact_lead_means', fail)
    actual = on.decide_play(copy.deepcopy(rnd), rnd.turn)
    assert actual == expected and on.sampler.rng.getstate() == off.sampler.rng.getstate()
    assert on.last_decision_record['work_complete']
    assert on.last_decision_record['exact_lead_status'] == 'abandoned'
    assert on.last_decision_record['value_means'] == off.last_decision_record['value_means']
    assert on._tiebreak == off._tiebreak


def test_exact_soft_expiry_keeps_base_without_partial_values(monkeypatch):
    from shengji.train import pv_exact_endgame as exact
    rnd = root(2)
    policy = bot(exact_lead_endgame=True)
    clock = [0.0]
    monkeypatch.setattr(pv.time, 'perf_counter', lambda: clock[0])
    base = (np.array([-2.0]), 1, 0, [rnd.hands[rnd.turn][0]], 1)
    policy._tiebreak = {'base': True}
    def expire(rnd, seat, actions, worlds, leaf, check, **kwargs):
        policy._tiebreak = {'partial': True}
        clock[0] = 3.0
        check()
        raise AssertionError('expired exact pass continued')
    monkeypatch.setattr(exact, 'exact_lead_means', expire)
    result = policy._exact_lead_decision(rnd, rnd.turn, [base[3]],
        [(copy.deepcopy(rnd.hands), list(rnd.buried))], 0.0, None, [0.0], base)
    assert result is base
    assert policy._tiebreak == {'base': True}
    assert policy._exact_lead['exact_lead_abandon_reason'] == 'soft_budget'
    assert policy._exact_lead['exact_lead_worlds_completed'] is None
    assert 'exact_lead_selected_level_delta' not in policy._exact_lead


@pytest.mark.parametrize('delta,winner,override,kind', [
    (0.25, 1, False, 'higher'), (0.0, 1, False, 'tie'),
    (-0.25, 1, False, 'lower'), (0.25, 0, False, 'unchanged'),
    (0.25, 1, True, 'post_selection_override'),
])
def test_exact_change_classification_survives_wide_screen_trace(monkeypatch, delta, winner, override, kind):
    pytest.importorskip('torch')  # TimedPolicy imports training code; server CI is torch-free.
    from shengji.train import pv_exact_endgame as exact
    from shengji.train.search_screen import TimedPolicy
    rnd = root(2)
    policy = bot(exact_lead_endgame=True)
    actions = [['C3'], ['C4']] + [['C5']] * 15
    means = np.array([1.0, 1.0 + delta] + [0.0] * 15)
    # Deliberately unrelated head predictions: delta must use exact means only.
    base = (np.array([100.0] * 17), 1, 0, actions[0], 1)
    monkeypatch.setattr(exact, 'exact_lead_means', lambda *a, **kw:
        (means, dict(worlds_completed=2, nodes=12, cache_hits=1)))
    monkeypatch.setattr(policy, '_select', lambda *a, **kw: winner)
    monkeypatch.setattr(policy, '_played_cards', lambda *a, **kw:
        ['D3'] if override else actions[winner])
    result = policy._exact_lead_decision(rnd, rnd.turn, actions, [],
        time.perf_counter(), None, [0.0] * 17, base)
    policy.last_decision_record = {'schema': 'pv-search-decision-v1',
        'played': result[3], 'value_means': result[0].tolist(), **policy._exact_lead}
    monkeypatch.setattr(policy, 'decide_play', lambda *a: result[3])
    consumer = TimedPolicy(policy)
    assert consumer.decide_play(rnd, rnd.turn) == result[3]
    trace, = consumer.decisions
    assert 'value_means' not in trace and trace['value_means__len'] == 17
    assert trace['exact_lead_change_kind'] == kind
    assert trace['exact_lead_selected_level_mean'] == means[winner]
    assert trace['exact_lead_base_level_mean'] == 1.0
    assert trace['exact_lead_selected_level_delta'] == means[winner] - 1.0
    # Consume the JSON-persisted real producer -> TimedPolicy trace, including
    # wide ballots whose numeric vectors have deliberately been dropped.
    import json
    from shengji.train.search_screen import exact_lead_summary
    saved = json.loads(json.dumps([{'decision_traces': [
        {'side': 'arm', 'decisions': consumer.decisions}]}]))
    summary = exact_lead_summary(saved)
    assert summary['valid']
    assert summary['cost_valid'] and summary['cost_complete']
    cost = summary['sides']['arm']['stage_cost']['complete']
    assert cost['count'] == 1
    assert cost['max_seconds'] == trace['exact_lead_seconds']
    assert summary['sides']['arm']['change_kinds'][kind] == 1
    assert summary['sides']['arm']['changed'] == int(kind != 'unchanged')


def test_diagnostic_recipe_is_release44_plus_exact(pinned_production_package):
    import json
    from pathlib import Path
    from scripts.lead_admission_diagnostic import served_capture_bots
    path, sha = pinned_production_package, PACKAGE_SHA
    snapshot = json.loads((Path(__file__).parent / 'fixtures/r44_exact_lead_env.json').read_text())
    bots, identity = served_capture_bots(str(path), sha, 17, snapshot)
    assert all(b.exact_lead_endgame for b in bots)
    assert identity['policy'] == snapshot['SHENGJI_BOT']
    snapshot.update(SHENGJI_PV_CKPT=str(path), SHENGJI_PV_EXACT_LEAD_ENDGAME='0')
    entries = pv.pv_registry_entries(**pv.pv_env_recipe(snapshot))
    assert list(entries) == ['pv-search-491ee4bf-w64-k8-div-rc-tb-la-dtr-vd-radd86676-bury-hybrid-6c1fb26b80e6']


@pytest.mark.parametrize('wide_bury', [False, True], ids=['release44', 'proposed_release45'])
def test_exact_corrects_captured_joker_lead_through_api(pinned_production_package, tmp_path, monkeypatch, wide_bury):
    """#700 captured root 94121012:0 / round7 / trick11 / seat3.

    Ordinary W64 sampler, restored refusal history and actual server commit.
    Fresh diagnostic seed, NOT original RNG replay. Disable wall-clock deadlines
    for deterministic correctness CI; real local budget witnesses live on #700.
    """
    from shengji.api import server as srv
    from shengji.engine.game import Game
    from shengji.train.lead_root_capture import restore_with_ledger
    from types import SimpleNamespace

    # Replace this module's clock reference, not global time used by asyncio.
    monkeypatch.setattr(pv, 'time', SimpleNamespace(perf_counter=lambda: 0.0))
    packet = json.loads((Path(__file__).parent / 'fixtures/r44_joker_lead.json').read_text())
    # Exercise the qualifier's actual recipe producer through the server
    # consumer, rather than maintaining a second hand-written test recipe.
    from scripts.qualify_exact_lead import qualification_env, R45_NAMES
    env = qualification_env(pinned_production_package, 45 if wide_bury else 44)

    async def scenario():
        records = []
        for enabled in (False, True):
            rnd, ledger = restore_with_ledger(packet)
            assert len(ledger.refusals) == 1 and rnd.turn == 3
            recipe = pv.pv_env_recipe({**env, 'SHENGJI_PV_CKPT': str(pinned_production_package),
                'SHENGJI_PV_SHA256': PACKAGE_SHA, 'SHENGJI_PV_EXACT_LEAD_ENDGAME': str(int(enabled))})
            entries = pv.pv_registry_entries(**recipe)
            name, = entries
            if wide_bury:
                assert name == R45_NAMES[int(enabled)]
            if not enabled:
                assert name == ('pv-search-491ee4bf-w64-k8-div-rc-tb-la-dtr-vd-'
                                'radd86676-bury-hybrid-' +
                                ('bwv-7a73e8fbf1a8' if wide_bury else '6c1fb26b80e6'))
            policy = entries[name](seed=941210121)
            policy._refusals = ledger
            game = Game(random.Random(7))
            game.round = rnd
            room = srv.Room(code='JOKER', game=game, bot=policy,
                seats=[srv.Seat(str(s), is_bot=True) for s in range(4)], log_dir=tmp_path)
            room.ids = [dict(enumerate(hand)) for hand in rnd.hands]
            room._kitty_given = True
            room.log_event = lambda *a, **kw: None
            before = copy.deepcopy(rnd.hands)
            prepared = await srv._paced_bot_step(room, 3, minimum_turn_seconds=0)
            assert prepared is not None and rnd.hands == before
            expected = ['BJ'] if enabled else ['BJ', 'S5', 'S8', 'SQ']
            assert list(prepared.decision.cards) == expected
            copied = prepared.decision.snapshot.bot_copy
            record = copied.last_decision_record
            assert record['work_complete'] and record['worlds'] == 64
            if enabled:
                assert record['exact_lead_status'] == 'complete'
                assert record['exact_lead_worlds_completed'] == 64
                assert record['value_means'][record['admitted'].index(['BJ'])] == 2.296875
                assert record['exact_lead_changed'] is True
                assert record['exact_lead_change_kind'] == 'higher'
                assert record['exact_lead_selected_level_delta'] == 0.328125
                assert record['admitted'][record['exact_lead_base_selected_index']] == ['BJ', 'S5', 'S8', 'SQ']
            assert srv._commit_bot_turn(room, prepared)
            assert room.bot is copied and not srv._commit_bot_turn(room, prepared)
            records.append((record, copied.sampler.rng.getstate()))
        assert records[0][0]['admitted'] == records[1][0]['admitted']
        assert records[0][0]['value_means'] == records[1][0]['exact_lead_base_value_means']
        assert records[0][1] == records[1][1]

    asyncio.run(scenario())
