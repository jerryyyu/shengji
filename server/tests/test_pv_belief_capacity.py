"""The capacity-aware draw of the S17 belief proposal (`train.belief_seq.sample_worlds_capacity`
inside `ai.belief_numpy.BeliefProposal`) and the declaration pins of the served proposal.

Witnesses: the draw keeps sizes, the feasible mask and completability exactly, is seeded, and
bounds the trumps a non-banker's hidden kitty takes against the marginals' near-zero kitty mass
(a reweighting, not a hard cap: the leak is the forced tail, measured here against the plain
draw on the same copy orders); it never deals a twin the history constraints forbid.
"""
import copy
from collections import Counter
from dataclasses import replace

import numpy as np
import pytest

from shengji.ai import belief_numpy as bn
from shengji.ai import history_legality as HL
from shengji.ai.memory import Memory
from shengji.engine.cards import TRUMP
from shengji.rl.encode import CARD_INDEX
from shengji.train import belief_seq as bs
from shengji.train import pv_search_policy as pv
from test_refusal_constraints import PRODUCTION_ENV, PRODUCTION_NAME, PRODUCTION_SHA
from test_world_history_legal import RELEASE45_ENV, RELEASE45_NAME, W, fixture, served
from test_pv_belief_worlds import BELIEF_KEYS, _SHAS, names, package, production_package  # noqa: F401
from test_encoder_round_compat import pinned_production_package  # noqa: F401

#: the S17 package the v86 arm serves (`s17_full_h.npz`) and that arm's name
S17_SHA = "cb02e1b67ecd6910d44a5928bf626f54fbe22606a3f04404332c738246f33acb"
BW_NAME = "pv-search-491ee4bf-w64-k8-div-rc-whl-whd-bw-tb-la-dtr-vd-rf3d08fa0-bury-hybrid-bwv-358a544ea5fb"
DECLARATIONS_FLAG = "SHENGJI_PV_BELIEF_DECLARATIONS"


def bw_env(ckpt, sha):
    return {**RELEASE45_ENV, "SHENGJI_PV_WORLD_HISTORY_LEGAL": "1",
            "SHENGJI_PV_WORLD_HISTORY_DRAW": "1", "SHENGJI_PV_BELIEF_WORLDS": "1",
            "SHENGJI_PV_BELIEF_CKPT": ckpt, "SHENGJI_PV_BELIEF_SHA256": sha}


def test_declarations_recipe_identity(production_package, monkeypatch):
    monkeypatch.setitem(_SHAS, "s17_full_h.npz", S17_SHA)
    bw = bw_env("s17_full_h.npz", S17_SHA)
    off = pv.pv_env_recipe({**bw, DECLARATIONS_FLAG: "0"})
    assert off == pv.pv_env_recipe(bw)
    assert list(pv.pv_registry_entries(**off)) == [BW_NAME]
    on, = names({**bw, DECLARATIONS_FLAG: "1"})
    assert "-bw-bwdcl-tb-" in on and on != BW_NAME

    base = pv.PVSearchConfig(checkpoint_sha256=PRODUCTION_SHA, world_history_legal=True,
                             world_history_draw=True, belief_worlds=True, belief_sha256=S17_SHA)
    enabled = replace(base, belief_declarations=True)
    payload = pv.recipe_payload(base)
    assert "belief_declarations" not in payload
    assert pv.recipe_payload(enabled) == {**payload, "belief_declarations": True}
    assert pv.recipe_digest(base) != pv.recipe_digest(enabled)


def test_declarations_require_belief_worlds():
    with pytest.raises(pv.PVSearchPolicyError, match="belief_declarations requires belief_worlds"):
        pv.pv_env_recipe({**RELEASE45_ENV, DECLARATIONS_FLAG: "1"})
    with pytest.raises(pv.PVSearchPolicyError, match="must be 0 or 1"):
        pv.pv_env_recipe({**RELEASE45_ENV, DECLARATIONS_FLAG: "yes"})
    with pytest.raises(pv.PVSearchPolicyError, match="belief_declarations requires belief_worlds"):
        pv.recipe_payload(pv.PVSearchConfig(checkpoint_sha256=PRODUCTION_SHA,
                                            belief_declarations=True))
    with pytest.raises(pv.PVSearchPolicyError, match="belief_declarations requires belief_worlds"):
        served(belief_declarations=True)
    with pytest.raises(pv.PVSearchPolicyError, match="belief_declarations must be a bool"):
        served(belief_declarations=1)


# ------------------------------------------------------------------ the draw

def starved_kitty():
    """50 unknown copies for three 14-card hands and an 8-card kitty, every
    copy feasible everywhere; the first 20 ("trumps") have NO kitty mass, the
    other 30 are uniform.  Projected, the marginals expect ~0 kitty trumps."""
    n_c = np.zeros(bs.N_CARDS, np.int64)
    n_c[:50] = 1
    M = np.zeros((bs.N_CARDS, bs.N_RECV), bool)
    M[:50] = True
    sizes = np.array([14, 14, 14, 8])
    P = np.zeros((bs.N_CARDS, bs.N_RECV))
    P[:20] = [1 / 3, 1 / 3, 1 / 3, 0.0]
    P[20:50] = 0.25
    Q = bs.project_sizes(P, n_c, sizes, M)
    assert (Q[:20, 3] * n_c[:20]).sum() < 1e-6
    return Q, n_c, M, sizes


def test_capacity_draw_keeps_sizes_mask_and_completability_and_is_seeded():
    Q, n_c, M, sizes = starved_kitty()
    for seed in (9, 10):
        worlds = bs.sample_worlds_capacity(Q, n_c, M, sizes, 50, np.random.default_rng(seed))
        assert worlds.shape == (50, bs.N_CARDS, bs.N_RECV) and worlds.dtype == np.int16
        assert (worlds.sum(-1) == n_c[None]).all()
        assert (worlds.sum(1) == sizes[None]).all()
        assert not (worlds[:, ~M] > 0).any()
    a = bs.sample_worlds_capacity(Q, n_c, M, sizes, 50, np.random.default_rng(9))
    b = bs.sample_worlds_capacity(Q, n_c, M, sizes, 50, np.random.default_rng(9))
    c = bs.sample_worlds_capacity(Q, n_c, M, sizes, 50, np.random.default_rng(10))
    assert (a == b).all() and not (a == c).all()
    # a receiver no copy may fill is an infeasible state, as for the plain draw
    tight = M.copy()
    tight[:, 3] = False
    with pytest.raises(bs.BeliefSeqError, match="infeasible"):
        bs.sample_worlds_capacity(np.where(tight, Q, 0.0), n_c, tight, sizes, 4,
                                  np.random.default_rng(0))
    with pytest.raises(bs.BeliefSeqError, match="nonnegative"):
        bs.sample_worlds_capacity(np.where(M, -1.0, 0.0), n_c, M, sizes, 4,
                                  np.random.default_rng(0))


def test_capacity_draw_bounds_the_kitty_trumps_the_plain_draw_forces():
    """The plain draw fills an under-filled kitty at the end with whatever is
    left, so copies with no kitty mass land there; the capacity draw raises
    the kitty's weight while it runs behind, so the forced tail is rare.  On
    the same 16 copy orders (seeded), per order and in all."""
    Q, n_c, M, sizes = starved_kitty()
    plain, capacity, worst = [], [], 0
    for seed in range(16):
        p = bs.sample_worlds(Q, n_c, M, sizes, 200, np.random.default_rng(seed))[:, :20, 3].sum(1)
        c = bs.sample_worlds_capacity(Q, n_c, M, sizes, 200,
                                      np.random.default_rng(seed))[:, :20, 3].sum(1)
        assert c.mean() <= p.mean()
        plain.append(p.mean())
        capacity.append(c.mean())
        worst = max(worst, int(c.max()))
    assert np.mean(plain) > 0.2
    assert np.mean(capacity) < 0.15
    assert np.mean(capacity) < np.mean(plain) / 2
    assert worst <= 3


class NoKittyTrumps:
    """A stand-in belief model: uniform over each copy's feasible receivers,
    except that a trump has no kitty mass (what the S17 marginals say at a
    non-banker's early decision)."""

    def __init__(self, rnd):
        codes = sorted(CARD_INDEX, key=CARD_INDEX.get)
        self.trump = np.array([rnd.ordering.eff_suit(c) == TRUMP for c in codes])

    def marginals(self, inp):
        P = np.asarray(inp["M"], bool).astype(float)
        P[self.trump, 3] = 0.0
        s = P.sum(-1, keepdims=True)
        return np.where(s > 0, P / np.where(s > 0, s, 1.0), 0.0)


def test_served_proposal_with_capacity_leaks_fewer_kitty_trumps_on_real_states():
    """Through `BeliefProposal` (real inputs, mask, projection, constraints):
    on every non-banker state with a hidden kitty, 64 worlds per draw."""
    from test_world_history_draw import states
    trumps = {False: [], True: []}
    for rnd, seat in states(n_games=6):
        if seat == rnd.banker:
            continue
        model = NoKittyTrumps(rnd)
        constraints = HL.draw_constraints(rnd, seat)
        mem = Memory(rnd, seat, own_kitty=True)
        for capacity in (False, True):
            propose = bn.BeliefProposal(model, rnd, seat, (), seed=3, batch=64,
                                        forbidden=constraints, capacity=capacity)
            assert propose.kitty_hidden
            for _ in range(64):
                hands, buried = propose(rnd, seat, mem)
                assert len(buried) == len(rnd.buried)
                trumps[capacity].append(sum(rnd.ordering.eff_suit(c) == TRUMP for c in buried))
    assert len(trumps[True]) == len(trumps[False]) >= 40 * 64
    plain, capacity = np.mean(trumps[False]), np.mean(trumps[True])
    assert capacity < plain
    assert capacity < 0.2


def test_the_capacity_proposal_never_deals_a_forbidden_twin(package, monkeypatch):
    from test_world_history_draw import breaks_constraints, states
    monkeypatch.setattr(bn, "PREP_SECONDS", 60.0)
    model = bn.load_belief_numpy(package["path"], package["sha256"])
    checked = constrained = 0
    for rnd, seat in states(n_games=4):
        constraints = HL.draw_constraints(rnd, seat)
        propose = bn.BeliefProposal(model, rnd, seat, (), seed=3, batch=16, forbidden=constraints,
                                    capacity=True)
        mem = Memory(rnd, seat, own_kitty=True)
        for _ in range(16):
            hands, _ = propose(rnd, seat, mem)
            full = [hands.get(s, rnd.hands[s]) for s in range(4)]
            assert not breaks_constraints(constraints, full, rnd.ordering)
            for s in range(4):
                assert len(full[s]) == len(rnd.hands[s])
            checked += 1
        constrained += bool(constraints)
    assert checked > 100 and constrained > 3
