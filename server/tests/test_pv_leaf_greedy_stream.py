"""The ``lgf`` memory switch (``SHENGJI_PV_LEAF_GREEDY_STREAM=1``, a latency
switch: no name, payload or digest) and the prefix-encoded reply valuations
(``SHENGJI_PV_ENCODE_PREFIX_CACHE=1`` with ``lgf``).

The greedy finish's reply listings are held as int8 card indices for one ply
(`pv_tree_search.CompactReplies`) and each scoring matrix is rebuilt at its
product (`LazyScoring`).  Witnesses: (a) the compact listing reads as
`legal_replies`' listing, its matrix is the same bytes and its products the
same floats, on a capped 4000-follow listing, other follows and leads; the ply
keeps one materialized matrix; (b) package-free paired bots over seeded rounds
with release 46's rules plus ``lgf``: the switched bot is the plain one
decision for decision (cards, record, sampler state, the finish's counters);
(c) the switch's plumbing: off by default, ``0``/``1`` only, instance state of
an ON bot only, no name change; (d) on the hash-pinned production and belief
packages, the served bot with ``dtrx``, ``lgf`` and ``lgfx`` decides exactly as
without the switch, alone or with the prefix encoding (cards, record, sampler
state and the value evaluator's counters), on one decision per trick of two
seeded rounds.  Package tests fail, never skip, under ``SHENGJI_REQUIRE_PV_PACKAGE=1``.
"""
import copy
import hashlib
from itertools import islice

import numpy as np
import pytest

from shengji import releases
from shengji.ai.heuristic import HeuristicBot
from shengji.train import pv_search_policy as pv
from shengji.train import pv_tree_search as tree
from shengji.train.policy_value_search import PolicyValueBot
from test_encoder_round_compat import pinned_production_package  # noqa: F401
from test_pv_admission_rules import names, predict, production_package  # noqa: F401
from test_pv_doomed_throw_reselect import HashNoiseEvaluator, throw_loving_scores
from test_pv_leaf_greedy_finish import LEAF_KEYS, LGF_ENV, R46_RULES, leaf_bot
from test_pv_search_serving import _play_state
from test_pv_small_joker_lead import _fresh_round
from release_fixtures import PACKAGE_SHA, RELEASE55, RT4_BELIEF_SHA, RT4_SHA, r53_local_env, r53_served_bot, release_env
from release_fixtures import pinned_belief_package, release50_packages, release55_pair  # noqa: F401
from test_unified_serving import served_functions  # noqa: F401

STREAM = "SHENGJI_PV_LEAF_GREEDY_STREAM"
PREFIX = "SHENGJI_PV_ENCODE_PREFIX_CACHE"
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

def _stream(bot):
    bot.leaf_greedy_stream = True
    return bot


def test_the_switched_bot_is_the_plain_lgf_bot_over_seeded_rounds():
    evaluator = HashNoiseEvaluator()
    decisions = applied = capped = 0
    for seed in (CAPPED_SEED, 707_001):
        rnd = _fresh_round(seed)
        plain = [leaf_bot(evaluator, worlds=8, seed=100 + s, **R46_RULES) for s in range(4)]
        switched = [_stream(leaf_bot(evaluator, worlds=8, seed=100 + s, **R46_RULES))
                    for s in range(4)]
        for bot in plain + switched:
            bot.scores = throw_loving_scores
        while rnd.phase == "play":
            seat = rnd.turn
            capped += bool(rnd.trick.plays) and sum(1 for _ in islice(tree.iter_follow_actions(
                list(rnd.hands[seat]), rnd.trick.plays[0].cards, rnd.ordering), 4000)) == 4000
            a = plain[seat].decide_play(copy.deepcopy(rnd), seat)
            b = switched[seat].decide_play(copy.deepcopy(rnd), seat)
            ra, rb = plain[seat].last_decision_record, switched[seat].last_decision_record
            assert a == b and _comparable(ra) == _comparable(rb), (seed, len(rnd.history))
            assert LEAF_KEYS <= set(rb)
            assert plain[seat].sampler.rng.getstate() == switched[seat].sampler.rng.getstate()
            assert plain[seat]._leaf_greedy["stats"] == switched[seat]._leaf_greedy["stats"]
            decisions += 1
            applied += bool(ra["leaf_greedy_finish_applied"])
            rnd.play(seat, a)
    print(f"\nlgfs parity: decisions={decisions} applied={applied} capped_follows={capped}")
    assert decisions >= 80 and applied > 20 and capped > 0


def test_the_harness_bot_reads_the_switch_too():
    rnd = _fresh_round(CAPPED_SEED)
    seat = rnd.turn
    world = ([list(h) for h in rnd.hands], list(rnd.buried))
    actions = [sorted(HeuristicBot().decide_play(copy.deepcopy(rnd), seat))]
    out = []
    for stream in (False, True):
        bot = PolicyValueBot(predict, evaluator=HashNoiseEvaluator(), worlds=2, cap=4000,
                             seed=17, leaf_greedy_finish=True)
        if stream:
            bot.leaf_greedy_stream = True
        bot._greedy_prefill(rnd, seat, actions, [world])
        leaf = bot._leaf_greedy["cache"][(tuple(actions[0]), 0)]
        out.append(([[(p.seat, list(p.cards)) for p in t.plays] for t in leaf.history],
                    bot._leaf_greedy["stats"]))
    assert out[0] == out[1] and out[0][1]["tree_reply_plays"] > 0


# --------------------------------------------------- (c) the switch itself

def test_the_switch_is_off_by_default_and_enters_no_name(production_package):  # noqa: F811
    assert PolicyValueBot.leaf_greedy_stream is False
    assert pv.LATENCY_SWITCH_ENV["leaf_greedy_stream"] == STREAM
    assert pv.latency_switches({})["leaf_greedy_stream"] is False
    assert pv.latency_switches({STREAM: "1"})["leaf_greedy_stream"] is True
    assert pv.latency_switches({STREAM: ""})["leaf_greedy_stream"] is False
    for bad in ("2", "true", "on"):
        with pytest.raises(pv.PVSearchPolicyError, match=STREAM):
            pv.latency_switches({STREAM: bad})
    with pytest.raises(pv.PVSearchPolicyError, match=STREAM):
        pv.pv_env_recipe({**LGF_ENV, STREAM: "2"})        # refused before any bot is built
    lgf, = names(LGF_ENV)
    for raw in ("1", "0", ""):
        assert names({**LGF_ENV, STREAM: raw}) == [lgf]
    assert "leaf_greedy_stream" not in pv.pv_env_recipe({**LGF_ENV, STREAM: "1"})


# ------------------------------- (d) the served bot on the pinned packages

def _counters(ev):
    return (ev.calls, ev.positions, ev.model_rows, ev.terminal_rows, ev.forward_calls)


def _build(monkeypatch, factory, switches):
    for name in (STREAM, PREFIX):
        monkeypatch.delenv(name, raising=False)
    for name in switches:
        monkeypatch.setenv(name, "1")
    bot = factory(seed=17)
    for name in (STREAM, PREFIX):
        monkeypatch.delenv(name, raising=False)
    return bot


def test_the_switched_r47_lgf_bot_decides_exactly_as_the_plain_one(
        monkeypatch, pinned_production_package, pinned_belief_package):  # noqa: F811
    """Release 46 + ``dtrx`` + ``lgf`` + ``lgfx`` from ``fly.toml`` (budget lifted
    so the host's speed cannot decide): the plain bot, the stream switch alone
    and stream + prefix encoding on the same states.  One decision per trick of
    two seeded heuristic-played rounds, seed 17 on the even tricks and seed 23
    on the odd ones, the trick position rotating: hand sizes from 25 cards
    down and every position in the trick."""
    env = {**release_env(46), "SHENGJI_PV_CKPT": str(pinned_production_package),
           "SHENGJI_PV_SHA256": PACKAGE_SHA, "SHENGJI_PV_BELIEF_CKPT": str(pinned_belief_package),
           "SHENGJI_PV_SERVING_BUDGET_SECONDS": "600",
           "SHENGJI_PV_DOOMED_THROW_RESELECT_EXACT_GUARD": "1",
           "SHENGJI_PV_LEAF_GREEDY_FINISH": "1", "SHENGJI_PV_LEAF_GREEDY_FINISH_EXACT_SKIP": "1"}
    entries = pv.pv_registry_entries(**pv.pv_env_recipe(env))
    (name, factory), = entries.items()
    assert "-dtrx-" in name and "-lgf-lgfx-" in name
    plain = _build(monkeypatch, factory, ())
    switched = {"stream": _build(monkeypatch, factory, (STREAM,)),
                "stream+prefix": _build(monkeypatch, factory, (STREAM, PREFIX))}
    assert "leaf_greedy_stream" not in vars(plain) and "encode_prefix_cache" not in vars(plain)
    assert all(vars(bot)["leaf_greedy_stream"] is True for bot in switched.values())
    assert not switched["stream"].encode_prefix_cache and switched["stream+prefix"].encode_prefix_cache
    helper = HeuristicBot()
    decisions = applied = 0
    card_counts, positions = set(), set()
    from shengji.engine import legal
    # the pure engine's exact solvers take minutes per endgame with the budget
    # lifted; there it samples the hands no exact stage reads (> 7 cards)
    compiled = legal.validate_follow.__module__ == "shengji.engine._fast"
    smallest = 1 if compiled else 8
    for parity, seed in enumerate((17, 23)):
        rnd = _play_state(seed)
        while rnd.phase == "play":
            seat = rnd.turn
            trick = len(rnd.history)
            if trick % 2 == parity and len(rnd.trick.plays) == (trick // 2) % 4 \
                    and len(rnd.hands[seat]) >= smallest:
                card_counts.add(len(rnd.hands[seat]))
                positions.add(len(rnd.trick.plays))
                before = _counters(plain.evaluator)
                a = plain.decide_play(copy.deepcopy(rnd), seat)
                delta_plain = [x - y for x, y in zip(_counters(plain.evaluator), before)]
                ra = plain.last_decision_record
                for label, bot in switched.items():
                    before = _counters(bot.evaluator)
                    b = bot.decide_play(copy.deepcopy(rnd), seat)
                    delta = [x - y for x, y in zip(_counters(bot.evaluator), before)]
                    rb = bot.last_decision_record
                    assert a == b, (label, seed, trick)
                    assert _comparable(ra) == _comparable(rb), (label, seed, trick)
                    assert plain.sampler.rng.getstate() == bot.sampler.rng.getstate(), label
                    assert delta_plain == delta, label
                decisions += 1
                applied += bool(ra.get("leaf_greedy_finish_applied"))
            rnd.play(seat, helper.decide_play(rnd, seat))
    print(f"\nr47 lgf stream, stream+prefix: decisions={decisions} applied={applied} "
          f"cards={sorted(card_counts)}")
    assert positions == {0, 1, 2, 3} and applied >= 8
    assert (decisions >= 20 and len(card_counts) >= 15) if compiled else \
        (decisions >= 12 and len(card_counts) >= 10)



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

