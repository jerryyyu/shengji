"""The exact lead stage's tie rule (OFF BY DEFAULT; requires ``exact_lead_endgame``) and deadline.

``exact_lead_tie_baseline`` (``elt``): the exact pass replaces the finalized
baseline lead only on a STRICTLY higher exact mean.

Correctness and identity witnesses only, not a strength or latency claim.
"""
import json
import random
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from shengji.train import pv_exact_endgame as exact
from shengji.train import pv_search_policy as pv
from test_pv_finish_lead import bot, root
from test_encoder_round_compat import pinned_production_package, PACKAGE_SHA  # noqa: F401

TIE = 'SHENGJI_PV_EXACT_LEAD_TIE_BASELINE'
TIE_NAME = 'pv-search-491ee4bf-w64-k8-div-rc-tb-ele-elt-la-dtr-vd-r941bee4b-bury-hybrid-bwv-d6be69630533'


def variant_bot(**flags):
    return bot(exact_lead_endgame=True, **flags)


# ------------------------------------------------------------------ identity

def test_release45_and_s18_names_are_unchanged_and_the_tie_rule_pinned(pinned_production_package):
    from scripts.qualify_exact_lead import qualification_env, R45_NAMES
    env = qualification_env(pinned_production_package, 45)

    def built(**extra):
        entries = pv.pv_registry_entries(**pv.pv_env_recipe({**env, **extra}))
        name, = entries
        return name, entries[name](seed=3)

    for off in ({}, {TIE: '0'}, {TIE: ''}):
        for ele, expected in (('0', R45_NAMES[0]), ('1', R45_NAMES[1])):
            name, policy = built(SHENGJI_PV_EXACT_LEAD_ENDGAME=ele, **off)
            assert name == expected
            # flag-off instance state is exactly S18's / release 45's
            assert 'exact_lead_tie_baseline' not in vars(policy)
    name, policy = built(SHENGJI_PV_EXACT_LEAD_ENDGAME='1', **{TIE: '1'})
    assert name == TIE_NAME and policy.exact_lead_tie_baseline is True
    with pytest.raises(pv.PVSearchPolicyError, match='require exact_lead_endgame'):
        built(**{TIE: '1'})


def test_recipe_payload_carries_the_tie_rule_only_when_on():
    sha = 'f' * 64
    s18 = pv.recipe_payload(pv.PVSearchConfig(checkpoint_sha256=sha, exact_lead_endgame=True))
    assert not {'exact_lead_tie_baseline', 'exact_lead_tie_rule'} & set(s18)
    tie = pv.recipe_payload(pv.PVSearchConfig(checkpoint_sha256=sha, exact_lead_endgame=True,
                                              exact_lead_tie_baseline=True))
    assert tie == {**s18, 'exact_lead_tie_baseline': True,
                   'exact_lead_tie_rule': pv.EXACT_LEAD_TIE_RULE}
    config = pv.PVSearchConfig(checkpoint_sha256=sha, exact_lead_tie_baseline=True)
    with pytest.raises(pv.PVSearchPolicyError, match='require exact_lead_endgame'):
        pv.recipe_payload(config)
    with pytest.raises(pv.PVSearchPolicyError, match='require exact_lead_endgame'):
        bot(exact_lead_tie_baseline=True)
    with pytest.raises(pv.PVSearchPolicyError, match='must be a bool'):
        variant_bot(exact_lead_tie_baseline=1)
    env = dict(SHENGJI_PV_CKPT='x.npz', SHENGJI_PV_SHA256=sha)
    with pytest.raises(pv.PVSearchPolicyError, match='must be 0 or 1'):
        pv.pv_env_recipe({**env, TIE: 'yes'})
    tokens = [t for _, t in pv.RULE_TOKENS]
    assert tokens.index('elt') == tokens.index('ele') + 1


# ------------------------------------------------------------- tie to baseline

@pytest.mark.parametrize('tie_rule', [False, True])
@pytest.mark.parametrize('delta,kind', [(0.25, 'higher'), (0.0, 'tie'), (-0.25, 'lower')])
def test_tie_baseline_replaces_only_on_strict_exact_improvement(monkeypatch, tie_rule, delta, kind):
    rnd = root(2)
    policy = variant_bot(exact_lead_tie_baseline=True) if tie_rule else variant_bot()
    actions = [['C3'], ['C4'], ['C5']]
    means = np.array([1.0, 1.0 + delta, 0.0])
    base = (np.array([5.0, 4.0, 3.0]), 1, 0, actions[0], 3)
    policy._tiebreak = {'base': True}
    monkeypatch.setattr(exact, 'exact_lead_means', lambda *a, **kw:
                        (means, dict(worlds_completed=2, nodes=9, cache_hits=0)))

    def select(*a, **kw):
        policy._tiebreak = {'exact': True}   # the exact pass's own selection records
        return 1
    monkeypatch.setattr(policy, '_select', select)
    monkeypatch.setattr(policy, '_played_cards', lambda action: action)
    result = policy._exact_lead_decision(rnd, rnd.turn, actions, [], time.perf_counter(),
                                         None, [0.0] * 3, base)
    state = policy._exact_lead
    assert state['exact_lead_status'] == 'complete'
    assert result[0] is means and result[1] == 1 and result[4] == 3   # exact means published
    kept = tie_rule and delta <= 0
    if kept:
        assert result[2] == 0 and result[3] == ['C3']
        assert policy._tiebreak == {'base': True}       # baseline records restored
        assert state['exact_lead_change_kind'] == 'unchanged'
        assert state['exact_lead_changed'] is False
        assert state['exact_lead_selected_level_delta'] == 0.0
    else:
        assert result[2] == 1 and result[3] == ['C4']
        assert policy._tiebreak == {'exact': True}
        assert state['exact_lead_change_kind'] == kind
    if tie_rule:
        assert state['exact_lead_tie_baseline_kept'] is kept
        assert state['exact_lead_tie_baseline_exact_index'] == (1 if kept else None)
    else:
        assert not any(k.startswith('exact_lead_tie') for k in state)
    assert 'exact_lead_first_trick' not in state


def test_exact_means_are_dyadic_so_exact_equality_is_a_tie():
    # every per-world level is a half-integer category; 64 worlds divide exactly
    rng = random.Random(5)
    from shengji.rl.value_afterstate import category_signed_level, OUTCOME_CLASSES
    levels = [category_signed_level(c) for c in range(OUTCOME_CLASSES)]
    for _ in range(200):
        a = [rng.choice(levels) for _ in range(64)]
        b = a[:]
        rng.shuffle(b)
        sa = sb = 0.0
        for x, y in zip(a, b):
            sa += x
            sb += y
        assert sa / 64 == sb / 64


# ------------------------------------------------- production package, captured root

def test_the_tie_rule_on_captured_joker_root(pinned_production_package, monkeypatch):
    """#700 captured root (4-card lead); frozen module clock as in
    test_exact_corrects_captured_joker_lead_through_api."""
    from scripts.qualify_exact_lead import qualification_env
    from shengji.train.lead_root_capture import restore_with_ledger
    monkeypatch.setattr(pv, 'time', SimpleNamespace(perf_counter=lambda: 0.0))
    packet = json.loads((Path(__file__).parent / 'fixtures/r44_joker_lead.json').read_text())
    env = {**qualification_env(pinned_production_package, 45),
           'SHENGJI_PV_EXACT_LEAD_ENDGAME': '1'}
    records = {}
    for arm, extra in {'s18': {}, 'elt': {TIE: '1'}}.items():
        entries = pv.pv_registry_entries(**pv.pv_env_recipe({**env, **extra}))
        name, = entries
        rnd, ledger = restore_with_ledger(packet)
        policy = entries[name](seed=941210121)
        policy._refusals = ledger
        cards = policy.decide_play(rnd, 3)
        record = policy.last_decision_record
        assert record['work_complete'] and record['exact_lead_status'] == 'complete'
        assert record['exact_lead_worlds_completed'] == 64
        assert sorted(cards) in [sorted(a) for a in record['admitted']]
        records[arm] = (cards, record, policy.sampler.rng.getstate())
    s18, elt_ = records['s18'], records['elt']
    assert s18[0] == ['BJ'] and elt_[0] == ['BJ']   # a strict improvement: elt agrees
    assert elt_[1]['exact_lead_tie_baseline_kept'] is False
    assert elt_[1]['admitted'] == s18[1]['admitted']
    assert elt_[1]['exact_lead_base_value_means'] == s18[1]['exact_lead_base_value_means']
    assert elt_[2] == s18[2]
    assert elt_[1]['value_means'] == s18[1]['value_means']


# ------------------------------------------------- the exact lead stage's deadline

SECONDS = 'SHENGJI_PV_EXACT_LEAD_MAX_SECONDS'


def served_name(monkeypatch, **extra):
    """The registry name release 48's fly.toml env (plus ``extra``) resolves to,
    with the package hashes stubbed: names and digests read no package bytes."""
    from shengji.ai import cwv_policy
    from release_fixtures import release_env
    env = release_env(48)
    by_path = {env['SHENGJI_PV_CKPT']: env['SHENGJI_PV_SHA256'],
               env['SHENGJI_PV_BELIEF_CKPT']: env['SHENGJI_PV_BELIEF_SHA256']}
    monkeypatch.setattr(cwv_policy, 'file_sha256', lambda path: by_path[str(path)])
    monkeypatch.setattr(pv, 'file_sha256', lambda path: by_path[str(path)])
    name, = pv.pv_registry_entries(**pv.pv_env_recipe({**env, **extra}))
    return name


def test_deadline_default_is_the_served_constant():
    assert pv.EXACT_LEAD_MAX_SECONDS_DEFAULT == pv.EXACT_LEAD_LIMITS['max_seconds'] == 2.25
    assert pv.PVSearchConfig(checkpoint_sha256='f' * 64).exact_lead_max_seconds == 2.25
    assert pv.PVSearchBot.exact_lead_max_seconds == 2.25
    # a default bot carries no deadline instance state
    assert 'exact_lead_max_seconds' not in vars(variant_bot(exact_deep_cards=7))


def test_served_name_is_unchanged_at_the_default_deadline(monkeypatch):
    from release_fixtures import RELEASE48
    for extra in ({}, {SECONDS: ''}, {SECONDS: '2.25'}):
        assert served_name(monkeypatch, **extra) == RELEASE48


def test_the_default_deadline_leaves_the_payload_byte_identical():
    sha = 'f' * 64
    for kw in ({}, dict(exact_lead_endgame=True), dict(exact_lead_endgame=True, exact_deep_cards=7)):
        payload = pv.recipe_payload(pv.PVSearchConfig(checkpoint_sha256=sha, **kw))
        assert 'exact_lead_max_seconds' not in payload
        if kw:
            assert payload['exact_lead_limits'] is pv.EXACT_LEAD_LIMITS
        if 'exact_deep_cards' in kw:
            assert payload['exact_deep_limits'] is pv.EXACT_DEEP_LIMITS


def test_a_longer_deadline_changes_the_name_and_digest(monkeypatch):
    from release_fixtures import RELEASE48
    import re
    base_digest, = re.findall(r'-r([0-9a-f]{8})-bury-', RELEASE48)
    names = {seconds: served_name(monkeypatch, **{SECONDS: seconds}) for seconds in ('600', '2.5')}
    assert len(set(names.values())) == 2
    assert all(n != RELEASE48 and f'-r{base_digest}-' not in n for n in names.values())
    assert '-ed7-els600000-xf7-' in names['600'] and '-els2500-' in names['2.5']
    payload = pv.recipe_payload(pv.PVSearchConfig(
        checkpoint_sha256='f' * 64, exact_lead_endgame=True, exact_deep_cards=8,
        exact_lead_max_seconds=600.0))
    assert payload['exact_lead_limits'] == {**pv.EXACT_LEAD_LIMITS, 'max_seconds': 600.0}
    assert payload['exact_deep_limits'] == pv.EXACT_DEEP_LIMITS


@pytest.mark.parametrize('extra,match', [
    ({SECONDS: 'nan'}, 'exact_lead_max_seconds must be a finite number'),
    ({SECONDS: 'inf'}, 'exact_lead_max_seconds must be a finite number'),
    ({SECONDS: '0'}, 'exact_lead_max_seconds must be a finite number'),
    ({SECONDS: '-1'}, 'exact_lead_max_seconds must be a finite number'),
    ({SECONDS: '1e9'}, 'exact_lead_max_seconds must be a finite number'),
    ({SECONDS: 'soon'}, 'is not a number'),
])
def test_an_invalid_deadline_refuses(extra, match):
    env = dict(SHENGJI_PV_CKPT='x.npz', SHENGJI_PV_SHA256='f' * 64,
               SHENGJI_PV_EXACT_LEAD_ENDGAME='1', SHENGJI_PV_EXACT_DEEP_CARDS='8')
    with pytest.raises(pv.PVSearchPolicyError, match=match):
        pv.pv_env_recipe({**env, **extra})


def test_the_deadline_refuses_without_its_stage():
    env = dict(SHENGJI_PV_CKPT='x.npz', SHENGJI_PV_SHA256='f' * 64)
    with pytest.raises(pv.PVSearchPolicyError, match='needs SHENGJI_PV_EXACT_LEAD_ENDGAME=1'):
        pv.pv_env_recipe({**env, SECONDS: '600'})
    sha = 'f' * 64
    for kw, match in ((dict(exact_lead_max_seconds=600.0), 'needs exact_lead_endgame'),
                      (dict(exact_lead_endgame=True, exact_lead_max_seconds=True),
                       'finite number')):
        with pytest.raises(pv.PVSearchPolicyError, match=match):
            pv.recipe_payload(pv.PVSearchConfig(checkpoint_sha256=sha, **kw))
        with pytest.raises(pv.PVSearchPolicyError, match=match):
            bot(**kw)


@pytest.mark.parametrize('lifted', [False, True])
def test_lead_stage_honours_a_raised_deadline(monkeypatch, lifted):
    from shengji.train import pv_exact_deep
    rnd = root(2)
    kw = dict(exact_lead_max_seconds=600.0) if lifted else {}
    policy = variant_bot(exact_deep_cards=8, **kw)
    clock = [0.0]
    monkeypatch.setattr(pv.time, 'perf_counter', lambda: clock[0])
    actions = [['C3'], ['C4']]
    base = (np.array([0.0, 0.0]), 1, 0, actions[0], 2)
    seen = {}

    def slow(rnd, seat, admitted, worlds, leaf, check, *, max_hand_cards, max_nodes):
        seen['max_nodes'] = max_nodes
        clock[0] = 100.0   # past the default 2.25 s deadline, inside 600 s
        check()
        return np.array([0.0, 1.0]), dict(worlds_completed=2, nodes=9, cache_hits=0)
    monkeypatch.setattr(pv_exact_deep, 'exact_root_means', slow)
    monkeypatch.setattr(policy, '_select', lambda *a, **k: 1)
    monkeypatch.setattr(policy, '_played_cards', lambda action: action)
    result = policy._exact_lead_decision(rnd, rnd.turn, actions, [], 0.0, None, [0.0] * 2, base)
    state = policy._exact_lead
    assert seen['max_nodes'] == 50_000_000
    if lifted:
        assert state['exact_lead_status'] == 'complete'
        assert result[2] == 1 and result[3] == ['C4']
    else:
        assert result is base
        assert state['exact_lead_abandon_reason'] == 'soft_budget'
