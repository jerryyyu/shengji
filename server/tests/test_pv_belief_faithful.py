"""The OPTIONAL faithful draw of the S17 belief proposal (``belief_faithful``,
`train.belief_seq.sample_worlds_faithful` inside `ai.belief_numpy.BeliefProposal`).

Witnesses: off, the production, ``bw`` and release-55 names and digests are
unchanged; on, the name gains ``-bwf`` after ``-bw`` and the digest names the
faithful proposal; the flag needs ``belief_worlds`` and excludes ``-bwc``; the
draw keeps sizes, the feasible mask and completability exactly and is seeded;
its delivered receiver frequencies track the projection where the plain
draw's last-placed copies drift; the served draw with the flag is history
legal, never deals a forbidden twin, is recorded and reaches the release-55
served bot.
"""
import copy
from collections import Counter
from dataclasses import replace

import numpy as np
import pytest

from shengji.ai import belief_numpy as bn
from shengji.ai import history_legality as HL
from shengji.ai.memory import Memory
from shengji.train import belief_seq as bs
from shengji.train import pv_search_policy as pv
from test_refusal_constraints import PRODUCTION_ENV, PRODUCTION_NAME, PRODUCTION_SHA
from test_world_history_legal import RELEASE45_ENV, RELEASE45_NAME, W, fixture, served
from test_pv_belief_worlds import BELIEF_KEYS, _SHAS, names, package, production_package  # noqa: F401
from test_pv_belief_capacity import BW_NAME, S17_SHA, bw_env

FLAG = "SHENGJI_PV_BELIEF_FAITHFUL"
CAPACITY_FLAG = "SHENGJI_PV_BELIEF_CAPACITY"


def test_names_unchanged_off_and_distinct_on(production_package, monkeypatch):
    monkeypatch.setitem(_SHAS, "s17_full_h.npz", S17_SHA)
    assert names(PRODUCTION_ENV) == [PRODUCTION_NAME]
    assert names(RELEASE45_ENV) == [RELEASE45_NAME]
    bw = bw_env("s17_full_h.npz", S17_SHA)
    assert names(bw) == [BW_NAME]
    assert names({**bw, FLAG: "0"}) == [BW_NAME]
    bwf, = names({**bw, FLAG: "1"})
    assert "-whl-whd-bw-bwf-tb-" in bwf and bwf != BW_NAME
    assert bwf.split("-bury-")[1].startswith("hybrid-bwv-")
    base = pv.PVSearchConfig(checkpoint_sha256=PRODUCTION_SHA, serving_budget_seconds=3.0,
                             world_history_legal=True, world_history_draw=True,
                             belief_worlds=True, belief_sha256=S17_SHA)
    on = replace(base, belief_faithful=True)
    pb, po = pv.recipe_payload(base), pv.recipe_payload(on)
    assert "belief_faithful" not in pb and po["belief_faithful"] is True
    assert pb["belief_worlds_package"]["proposal"] == bn.PROPOSAL
    assert po["belief_worlds_package"]["proposal"] == bn.PROPOSAL_FAITHFUL
    assert {k: v for k, v in po["belief_worlds_package"].items() if k != "proposal"} == \
        {k: v for k, v in pb["belief_worlds_package"].items() if k != "proposal"}
    assert pv.recipe_digest(base) != pv.recipe_digest(on)
    assert pv.RULE_FLAGS["BELIEF_FAITHFUL"] == "belief_faithful"
    assert pv.SAMPLER_DEFAULTS["belief_faithful"] is False
    assert pv.RULE_TOKENS[pv.RULE_TOKENS.index(("belief_capacity", "bwc")) + 1] == \
        ("belief_faithful", "bwf")
    declared, = names({**bw, FLAG: "1", "SHENGJI_PV_BELIEF_DECLARATIONS": "1"})
    assert "-bw-bwf-bwdcl-tb-" in declared


def test_flag_contract(production_package, monkeypatch):
    monkeypatch.setitem(_SHAS, "s17_full_h.npz", S17_SHA)
    with pytest.raises(pv.PVSearchPolicyError, match="belief_faithful requires belief_worlds"):
        pv.recipe_payload(pv.PVSearchConfig(checkpoint_sha256=PRODUCTION_SHA,
                                            belief_faithful=True))
    with pytest.raises(pv.PVSearchPolicyError, match="belief_faithful requires belief_worlds"):
        served(world_history_legal=True, world_history_draw=True, belief_faithful=True)
    with pytest.raises(pv.PVSearchPolicyError, match="belief_faithful requires belief_worlds"):
        names({**RELEASE45_ENV, FLAG: "1"})
    with pytest.raises(pv.PVSearchPolicyError, match="must be 0 or 1"):
        pv.pv_env_recipe({**PRODUCTION_ENV, FLAG: "yes"})
    bw = bw_env("s17_full_h.npz", S17_SHA)
    with pytest.raises(pv.PVSearchPolicyError, match="excludes belief_capacity"):
        names({**bw, FLAG: "1", CAPACITY_FLAG: "1"})
    with pytest.raises(pv.PVSearchPolicyError, match="excludes belief_capacity"):
        served(world_history_legal=True, world_history_draw=True, belief_worlds=True,
               belief_sha256=S17_SHA, belief_capacity=True, belief_faithful=True)
    with pytest.raises(pv.PVSearchPolicyError, match="belief_faithful must be a bool"):
        served(world_history_legal=True, world_history_draw=True, belief_worlds=True,
               belief_sha256=S17_SHA, belief_faithful=1)
    assert "belief_faithful" not in pv.pv_env_recipe({**RELEASE45_ENV, FLAG: "0"})
    assert served(world_history_legal=True, world_history_draw=True, belief_worlds=True,
                  belief_sha256=S17_SHA).belief_faithful is False
    assert served(world_history_legal=True, world_history_draw=True, belief_worlds=True,
                  belief_sha256=S17_SHA, belief_faithful=True).belief_faithful is True


# ------------------------------------------------------------------ the draw

def skewed_state(seed=0):
    """60 unknown copies (six cards with a twin) over three 16-card hands and
    a 12-card kitty, with the feasible receivers and the marginals random."""
    rng = np.random.default_rng(seed)
    n_c = np.zeros(bs.N_CARDS, np.int64)
    n_c[:48] = 1
    n_c[:6] = 2
    sizes = np.array([16, 16, 16, 6])
    M = np.ones((bs.N_CARDS, bs.N_RECV), bool)
    M[n_c == 0] = False
    voids = rng.random((bs.N_CARDS, 3)) < 0.15
    M[:, :3] &= ~voids
    M[(M.sum(-1) == 0) & (n_c > 0), 0] = True
    P = np.where(M, rng.dirichlet(np.full(bs.N_RECV, 0.6), bs.N_CARDS), 0.0)
    return bs.project_sizes(P, n_c, sizes, M), n_c, M, sizes


@pytest.mark.parametrize("pool", [1, 4])
def test_faithful_draw_keeps_sizes_mask_and_completability_and_is_seeded(pool):
    Q, n_c, M, sizes = skewed_state()
    for seed in (9, 10):
        worlds = bs.sample_worlds_faithful(Q, n_c, M, sizes, 50, np.random.default_rng(seed),
                                           pool=pool)
        assert worlds.shape == (50, bs.N_CARDS, bs.N_RECV) and worlds.dtype == np.int16
        assert (worlds.sum(-1) == n_c[None]).all()
        assert (worlds.sum(1) == sizes[None]).all()
        assert not (worlds[:, ~M] > 0).any()
    a = bs.sample_worlds_faithful(Q, n_c, M, sizes, 50, np.random.default_rng(9))
    b = bs.sample_worlds_faithful(Q, n_c, M, sizes, 50, np.random.default_rng(9))
    c = bs.sample_worlds_faithful(Q, n_c, M, sizes, 50, np.random.default_rng(10))
    assert (a == b).all() and not (a == c).all()
    tight = M.copy()
    tight[:, 3] = False
    with pytest.raises(bs.BeliefSeqError, match="infeasible"):
        bs.sample_worlds_faithful(np.where(tight, Q, 0.0), n_c, tight, sizes, 4,
                                  np.random.default_rng(0))
    with pytest.raises(bs.BeliefSeqError, match="nonnegative"):
        bs.sample_worlds_faithful(np.where(M, -1.0, 0.0), n_c, M, sizes, 4,
                                  np.random.default_rng(0))
    with pytest.raises(bs.BeliefSeqError, match="pool"):
        bs.sample_worlds_faithful(Q, n_c, M, sizes, 4, np.random.default_rng(0), pool=0)
    empty = bs.sample_worlds_faithful(Q, np.zeros_like(n_c), M, np.zeros(4, np.int64), 3,
                                      np.random.default_rng(0))
    assert empty.shape == (3, bs.N_CARDS, bs.N_RECV) and not empty.any()


def _tv(Q, n_c, worlds):
    """Copy-weighted total variation between the projection and the worlds'
    mean receiver counts."""
    return float(np.abs(n_c[:, None] * Q - worlds.mean(0)).sum() / (2 * n_c.sum()))


def test_faithful_draw_tracks_the_projection_the_plain_draw_drifts_from():
    """Over 12 random states, 32 batches of 64 worlds each: the plain draw's
    mean receiver counts sit measurably off the projection (its forced tail
    and its sampling noise), the faithful draw's within a third of that."""
    plain, faithful = [], []
    for seed in range(12):
        Q, n_c, M, sizes = skewed_state(seed)
        rng_p, rng_f = np.random.default_rng(seed), np.random.default_rng(seed)
        plain.append(_tv(Q, n_c, np.concatenate([
            bs.sample_worlds(Q, n_c, M, sizes, 64, rng_p) for _ in range(32)]).astype(float)))
        faithful.append(_tv(Q, n_c, np.concatenate([
            bs.sample_worlds_faithful(Q, n_c, M, sizes, 64, rng_f)
            for _ in range(32)]).astype(float)))
    assert np.mean(faithful) < np.mean(plain) / 3


def test_faithful_draw_is_the_selection_of_its_plain_batches():
    """The worlds are plain-draw worlds from the same generator stream: the
    pool's batches drawn in turn, then the deterministic selection."""
    Q, n_c, M, sizes = skewed_state(3)
    got = bs.sample_worlds_faithful(Q, n_c, M, sizes, 16, np.random.default_rng(5), pool=3)
    rng = np.random.default_rng(5)
    pool = np.concatenate([bs.sample_worlds(Q, n_c, M, sizes, 16, rng) for _ in range(3)])
    assert np.array_equal(got, pool[bs.select_matching(pool, n_c[:, None] * Q, 16)])
    assert len(set(bs.select_matching(pool, n_c[:, None] * Q, 16).tolist())) == 16


def test_compiled_batches_give_the_python_worlds():
    from shengji.train import pv_native
    Q, n_c, M, sizes = skewed_state(4)
    python = bs.sample_worlds_faithful(Q, n_c, M, sizes, 32, np.random.default_rng(8))
    native = bs.sample_worlds_faithful(Q, n_c, M, sizes, 32, np.random.default_rng(8),
                                       draw=bn._native_plain_draw)
    assert np.array_equal(python, native)
    assert pv_native.belief_sample_worlds(Q, n_c, M, sizes, 4, np.random.default_rng(0)) is None \
        or pv_native._pv_fast is not None


def test_the_faithful_proposal_never_deals_a_forbidden_twin(package, monkeypatch):
    # Always exercise the slow-preparation path without letting host load censor legality.
    monkeypatch.setattr(bn, "PREP_SECONDS", 0.0)
    from test_world_history_draw import breaks_constraints, states
    model = bn.load_belief_numpy(package["path"], package["sha256"])
    checked = constrained = 0
    for rnd, seat in states(n_games=4):
        constraints = HL.draw_constraints(rnd, seat)
        propose = bn.BeliefProposal(model, rnd, seat, (), seed=3, batch=16, forbidden=constraints,
                                    faithful=True, prep_telemetry=True)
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
    with pytest.raises(bn.BeliefNumpyError, match="exclusive"):
        bn.BeliefProposal(model, rnd, seat, (), seed=3, batch=4, capacity=True, faithful=True)


# ------------------------------------------------------------------ the served draw

def belief_bot(package, seed=7, faithful=True):
    bot = served(seed=seed, world_history_legal=True, world_history_draw=True, belief_worlds=True,
                 belief_sha256=package["sha256"], belief_faithful=faithful)
    bot.belief_model = bn.load_belief_numpy(package["path"], package["sha256"])
    return bot


def test_served_faithful_draw_is_history_legal_seeded_and_recorded(package):
    _, now, seat = fixture()
    bot = belief_bot(package)
    worlds, _ = bot._worlds(copy.deepcopy(now), seat)
    stats = bot._last_sampling
    assert len(worlds) == W
    assert stats["belief_fallback"] == 0 and stats["belief_proposed"] >= W
    assert stats["belief_proposal"] == bn.PROPOSAL_FAITHFUL
    mem = Memory(now, seat, own_kitty=True)
    for hands, _buried in worlds:
        assert hands[seat] == sorted(now.hands[seat])
        for s in range(4):
            assert len(hands[s]) == len(now.hands[s])
            if s != seat:
                assert not any(now.ordering.eff_suit(c) in mem.voids[s] for c in hands[s])
        assert HL.history_legal(now, seat, hands)
    again, _ = belief_bot(package)._worlds(copy.deepcopy(now), seat)
    assert again == worlds
    plain, _ = belief_bot(package, faithful=False)._worlds(copy.deepcopy(now), seat)
    assert len(plain) == W and plain != worlds
    bot.decide_play(copy.deepcopy(now), seat)
    record = bot.last_decision_record
    assert BELIEF_KEYS <= set(record) and record["belief_fallback"] == 0
    assert record["belief_proposal"] == bn.PROPOSAL_FAITHFUL
    snap = copy.deepcopy(bot)
    assert snap.belief_model is bot.belief_model and snap.belief_faithful is True


def test_the_flag_reaches_the_proposal_factory(package, monkeypatch):
    """The served draw builds its proposal through ``_make_belief_proposal``:
    on, the factory receives ``faithful``; off, the call is unchanged."""
    _, now, seat = fixture()
    for faithful in (False, True):
        bot = belief_bot(package, faithful=faithful)
        seen = []
        real = bot._make_belief_proposal

        def factory(*args, real=real, **kwargs):
            seen.append(dict(kwargs))
            return real(*args, **kwargs)
        monkeypatch.setattr(bot, "_make_belief_proposal", factory)
        bot._worlds(copy.deepcopy(now), seat)
        assert len(seen) == 1 and bot._last_sampling["belief_fallback"] == 0
        assert seen[0].get("faithful", False) is faithful
        assert ("faithful" in seen[0]) is faithful


def test_faithful_draw_with_history_valid_fill_delivers_only_checked_worlds(package, monkeypatch):
    """The S167 treatment (``-bwf`` with ``-hvf``, proposal caps off): with the
    history budget exhausted the loop delivers copies of checked worlds, never
    an unchecked one; with no checked world the decision's draw falls back."""
    _, now, seat = fixture()
    bot = served(seed=7, world_history_legal=True, world_history_draw=True, belief_worlds=True,
                 belief_sha256=package["sha256"], belief_faithful=True, history_valid_fill=True)
    bot.belief_model = bn.load_belief_numpy(package["path"], package["sha256"])
    assert HL.follow_events(now, seat)
    real = HL.first_violation
    calls = Counter()

    def one_in_sixteen(events, hands, ordering):
        calls["n"] += 1
        return 0 if calls["n"] % 16 else real(events, hands, ordering)
    monkeypatch.setattr(HL, "first_violation", one_in_sixteen)
    worlds, _ = bot._worlds(copy.deepcopy(now), seat)
    stats = bot._last_sampling
    assert len(worlds) == W and stats["belief_fallback"] == 0
    assert stats["history_unchecked_worlds"] == stats["history_fill_worlds"] == 0
    assert stats["history_valid_worlds"] + stats["history_resampled_worlds"] == W
    assert stats["history_valid_worlds"] >= 1 and stats["history_resampled_worlds"] >= 1
    monkeypatch.setattr(HL, "first_violation", real)
    assert all(HL.history_legal(now, seat, hands) for hands, _ in worlds)
    monkeypatch.setattr(HL, "first_violation", lambda events, hands, ordering: 0)
    with pytest.raises(ValueError, match="no validated worlds"):
        bot._worlds(copy.deepcopy(now), seat)


def test_any_error_falls_back_to_the_history_legal_draw(package, monkeypatch):
    _, now, seat = fixture()
    bot = belief_bot(package)
    monkeypatch.setattr(bs, "sample_worlds_faithful",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    worlds, _ = bot._worlds(copy.deepcopy(now), seat)
    assert len(worlds) == W
    assert bot._last_sampling["belief_fallback"] == 1
    assert bot._last_sampling["belief_error"] == "RuntimeError"
    assert all(HL.history_legal(now, seat, hands) for hands, _ in worlds)


def test_the_bury_belief_worlds_use_the_faithful_draw(monkeypatch):
    """The bury's belief worlds come from the same proposal: the flag reaches it."""
    import random
    from shengji.ai.heuristic import HeuristicBot
    from shengji.engine.game import Game
    from shengji.train import bury_wide_value as bwv
    h = HeuristicBot()
    rnd = Game(random.Random(4)).start_round()
    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        cards = h.decide_declare(rnd, seat)
        if cards:
            rnd.declare(seat, cards)
    rnd.finalize_declare()
    incumbent = h.decide_bury(rnd, rnd.banker)
    seen = []

    class Stop(Exception):
        pass

    def capture(*args, **kwargs):
        seen.append(kwargs)
        raise Stop
    monkeypatch.setattr(bn, "BeliefProposal", capture)
    for faithful in (False, True):
        bot = type("Bot", (), {"belief_model": object(), "seed": 3, "belief_capacity": False,
                               "belief_faithful": faithful})()
        with pytest.raises(Stop):
            bwv.belief_bury_worlds(bot, None, rnd, rnd.banker, incumbent, 4)
    assert [k.get("faithful", False) for k in seen] == [False, True]
    assert "faithful" not in seen[0]


# ------------------------------------------------------------------ release 55

def test_release55_name_with_the_flag(monkeypatch):
    """fly.toml as served plus the flag: the play name gains ``-bwf`` after
    ``-bw`` and nothing else moves but the two digests."""
    from shengji.ai import cwv_policy
    from shengji.train import unified_serving as serving
    from release_fixtures import (PRIOR_SHA, PRIOR_VOLUME_PATH, VALUE_SHA, VALUE_VOLUME_PATH, release_env, RELEASE55,
                                  RT4_BELIEF_SHA, RT4_BELIEF_VOLUME_PATH)
    by_path = {VALUE_VOLUME_PATH: VALUE_SHA, PRIOR_VOLUME_PATH: PRIOR_SHA,
               RT4_BELIEF_VOLUME_PATH: RT4_BELIEF_SHA}
    monkeypatch.setattr(cwv_policy, "checkpoint_id", lambda path: by_path[str(path)][:8])
    monkeypatch.setattr(pv, "file_sha256", lambda path: by_path[str(path)])
    env = release_env(55)
    for value, want_on in (("0", False), ("1", True)):
        flagged = {**env, FLAG: value}
        entry, = pv.singleton_registry_entries(**pv.pv_env_recipe(flagged))
        path, sha = serving.unified_env(flagged)
        name = serving.unified_name(entry, sha, fast=serving.unified_fast(flagged))
        if not want_on:
            assert name == RELEASE55
            continue
        assert "-whd-wht-bw-bwf-tb-" in name
        old, new = RELEASE55.split("-"), name.split("-")
        # the token, then the play recipe digest and the bury identity digest
        added = [t for t in new if t not in old]
        assert added[0] == "bwf" and len(added) == 3
        assert len([t for t in old if t not in new]) == 2


def _single_refusal_position():
    from random import Random
    from shengji.ai.refusal import observe_refusal
    from shengji.engine.game import Game

    rnd = Game(Random(2731001268)).start_round()
    while rnd.phase == "deal":
        rnd.deal_next()
    rnd.declare(2, ["LJ", "LJ"])
    rnd.finalize_declare()
    rnd.bury(2, ["C8", "D3", "D4", "D5", "H4", "H5", "S4", "S5"])
    tricks = (
        "S2,S2 C2,D2 H2,H8 D2,H2",
        "LJ,LJ BJ,C3 C5,H9 BJ,S9",
        "C10,C10 C7,CQ C8,C9 CA,CA",
        "DA,DQ,DQ D6,D9,DA D10,D3,D9 D7,D7,D8",
        "DK D10 H10 D6",
        "H3,H3 HA,HA H4,H7 HJ,HQ",
        "S9 SK S3 D5",
        "HK DJ H5 HJ",
        "H9 CJ HK H10",
        "H6,H7,HQ C2 H6 S5",
        "CK C5 C6 C4",
        "CJ CK C4 C3",
        "SA S4 D8 S7",
        "S8,S8 SJ,SJ C6,DJ S10,S10",
        "SK D4 S6 S6",
        "S3 C9 SQ SQ",
        "DK S7",
    )
    refusal = None
    for index, trick in enumerate(tricks):
        for move, cards in enumerate(trick.split()):
            rnd.play(rnd.turn, cards.split(","))
            if index == 9 and move == 0:
                refusal = observe_refusal(rnd)
    assert rnd.turn == 0 and len(rnd.history) == 16
    assert refusal is not None and refusal.forced == ("H6",)
    return rnd, refusal


def test_faithful_valid_fill_conditions_unique_refusal_witness(monkeypatch):
    from shengji.ai.refusal import refusal_consistent
    from shengji.rl.encode import CARD_INDEX

    rnd, refusal = _single_refusal_position()
    seat = rnd.turn
    h8 = CARD_INDEX["H8"]

    class KittyBiasedBelief:
        def marginals(self, inp):
            # The model strongly favors burying the only remaining card that
            # could have forced the throw, though the receiver mask allows it.
            receiver_mass = inp["M"].astype(float)
            receiver_mass[h8] = [0.0, 0.0, 0.0, 1.0]
            return receiver_mass

    model = KittyBiasedBelief()
    seed = 2104506048815957486
    bot = served(worlds=64, world_history_legal=True, world_history_draw=True, belief_worlds=True,
                 belief_sha256="a" * 64, belief_faithful=True, history_valid_fill=True)
    bot.belief_model = model
    monkeypatch.setattr(bot.sampler.rng, "getrandbits", lambda bits: seed)

    unconditioned = bn.BeliefProposal(model, rnd, seat, [refusal], seed=seed, batch=64, faithful=True,
                                     forbidden=HL.draw_constraints(rnd, seat))
    assert unconditioned.M[h8].tolist() == [False, False, True, True]
    with pytest.raises(ValueError, match="no validated worlds"):
        HL.sample_worlds_history_legal(bot.sampler, rnd, seat, 64, [refusal],
                                       mem=Memory(rnd, seat), propose=unconditioned, valid_fill=True)

    worlds, attempts, stats = bot._belief_worlds(rnd, seat, Memory(rnd, seat), [refusal], None)
    assert len(worlds) == 64 and attempts <= 512
    assert stats["belief_fallback"] == stats["history_fill_worlds"] == stats["history_unchecked_worlds"] == 0
    assert all("H8" in hands[3] and "H8" not in buried for hands, buried in worlds)
    assert all(refusal_consistent(rnd, hands, refusal) and HL.history_legal(rnd, seat, hands)
               for hands, _ in worlds)


@pytest.mark.parametrize("alternative", ["played", "held", "pinned", "other_card", "second_copy", "pair"])
def test_unique_refusal_witness_does_not_overconstrain(alternative, monkeypatch):
    from shengji.ai import refusal as public_refusal
    from shengji.rl.encode import CARD_INDEX

    rnd, refusal = _single_refusal_position()
    table = bn.decision_inputs(rnd, rnd.turn, [refusal])
    mask = table["M"].copy()
    h8, h9 = CARD_INDEX["H8"], CARD_INDEX["H9"]
    if alternative == "played":
        real_plays_since = public_refusal.plays_since
        def with_witness(*args):
            played = real_plays_since(*args)
            played[3]["H9"] += 1
            return played
        monkeypatch.setattr(public_refusal, "plays_since", with_witness)
    elif alternative == "held":
        rnd.hands[rnd.turn].append("H9")
    elif alternative == "pinned":
        table["K"][h9, 2] = 1
    elif alternative == "other_card":
        table["n_c"][h9] = 1
        mask[h9, 2] = True
    elif alternative == "second_copy":
        table["n_c"][h8] = 2
    else:
        refusal = replace(refusal, attempted=("H6", "H7", "H7"))

    original = mask.copy()
    bn._condition_single_refusals(table, mask, rnd, rnd.turn, [refusal])
    np.testing.assert_array_equal(mask, original)


def _accepted_throw_position():
    from random import Random
    from shengji.engine.game import Game

    rnd = Game(Random(2732000818)).start_round()
    while rnd.phase == "deal":
        rnd.deal_next()
    rnd.declare(1, ["S2", "S2"])
    rnd.finalize_declare()
    rnd.bury(1, "C6 D4 D9 D9 DK H4 H8 HJ".split())
    for play in ("CA CA CJ CJ CK", "C10 C4 C9 CK H7", "C4 C7 CQ H10 HK",
                 "C10 C3 C3 C6 C7", "C2", "S10", "S4", "S6", "BJ H2 S2 S2"):
        rnd.play(rnd.turn, play.split())
    assert rnd.turn == 2
    return rnd


def test_accepted_throw_conditions_higher_singles_and_played_pair_twins(monkeypatch):
    from shengji.rl.encode import CARD_INDEX

    rnd = _accepted_throw_position()
    seat = rnd.turn
    mask = np.ones((54, 4), dtype=bool)
    bn._condition_accepted_throws(mask, rnd, seat)
    for code in ("BJ", "LJ", "S2", "CA"):
        assert mask[CARD_INDEX[code]].tolist() == [False, False, True, True]
    for code in ("H2", "CK", "SA"):
        assert mask[CARD_INDEX[code]].all()
    assert mask[CARD_INDEX["CQ"]].tolist() == [False, True, True, True]

    class BiasedBelief:
        def marginals(self, inp):
            mass = inp["M"].astype(float)
            mass[CARD_INDEX["BJ"], :2] *= 10000
            mass[CARD_INDEX["LJ"], :2] *= 10000
            return mass

    bot = served(worlds=64, world_history_legal=True, world_history_draw=True, world_history_throws=True,
                 belief_worlds=True, belief_sha256="a" * 64, belief_faithful=True, history_valid_fill=True)
    bot.belief_model = BiasedBelief()
    monkeypatch.setattr(bot.sampler.rng, "getrandbits", lambda bits: 7134228874237693059)
    worlds, _, stats = bot._belief_worlds(rnd, seat, Memory(rnd, seat), [], None)
    assert len(worlds) == 64 and stats["belief_fallback"] == 0
    assert stats["history_valid_worlds"] == 64
    events = HL.throw_events(rnd)
    assert all(HL.first_throw_violation(events, hands, rnd.ordering) is None
               and HL.history_legal(rnd, seat, hands) for hands, _ in worlds)


def test_accepted_pair_conditions_the_played_twin_in_the_belief_draw(monkeypatch):
    from r50_flag_positions import replay
    from shengji.rl.encode import CARD_INDEX

    rnd = replay("ADKY3", 11, 2)
    seat = rnd.turn
    events = HL.throw_events(rnd)
    event, = events
    assert event.seat == 2 and event.cards == ("D7", "D7", "DA")
    assert event.later[3].count("D9") == 1
    assert HL.first_throw_violation(events, rnd.hands, rnd.ordering) is None

    invalid = [list(hand) for hand in rnd.hands]
    left, right = invalid[2].index("D9"), invalid[3].index("H5")
    invalid[2][left], invalid[3][right] = invalid[3][right], invalid[2][left]
    assert HL.first_throw_violation(events, invalid, rnd.ordering) == 0

    d9, dk = CARD_INDEX["D9"], CARD_INDEX["DK"]

    class BiasedBelief:
        def marginals(self, inp):
            mass = inp["M"].astype(float)
            mass[d9, 2] *= 10000
            return mass

    model = BiasedBelief()
    seed = 7562344
    unconstrained = bn.BeliefProposal(model, rnd, seat, seed=seed, batch=64, faithful=True)
    assert unconstrained.M[d9, 2]
    conditioned = bn.BeliefProposal(model, rnd, seat, seed=seed, batch=64, faithful=True,
                                    condition_accepted_throws=True)
    assert conditioned.M[d9].tolist() == [True, True, False, False]
    np.testing.assert_array_equal(conditioned.M[dk], unconstrained.M[dk])
    assert any("D9" in unconstrained(rnd, seat, None)[0][3] for _ in range(64))
    assert all("D9" not in conditioned(rnd, seat, None)[0][3] for _ in range(64))

    bot = served(worlds=64, world_history_legal=True, world_history_draw=True, world_history_throws=True,
                 belief_worlds=True, belief_sha256="a" * 64, belief_faithful=True, history_valid_fill=True)
    bot.belief_model = model
    monkeypatch.setattr(bot.sampler.rng, "getrandbits", lambda bits: seed)
    worlds, _, stats = bot._belief_worlds(rnd, seat, Memory(rnd, seat), [], None)
    assert len(worlds) == stats["history_valid_worlds"] == 64
    assert stats["belief_fallback"] == 0
    assert all(HL.first_throw_violation(events, hands, rnd.ordering) is None for hands, _ in worlds)


def test_accepted_pair_condition_keeps_the_kitty_and_the_thrower_eligible():
    from r50_flag_positions import replay
    from shengji.rl.encode import CARD_INDEX

    rnd = replay("SDUS2", 4, 3)
    seat = rnd.turn
    event, = HL.throw_events(rnd)
    assert event.seat == 2 and event.cards == ("SA", "SQ", "SQ")
    assert event.later[0].count("SK") == 1
    assert HL.first_throw_violation([event], rnd.hands, rnd.ordering) is None
    mask = bn.decision_inputs(rnd, seat)["M"].copy()
    sk = CARD_INDEX["SK"]
    assert mask[sk].all()
    bn._condition_accepted_throws(mask, rnd, seat)
    assert mask[sk].tolist() == [True, True, False, True]


def test_accepted_tractor_excludes_only_a_twin_completing_a_beating_run():
    from types import SimpleNamespace
    from shengji.engine.cards import Ordering
    from shengji.engine.round import Trick, TrickPlay
    from shengji.rl.encode import CARD_INDEX

    lead = "D3 D3 D4 D4 DA".split()
    plays = [TrickPlay(0, lead), TrickPlay(1, "D8 D8 D9 D5 D6".split())]
    rnd = SimpleNamespace(ordering=Ordering("S", "2"), history=[], trick=Trick(0, plays))
    event, = HL.throw_events(rnd)
    mask = np.ones((54, 4), dtype=bool)
    bn._condition_accepted_throws(mask, rnd, 2)
    for twin, forbidden in (("D9", True), ("D5", False), ("D6", False)):
        hands = [[], [twin], [], []]
        assert (HL.first_throw_violation([event], hands, rnd.ordering) == 0) == forbidden
        assert mask[CARD_INDEX[twin]].tolist() == [True, True, not forbidden, True]
