"""The ``lgf`` finish's compact reply listings, and the lead branch reuse.

The greedy finish's reply listings are held as int8 card indices for one ply
(`pv_tree_search.CompactReplies`) and each scoring matrix is rebuilt at its
product (`LazyScoring`).  Witnesses: (a) the compact listing reads as
`legal_replies`' listing, its matrix is the same bytes and its products the
same floats, on a capped 4000-follow listing, other follows and leads; the ply
keeps one materialized matrix; (b) package-free paired bots over seeded rounds
with release 46's rules plus ``lgf`` and an evaluator the prefix encoder does
not take: the bot is its reference paths' one decision for decision (cards,
record, sampler state, the finish's counters), and so is the harness bot's
finish; (c) on the hash-pinned release-55 packages, reusing equal lead branches
keeps every price and fallback.  Package tests fail, never skip, under
``SHENGJI_REQUIRE_PV_PACKAGE=1``.  The served package bot against its reference
paths is `test_pv_native_release48`.
"""
import copy
import hashlib
from contextlib import nullcontext
from itertools import islice

import numpy as np
import pytest

from shengji import releases
from shengji.ai.heuristic import HeuristicBot
from shengji.train import pv_tree_search as tree
from shengji.train.policy_value_search import PolicyValueBot
from test_pv_admission_rules import predict
from test_pv_doomed_throw_reselect import HashNoiseEvaluator, throw_loving_scores
from test_pv_leaf_greedy_finish import LEAF_KEYS, R46_RULES, leaf_bot
from test_pv_search_serving import _play_state
from pv_lead_fixtures import _fresh_round
from reference_paths import reference_paths
from release_fixtures import RELEASE55, RT4_BELIEF_SHA, RT4_SHA, r53_local_env, r53_served_bot
from release_fixtures import release50_packages, release55_pair  # noqa: F401
from test_unified_serving import served_functions  # noqa: F401

#: a heuristic-played round whose first trick has a capped (4000) follow listing
CAPPED_SEED = 707_014


class _Cap:
    cap = 4000


def _comparable(record):
    return {k: v for k, v in record.items() if not k.endswith("seconds") and not k.endswith("_ms")}


def _listing_states(seed):
    """Every (state, seat to act) of a heuristic-played round."""
    rnd = _fresh_round(seed)
    helper = HeuristicBot()
    while rnd.phase == "play":
        yield copy.deepcopy(rnd), rnd.turn
        rnd.play(rnd.turn, helper.decide_play(rnd, rnd.turn))


# --------------------------------------------- (a) the compact listing

def test_the_compact_listing_is_legal_replies_byte_for_byte():
    rng = np.random.default_rng(7)
    sizes, leads = [], 0
    for seed in (CAPPED_SEED, 707_001):
        for rnd, seat in _listing_states(seed):
            legal, dense = tree.legal_replies(_Cap, rnd, seat, None)
            slot = tree._DenseSlot()
            cache = {}
            compact, lazy = tree.legal_replies_compact(_Cap, rnd, seat, cache, slot)
            assert tree.legal_replies_compact(_Cap, rnd, seat, cache, slot)[0] is compact
            if dense is None:
                assert lazy is None and compact == legal and len(legal) == 1
                continue
            assert len(compact) == len(legal)
            assert [compact[i] for i in range(len(compact))] == legal
            rebuilt = compact.multiplicity()
            assert rebuilt.dtype == dense.dtype and rebuilt.tobytes() == dense.tobytes()
            row = rng.normal(size=dense.shape[1])
            assert (lazy @ row).tobytes() == (dense @ row).tobytes()
            sizes.append(len(legal))
            leads += not rnd.trick.plays
    assert max(sizes) == 4000 and leads > 0


def test_the_ply_keeps_one_materialized_matrix():
    rnd, seat = next((r, s) for r, s in _listing_states(CAPPED_SEED) if r.trick.plays
                     and len(tree.legal_replies(_Cap, r, s, None)[0]) == 4000)
    other, other_seat = next((r, s) for r, s in _listing_states(707_001) if r.trick.plays
                             and len(tree.legal_replies(_Cap, r, s, None)[0]) > 1)
    slot = tree._DenseSlot()
    _, big = tree.legal_replies_compact(_Cap, rnd, seat, {}, slot)
    _, small = tree.legal_replies_compact(_Cap, other, other_seat, {}, slot)
    row = np.ones(54)
    big @ row
    held = slot.dense
    assert slot.owner is big and held.shape == (4000, 54)
    big @ row
    assert slot.dense is held                       # the same key reuses it
    small @ row
    assert slot.owner is small and slot.dense.shape[0] < 4000
    # the compact form is a small fraction of the listing it replaces
    compact, _ = tree.legal_replies_compact(_Cap, rnd, seat, {}, tree._DenseSlot())
    assert compact.cards.nbytes + compact.offsets.nbytes < held.nbytes // 20


# ---------------------------------- (b) package-free paired seeded rounds

def test_the_lgf_bot_is_its_reference_over_seeded_rounds(monkeypatch):
    evaluator = HashNoiseEvaluator()
    decisions = applied = capped = 0
    for seed in (CAPPED_SEED, 707_001):
        rnd = _fresh_round(seed)
        plain = [leaf_bot(evaluator, worlds=8, seed=100 + s, **R46_RULES) for s in range(4)]
        fast = [leaf_bot(evaluator, worlds=8, seed=100 + s, **R46_RULES) for s in range(4)]
        for bot in plain + fast:
            bot.scores = throw_loving_scores
        while rnd.phase == "play":
            seat = rnd.turn
            capped += bool(rnd.trick.plays) and sum(1 for _ in islice(tree.iter_follow_actions(
                list(rnd.hands[seat]), rnd.trick.plays[0].cards, rnd.ordering), 4000)) == 4000
            with reference_paths(monkeypatch):
                a = plain[seat].decide_play(copy.deepcopy(rnd), seat)
            b = fast[seat].decide_play(copy.deepcopy(rnd), seat)
            ra, rb = plain[seat].last_decision_record, fast[seat].last_decision_record
            assert a == b and _comparable(ra) == _comparable(rb), (seed, len(rnd.history))
            assert LEAF_KEYS <= set(rb)
            assert plain[seat].sampler.rng.getstate() == fast[seat].sampler.rng.getstate()
            assert plain[seat]._leaf_greedy["stats"] == fast[seat]._leaf_greedy["stats"]
            decisions += 1
            applied += bool(ra["leaf_greedy_finish_applied"])
            rnd.play(seat, a)
    print(f"\nlgfs parity: decisions={decisions} applied={applied} capped_follows={capped}")
    assert decisions >= 80 and applied > 20 and capped > 0


def test_the_harness_bots_finish_is_its_reference(monkeypatch):
    rnd = _fresh_round(CAPPED_SEED)
    seat = rnd.turn
    world = ([list(h) for h in rnd.hands], list(rnd.buried))
    actions = [sorted(HeuristicBot().decide_play(copy.deepcopy(rnd), seat))]
    out = []
    for paths in (reference_paths(monkeypatch), nullcontext()):
        bot = PolicyValueBot(predict, evaluator=HashNoiseEvaluator(), worlds=2, cap=4000,
                             seed=17, leaf_greedy_finish=True)
        with paths:
            bot._greedy_prefill(rnd, seat, actions, [world])
        leaf = bot._leaf_greedy["cache"][(tuple(actions[0]), 0)]
        out.append(([[(p.seat, list(p.cards)) for p in t.plays] for t in leaf.history],
                    bot._leaf_greedy["stats"]))
    assert out[0] == out[1] and out[0][1]["tree_reply_plays"] > 0


def test_greedy_lead_branch_reuse_needs_fast_unified():
    from shengji.train import unified_serving as unified
    from shengji.train.pv_search_policy import PVSearchPolicyError

    flag = unified.LEAD_BRANCH_REUSE_KEY
    env = releases.load(55)["env"]
    with pytest.raises(PVSearchPolicyError, match="must be 0 or 1"):
        unified.unified_registry_entries(environ={**env, flag: "yes"})
    for incompatible in ({}, {**env, unified.FAST_KEY: "0"}):
        with pytest.raises(PVSearchPolicyError, match="needs a unified package"):
            unified.unified_registry_entries(environ={**incompatible, flag: "1"})


@pytest.mark.parametrize("case", ["lead", "follow", "earlier", "greedy-deadline", "play-budget"])
def test_greedy_lead_branch_reuse_preserves_r55_prices_and_fallbacks(
        case, release50_packages, release55_pair, monkeypatch, served_functions):
    from types import SimpleNamespace
    import numpy as np

    from shengji.ai import belief_numpy as bn
    from shengji.ai.heuristic import HeuristicBot
    from shengji.engine import fast
    from shengji.eval.served_config import apply_overrides, registry_name
    from shengji.train import policy_value_search as pvs, pv_search_policy as pv, unified_slots
    from shengji.train.unified_serving import LEAD_BRANCH_REUSE_KEY

    monkeypatch.setattr(bn, "PREP_SECONDS", 60.0)
    env = releases.load(55)["env"]
    base = r53_local_env(release50_packages, release55_pair, env)
    assert registry_name({**base, LEAD_BRANCH_REUSE_KEY: "0"}) == RELEASE55
    variant = apply_overrides(env, ["lgfr"])
    variant["SHENGJI_BOT"] = registry_name(r53_local_env(release50_packages, release55_pair, variant))
    assert variant["SHENGJI_BOT"] == RELEASE55 + "-lgfr"
    rnd = _play_state(2)
    heuristic = HeuristicBot()
    tricks = 12 if case == "earlier" else 13
    while len(rnd.history) < tricks:
        rnd.play(rnd.turn, heuristic.decide_play(rnd, rnd.turn))
    if case == "follow":
        rnd.play(rnd.turn, heuristic.decide_play(rnd, rnd.turn))

    def decide(recipe, reuse):
        name, bot = r53_served_bot(release50_packages, release55_pair, monkeypatch, env=recipe, seed=0)
        assert name == bot.policy_name == recipe["SHENGJI_BOT"]
        assert bot.leaf_greedy_branch_reuse is reuse
        assert ("leaf_greedy_branch_reuse" in vars(bot)) is reuse
        assert bot.unified_sha256 == RT4_SHA and bot.model_ids("play")["belief"] == RT4_BELIEF_SHA[:8]
        assert bot.serving_budget_seconds == 3 and bot.leaf_greedy_deadline_ms == 2000
        finish, score = bot._greedy_finish, bot._score_leaves
        counts, matrix, worlds_seen, model_batches = [], [], [], []
        finished_leaves = {}
        child_counts = {"requested": 0, "built": 0}

        def witness(clones, target, gate, stats, prefix=None, guard=None):
            assert gate is not None and guard is not None
            counts.append(len(clones))
            if case in ("greedy-deadline", "play-budget"):
                with monkeypatch.context() as clock:
                    clock.setattr(pvs.time, "perf_counter", lambda: bot._leaf_greedy_deadline_at + 2)
                    if case == "play-budget":
                        gate()
                    return finish(clones, target, gate, stats, prefix, guard)
            return finish(clones, target, gate, stats, prefix, guard)

        def capture(root, seat, actions, worlds, check_budget=None, capture=None, leaf=None):
            assert capture is None
            values = np.full((len(worlds), len(actions)), np.nan)
            matrix.append(values)
            worlds_seen.append(tuple((tuple(map(tuple, hands)), tuple(kitty)) for hands, kitty in worlds))
            if case == "lead":
                for key, position in bot._leaf_greedy["cache"].items():
                    assert len(position.history) == len(root.history) + 1
                    assert position.trick is None or not position.trick.plays
                    trick = position.history[-1]
                    finished_leaves[key] = (
                        position.phase, position.turn, position.attacker_points,
                        tuple(map(tuple, position.hands)), tuple(position.buried),
                        trick.leader, trick.winner, trick.points,
                        tuple((play.seat, tuple(play.cards)) for play in trick.plays),
                        position.notice, position.message,
                    )
            return score(root, seat, actions, worlds, check_budget, values, leaf)

        def traced_model(method, name):
            def call(fused, planes, scalars):
                model_batches.append((
                    name, planes.shape, planes.dtype, hashlib.sha256(planes.tobytes()).digest(),
                    scalars.shape, scalars.dtype, hashlib.sha256(scalars.tobytes()).digest(),
                ))
                return method(fused, planes, scalars)
            return call

        memo_children = unified_slots._memo_reply_children

        def traced_children(build, aliases):
            def counted_build(*args):
                child_counts["built"] += 1
                return build(*args)

            cached = memo_children(counted_build, aliases)

            def request(*args):
                child_counts["requested"] += 1
                return cached(*args)

            return request

        bot._greedy_finish = witness
        bot._score_leaves = capture
        rng = bot.sampler.rng.getstate()
        root = copy.deepcopy(rnd)
        with monkeypatch.context() as trace:
            if case == "lead":
                model = bot.unified_value_model
                for method in ("leaf_value_probs_fused", "leaf_reply_logits_fused"):
                    trace.setattr(model, method, traced_model(getattr(model, method), method))
                trace.setattr(unified_slots, "_memo_reply_children", traced_children)
            move = bot.decide_play(root, root.turn)
        record = bot.last_decision_record
        if case == "play-budget":
            assert record["schema"] == pv.FALLBACK_SCHEMA and record["reason"] == "budget"
            assert not record["work_complete"] and not matrix
            assert bot.sampler.rng.getstate() == rng
        else:
            assert record["schema"] == pv.RECORD_SCHEMA and record["work_complete"]
            assert len(matrix) == 1 and np.isfinite(matrix[0]).all()
        assert len(counts) == 1
        root.play(root.turn, move)
        return SimpleNamespace(move=move, trick=root.trick, record=record, branches=counts[0],
                               matrix=matrix, worlds=worlds_seen, leaves=finished_leaves,
                               rng=bot.sampler.rng.getstate(), model_batches=model_batches,
                               child_counts=child_counts)

    off = decide(env, False)
    on = decide(variant, True)
    assert (on.move, on.trick, on.rng, on.worlds) == (off.move, off.trick, off.rng, off.worlds)
    assert on.branches == off.branches
    if case == "play-budget":
        return
    cuts = {arm: run.record["leaf_greedy_deadline_cut_leaves"]
            for arm, run in (("off", off), ("on", on))}
    for field in ("admitted", "admitted_indices", "selected_index", "played",
                  "value_evaluations", "model_ids", "worlds"):
        assert on.record[field] == off.record[field], cuts
    fired = case == "greedy-deadline"
    assert cuts == {"off": 512 if fired else 0, "on": 512 if fired else 0}
    assert on.record["leaf_greedy_deadline_fired"] is off.record["leaf_greedy_deadline_fired"] is fired
    if case == "lead":
        expected = {(tuple(action), world) for action in off.record["admitted"] for world in range(64)}
        assert len(expected) == on.branches == 512
        assert on.leaves.keys() == off.leaves.keys() == expected, cuts
        changed = [key for key in sorted(expected) if on.leaves[key] != off.leaves[key]]
        assert not changed, f"{len(changed)} changed rollout states, first {changed[:5]}, cuts {cuts}"
        assert on.model_batches and on.model_batches == off.model_batches
        assert off.child_counts == {"requested": 0, "built": 0}
        if fast.is_active():
            assert on.child_counts["requested"] > on.child_counts["built"] > 0
        else:
            assert on.child_counts == off.child_counts
    differing = np.argwhere(on.matrix[0] != off.matrix[0])
    np.testing.assert_array_equal(on.matrix[0], off.matrix[0],
                                  err_msg=f"first world/action differences {differing[:5].tolist()}, cuts {cuts}")
    np.testing.assert_array_equal(on.record["value_means"], off.record["value_means"],
                                  err_msg=f"greedy deadline cuts {cuts}")
