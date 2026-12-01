"""Level-mode exact sessions and the deeper / follow exact rules.

``CompactWorldSession(level=True).solve_level`` must place every root's
minimax value in the same interval between ``LEVEL_CUTS`` as the reference
``ExactWorldSession`` (full minimax), and ``solve_points`` must equal its
value; ``pv_exact_deep.exact_root_means`` must return the reference means on
leads.  The rule ``exact_deep_cards`` must leave every existing registry name,
and a flag-off bot, exactly as they were.
"""

from __future__ import annotations

import random

import numpy as np
import pytest

from shengji.ai.endgame import (ExactEndgameBudgetExceeded, ExactEndgameRefusal,
                                ExactWorldSession, _clone_for_play,
                                exhaustive_legal_actions)
from shengji.ai.endgame_compact import (HAVE_FAST, LEVEL_CUTS, CompactWorldSession,
                                        level_points)
from shengji.ai.env import prepare_round
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.game import Game
from shengji.engine.cards import Ordering
from shengji.engine.round import Round, Trick
from shengji.rl.value_afterstate import category_signed_level, signed_level_category
from shengji.train import pv_exact_deep, pv_search_policy as pv
from shengji.train.cwv_prior_admission import root_clone
from test_encoder_round_compat import pinned_production_package  # noqa: F401
from test_endgame_compact import _play_round, _random_position, _session_roots, _worlds

BACKENDS = ["python"] + (["compiled"] if HAVE_FAST else [])


def _reference_points(rnd):
    session = ExactWorldSession(rnd, max_hand_cards=8, max_nodes=10**9, alpha_beta=True)
    return session.solve(rnd).attacker_points


def _expected_level_points(rnd, points):
    reduced = level_points(points)
    return reduced if reduced > rnd.attacker_points else int(rnd.attacker_points)


def test_level_points_reduces_to_the_signed_level_steps():
    for points in range(0, 400, 5):
        reduced = level_points(points)
        assert reduced <= points
        for attacker in (True, False):
            assert (category_signed_level(signed_level_category(reduced, attacker))
                    == category_signed_level(signed_level_category(points, attacker)))
    assert LEVEL_CUTS[:4] == (1, 40, 80, 120)


@pytest.mark.parametrize("backend", BACKENDS)
def test_level_mode_matches_reference_minimax(backend):
    rng = random.Random(20261015)
    compared = 0
    for _ in range(80):
        rnd = _random_position(rng)
        if rnd.phase != "play":
            continue
        roots = _session_roots(rnd)
        session = CompactWorldSession(roots[0], max_hand_cards=4, max_nodes=10**9,
                                      alpha_beta=True, backend=backend, level=True)
        for root in roots:
            want = _reference_points(root)
            assert session.solve_level(root) == _expected_level_points(root, want)
            assert session.solve_points(root) == want
            compared += 1
    assert compared >= 200


def _lead_at(seed, cards):
    game = Game(random.Random(seed))
    bots = [HeuristicBot() for _ in range(4)]
    rnd = prepare_round(game, bots)
    while rnd.phase == "play":
        if max(map(len, rnd.hands)) <= cards and not rnd.trick.plays:
            return rnd, bots
        rnd.play(rnd.turn, bots[rnd.turn].decide_play(rnd, rnd.turn))
    return None, bots


def _heuristic_leaf(root, seat, hands, buried, action, world_index):
    clone = root_clone(root, hands, buried)
    clone._trusted_rollout = False
    clone.play(seat, list(action))
    bot = HeuristicBot()
    while clone.phase == "play" and clone.trick.plays:
        clone.play(clone.turn, bot.decide_play(clone, clone.turn))
    return clone


def _reference_means(rnd, seat, actions, worlds):
    means = np.zeros(len(actions))
    for hands, buried in worlds:
        world_root = root_clone(rnd, hands, buried)
        for k, action in enumerate(actions):
            leaf = _heuristic_leaf(world_root, seat, hands, buried, action, 0)
            points = (leaf.attacker_points if leaf.phase == "round_end"
                      else _reference_points(leaf))
            means[k] += category_signed_level(signed_level_category(points, leaf.is_attacker(seat)))
    return means / len(worlds)


@pytest.mark.parametrize("backend", BACKENDS)
def test_exact_root_means_match_reference(monkeypatch, backend):
    real = CompactWorldSession
    monkeypatch.setattr(pv_exact_deep, "CompactWorldSession",
                        lambda *a, **kw: real(*a, backend=backend, **kw))
    rng = random.Random(7)
    checked = 0
    for seed in range(4600000, 4600012):
        rnd, bots = _lead_at(seed, 5)
        if rnd is None:
            continue
        seat = rnd.turn
        actions = exhaustive_legal_actions(rnd, seat, max_hand_cards=5)[:4]
        worlds = _worlds(rnd, seat, rng, 3)
        want = _reference_means(rnd, seat, actions, worlds)
        for level in (True, False):
            got, stats = pv_exact_deep.exact_root_means(
                rnd, seat, actions, worlds, _heuristic_leaf, None, max_hand_cards=5,
                max_nodes=10**9, level=level)
            assert got.tolist() == want.tolist()
            assert stats["worlds_completed"] == len(worlds)
        checked += 1
    assert checked >= 6


@pytest.mark.skipif(not HAVE_FAST, reason="requires the native transposition table")
def test_level_search_preserves_colliding_child_entries_for_points_tiebreak():
    from shengji.ai import _endgame_fast as fast

    rnd = _play_round("H", "A", 0, [
        "H10 H8 S3 D8 CK C10 C4".split(),
        "H4 C6 D10 S2 SA C10 C7".split(),
        "H6 S4 SQ LJ C3 H5 S7".split(),
        "CA BJ H9 D2 H6 S2 C6".split(),
    ], "C9 DA H8 HQ D9 SQ D6 H2".split(), leader=3, attacker_points=5)
    rnd.play(3, ["C6"])
    rnd.play(0, ["C4"])
    session = CompactWorldSession(rnd, max_hand_cards=7, max_nodes=10**7,
                                  backend="compiled", level=True,
                                  level_opts=fast.LEVEL_LEGACY)
    assert session.solve_level(rnd) == level_points(50)
    assert session.solve_points(rnd) == 50


def _option_sets():
    if not HAVE_FAST:
        return []
    from shengji.ai import _endgame_fast as fast
    each = [fast.LEVEL_EQV, fast.LEVEL_FGEN, fast.LEVEL_ETC, fast.LEVEL_KIT, fast.LEVEL_CANON,
            fast.LEVEL_GUESS, fast.LEVEL_FSN, fast.LEVEL_ORDER, fast.LEVEL_NOLASTTT]
    every = 0
    for opt in each:
        every |= opt
    return [fast.LEVEL_LEGACY, *each, fast.LEVEL_DEFAULT, every]


def _option_roots():
    """Session root groups: dense random positions (4 cards) and heuristic
    self-play leads and follows at 5 cards, each with its acting seat's
    children, so later roots reuse a table holding dead slots."""
    rng = random.Random(20261016)
    small, deep = [], []
    for _ in range(40):
        rnd = _random_position(rng)
        if rnd.phase == "play":
            small.append(_session_roots(rnd))
    for seed in range(4600200, 4600206):
        rnd, _ = _lead_at(seed, 5)
        follow = _follow_at(seed, 5)
        for root in (rnd, follow):
            if root is None:
                continue
            group = [root]
            for action in exhaustive_legal_actions(root, root.turn, max_hand_cards=5)[:5]:
                child = _clone_for_play(root)
                child.play(root.turn, list(action))
                if child.phase == "play":
                    group.append(child)
            deep.append(group)
    return small, deep


_OPTION_CASES = {}


def _option_cases():
    """Root groups with their exact minimax points: the reference minimax on
    the small groups, the first level search (``LEVEL_LEGACY``, held to the
    reference by the tests above and by the small groups here) on the deep ones,
    which the reference solves too slowly for the pure-engine CI job."""
    if not _OPTION_CASES:
        from shengji.ai import _endgame_fast as fast
        small, deep = _option_roots()
        cases = [[(root, _reference_points(root)) for root in roots] for roots in small]
        for roots in deep:
            legacy = CompactWorldSession(roots[0], max_hand_cards=5, max_nodes=10**9,
                                         alpha_beta=True, backend="compiled", level=True,
                                         level_opts=fast.LEVEL_LEGACY)
            cases.append([(root, legacy.solve_points(root)) for root in roots])
        _OPTION_CASES["cases"] = cases
    return _OPTION_CASES["cases"]


@pytest.mark.skipif(not HAVE_FAST, reason="compiled engine only")
@pytest.mark.parametrize("opts", _option_sets())
def test_level_options_match_reference_minimax(opts):
    compared = 0
    for group in _option_cases():
        points_session = CompactWorldSession(group[0][0], max_hand_cards=5, max_nodes=10**9,
                                             alpha_beta=True, backend="compiled", level=True,
                                             level_opts=opts)
        level_session = CompactWorldSession(group[0][0], max_hand_cards=5, max_nodes=10**9,
                                            alpha_beta=True, backend="compiled", level=True,
                                            level_opts=opts)
        for root, want in group:
            assert level_session.solve_level(root) == _expected_level_points(root, want)
            assert points_session.solve_points(root) == want
            compared += 1
    assert compared >= 250


@pytest.mark.skipif(not HAVE_FAST, reason="compiled engine only")
def test_play_key_classes_have_equal_values():
    """Plays with one ``play_key`` lead to children of equal value."""
    merged = 0
    for group in _option_cases():
        root = group[0][0]
        session = CompactWorldSession(root, max_hand_cards=5, max_nodes=10**9,
                                      alpha_beta=True, backend="compiled", level=True)
        seen = {}
        for action in exhaustive_legal_actions(root, root.turn, max_hand_cards=5):
            child = _clone_for_play(root)
            child.play(root.turn, list(action))
            value = (child.attacker_points if child.phase == "round_end"
                     else session.solve_points(child))
            key = session.play_key(root, action)
            if key in seen:
                assert seen[key] == value
                merged += 1
            else:
                seen[key] = value
    assert merged >= 10


def test_exact_root_means_refusals():
    rnd, _ = _lead_at(4600001, 5)
    seat = rnd.turn
    actions = exhaustive_legal_actions(rnd, seat, max_hand_cards=5)[:2]
    worlds = _worlds(rnd, seat, random.Random(1), 2)
    with pytest.raises(ExactEndgameRefusal):
        pv_exact_deep.exact_root_means(rnd, seat, actions, worlds, _heuristic_leaf, None,
                                       max_hand_cards=4, max_nodes=100)
    with pytest.raises(ExactEndgameRefusal):
        pv_exact_deep.exact_root_means(rnd, seat, actions, worlds, _heuristic_leaf, None,
                                       max_hand_cards=9, max_nodes=100)
    follow = _clone_for_play(rnd)
    follow.play(seat, list(actions[0]))
    with pytest.raises(ExactEndgameRefusal):
        pv_exact_deep.exact_root_means(follow, follow.turn, [], worlds, _heuristic_leaf, None,
                                       max_hand_cards=5, max_nodes=100)
    with pytest.raises(ExactEndgameBudgetExceeded):
        pv_exact_deep.exact_root_means(rnd, seat, actions, worlds, _heuristic_leaf, None,
                                       max_hand_cards=5, max_nodes=3)


def test_level_session_answers_only_level_questions():
    rng = random.Random(3)
    rnd = next(r for r in (_random_position(rng) for _ in range(20)) if r.phase == "play")
    with pytest.raises(ExactEndgameRefusal):
        CompactWorldSession(rnd, level=True).solve(rnd)
    with pytest.raises(ExactEndgameRefusal):
        CompactWorldSession(rnd).solve_level(rnd)


_EIGHT_LEAD = ["H2", "H2", "H3", "H3", "H4", "H4", "H5", "H5"]
_EIGHT_HIGH = ["HJ", "HJ", "HQ", "HQ", "HK", "HK", "HA", "HA"]
_EIGHT_OFF_A = ["C6", "C6", "C8", "C8", "C9", "C9", "C10", "C10"]
_EIGHT_OFF_B = ["D6", "D6", "D8", "D8", "D9", "D9", "D10", "D10"]


def _eight_card_root(*, attacker_wins: bool):
    """Create a synthetic but legal eight-card root through the real engine."""
    # Banker 0 means seats 1 and 3 are attackers.  Exchange the one trump
    # follow hand to make the same fixture cover both partnership outcomes;
    # the other hands are forced discards, so this remains a one-path search.
    follows = ([_EIGHT_OFF_A, _EIGHT_OFF_B, _EIGHT_HIGH] if attacker_wins else
               [_EIGHT_OFF_A, _EIGHT_HIGH, _EIGHT_OFF_B])
    rnd = Round("7", banker=0, rng=random.Random(0))
    rnd.phase = "play"
    rnd.ordering = Ordering("H", "7")
    rnd.trump_suit = "H"
    rnd.trump_is_nt = False
    rnd.hands = [list(_EIGHT_LEAD), *(list(hand) for hand in follows)]
    rnd.buried = ["C5", "C5", "D5", "D5", "S5", "S5", "C4", "C4"]
    rnd.trick = Trick(leader=0)
    rnd.turn = 0
    rnd.deck = [card for hand in rnd.hands for card in hand] + list(rnd.buried)
    rnd.play(0, list(_EIGHT_LEAD))
    assert rnd.phase == "play" and rnd.turn == 1
    assert len(rnd.hands[0]) == 0
    assert len(rnd.trick.plays[0].cards) == 8
    return rnd


@pytest.mark.parametrize("attacker_wins", [True, False])
@pytest.mark.parametrize("backend", ["python", "compiled"] if HAVE_FAST else ["python"])
def test_eight_card_compact_matches_independent_solver(backend, attacker_wins):
    """The exact-8 boundary preserves winner and terminal kitty scoring."""
    root = _eight_card_root(attacker_wins=attacker_wins)
    assert max(map(len, root.hands)) == 8
    reference = ExactWorldSession(root, max_hand_cards=8, max_nodes=100)
    compact = CompactWorldSession(
        root, max_hand_cards=8, max_nodes=100, alpha_beta=True, backend=backend)
    level = CompactWorldSession(
        root, max_hand_cards=8, max_nodes=100, alpha_beta=True,
        backend=backend, level=True)

    expected = reference.solve(root)
    actual = compact.solve(root)
    level_points_result = level.solve_points(root)
    level_result = level.solve_level(root)

    assert (actual.attacker_points, actual.action) == (
        expected.attacker_points, expected.action)
    if attacker_wins:
        assert actual.attacker_points == 550
    else:
        assert actual.attacker_points == 0
    assert level_points_result == expected.attacker_points
    assert level_result == _expected_level_points(root, expected.attacker_points)
    assert actual.nodes <= 100
    assert compact.backend == backend
    assert level.backend == backend


@pytest.mark.skipif(not HAVE_FAST, reason="native endgame solver is unavailable")
@pytest.mark.parametrize("nplays", range(4))
@pytest.mark.parametrize("attacker_wins", [True, False])
def test_forced_terminal_singleton_preserves_partial_trick_and_kitty(nplays, attacker_wins):
    rnd = Round("7", banker=0, rng=random.Random(0))
    rnd.phase = "play"
    rnd.ordering = Ordering("H", "7")
    rnd.trump_suit = "H"
    rnd.hands = [["D5"], ["H5"], ["HK"], ["C10"]]
    if attacker_wins:
        rnd.hands[2], rnd.hands[3] = rnd.hands[3], rnd.hands[2]
    rnd.buried = ["S5", "S5", "C5", "C5", "D10", "D10", "S4", "S4"]
    rnd.attacker_points = 40
    rnd.deck = [card for hand in rnd.hands for card in hand] + list(rnd.buried)
    rnd.turn = (nplays + 1) % 4
    rnd.trick = Trick(leader=rnd.turn)
    for _ in range(nplays):
        rnd.play(rnd.turn, rnd.hands[rnd.turn][:])
    finished = _clone_for_play(rnd)
    while finished.phase == "play":
        finished.play(finished.turn, finished.hands[finished.turn][:])
    want = 150 if attacker_wins else 40
    assert finished.attacker_points == want
    session = CompactWorldSession(rnd, max_hand_cards=1, max_nodes=100,
                                  backend="compiled", level=True)
    assert session.solve_points(rnd) == want
    assert session.solve_level(rnd) == _expected_level_points(rnd, want)


# -- registry identity ----------------------------------------------------------

def _env(pkg, **extra):
    from scripts.qualify_exact_lead import qualification_env
    return {**qualification_env(pkg, 45), **extra}


def test_names_off_and_s18_are_unchanged_and_new_rules_name_themselves(pinned_production_package):
    from scripts.qualify_exact_lead import R45_NAMES
    pkg = pinned_production_package
    off = pv.pv_registry_entries(**pv.pv_env_recipe(_env(pkg, SHENGJI_PV_EXACT_LEAD_ENDGAME="0")))
    s18 = pv.pv_registry_entries(**pv.pv_env_recipe(_env(pkg, SHENGJI_PV_EXACT_LEAD_ENDGAME="1")))
    assert list(off) == [R45_NAMES[0]] and list(s18) == [R45_NAMES[1]]
    deep = pv.pv_registry_entries(**pv.pv_env_recipe(_env(
        pkg, SHENGJI_PV_EXACT_LEAD_ENDGAME="1", SHENGJI_PV_EXACT_DEEP_CARDS="6")))
    name, = deep
    assert "-ele-" in name and "-ed6-r" in name
    zero = pv.pv_registry_entries(**pv.pv_env_recipe(_env(
        pkg, SHENGJI_PV_EXACT_LEAD_ENDGAME="1", SHENGJI_PV_EXACT_DEEP_CARDS="0")))
    assert list(zero) == [R45_NAMES[1]]


@pytest.mark.parametrize("extra", [dict(SHENGJI_PV_EXACT_DEEP_CARDS="6")])
def test_new_rules_require_the_exact_lead(extra, pinned_production_package):
    with pytest.raises(pv.PVSearchPolicyError, match="require exact_lead_endgame"):
        pv.pv_registry_entries(**pv.pv_env_recipe(_env(pinned_production_package, **extra)))


@pytest.mark.parametrize("raw", ["3", "9", "x", "-1"])
def test_exact_deep_cards_range(raw, pinned_production_package):
    with pytest.raises(pv.PVSearchPolicyError):
        pv.pv_registry_entries(**pv.pv_env_recipe(_env(
            pinned_production_package, SHENGJI_PV_EXACT_LEAD_ENDGAME="1", SHENGJI_PV_EXACT_DEEP_CARDS=raw)))


def test_flag_off_bots_carry_no_new_instance_state(pinned_production_package):
    pkg = pinned_production_package
    for endgame in ("0", "1"):
        entries = pv.pv_registry_entries(**pv.pv_env_recipe(_env(
            pkg, SHENGJI_PV_EXACT_LEAD_ENDGAME=endgame)))
        bot = next(iter(entries.values()))(seed=1)
        assert "exact_deep_cards" not in vars(bot) and bot.exact_deep_cards == 0
    entries = pv.pv_registry_entries(**pv.pv_env_recipe(_env(
        pkg, SHENGJI_PV_EXACT_LEAD_ENDGAME="1", SHENGJI_PV_EXACT_DEEP_CARDS="5")))
    bot = next(iter(entries.values()))(seed=1)
    assert vars(bot)["exact_deep_cards"] == 5


# -- exact follow (`pv_exact_follow`) on the compiled level session -------------

def _follow_at(seed, cards):
    rnd, bots = _lead_at(seed, cards)
    if rnd is None:
        return None
    rnd.play(rnd.turn, bots[rnd.turn].decide_play(rnd, rnd.turn))
    return rnd if rnd.phase == "play" else None


@pytest.mark.parametrize("backend", BACKENDS)
def test_rerank_follow_compact_level_matches_reference(monkeypatch, backend):
    from shengji.train import pv_exact_follow
    real = CompactWorldSession
    monkeypatch.setattr(pv_exact_follow, "CompactWorldSession",
                        lambda *a, **kw: real(*a, backend=backend, **kw))
    rng = random.Random(11)
    checked = 0
    for seed in range(4600100, 4600112):
        rnd = _follow_at(seed, 4)
        if rnd is None:
            continue
        seat = rnd.turn
        admitted = exhaustive_legal_actions(rnd, seat, max_hand_cards=4)[:4]
        worlds = _worlds(rnd, seat, rng, 3)
        want = pv_exact_follow.rerank_follow(rnd, seat, admitted, worlds,
                                             max_nodes=10**9, solver="reference")
        got = pv_exact_follow.rerank_follow(rnd, seat, admitted, worlds,
                                            max_nodes=10**9, solver="compact-level")
        assert (got.winner, got.scores, got.worlds) == (want.winner, want.scores, want.worlds)
        checked += 1
    assert checked >= 6
    with pytest.raises(pv_exact_follow.ExactFollowRefusal):
        pv_exact_follow.rerank_follow(rnd, seat, admitted, worlds, solver="other")


def test_six_card_follow_candidate_scores_match_reference(monkeypatch):
    """The enabled six-card boundary retains the full minimax level means."""
    from shengji.train import pv_exact_follow
    monkeypatch.setattr(pv_exact_follow, 'ExactWorldSession',
                        lambda *a, **kw: ExactWorldSession(*a, alpha_beta=True, **kw))
    rng = random.Random(11)
    checked = 0
    for seed in (4600100, 4600101, 4600102):
        rnd = _follow_at(seed, 6)
        assert rnd is not None and max(map(len, rnd.hands)) == 6
        seat = rnd.turn
        admitted = exhaustive_legal_actions(rnd, seat, max_hand_cards=6)[:3]
        worlds = _worlds(rnd, seat, rng, 2)
        want = pv_exact_follow.rerank_follow(
            rnd, seat, admitted, worlds, max_hand_cards=6,
            max_nodes=50_000_000, solver="reference")
        got = pv_exact_follow.rerank_follow(
            rnd, seat, admitted, worlds, max_hand_cards=6,
            max_nodes=50_000_000, solver="compact-level")
        assert (got.winner, got.scores, got.worlds) == (want.winner, want.scores, want.worlds)
        checked += len(admitted) * len(worlds)
    assert checked >= 6


@pytest.mark.skipif(not HAVE_FAST, reason='native canonicalization cache')
def test_canonical_cache_handles_slot_growth_and_repeated_roots():
    from test_endgame_compact import _play_round

    def root(hands):
        return _play_round('H', '2', 0, hands, ['C5'] * 2, leader=0,
                           attacker_points=35)

    first = root([['S3', 'S5'], ['S4', 'S6'], ['S7', 'S9'], ['S8', 'S10']])
    grown = root([['S3', 'SJ'], ['S4', 'SQ'], ['S7', 'SK'], ['S8', 'SA']])
    session = CompactWorldSession(first, max_hand_cards=4, max_nodes=1000000,
                                  backend='compiled', level=True)
    import copy
    other_leader = copy.deepcopy(first)
    other_leader.turn = other_leader.trick.leader = 1
    for rnd in (first, first, other_leader, grown, grown, first):
        want = _expected_level_points(rnd, _reference_points(rnd))
        assert session.solve_level(rnd) == want
    assert session.solver.canon_hits > 0
    assert session.solver.canon_misses > 0


def _canonical_growing_roots(seed):
    import copy
    from shengji.engine.cards import make_deck
    from test_endgame_compact import _play_round
    rng = random.Random(seed)
    deck = make_deck()
    rng.shuffle(deck)
    hands = [deck[i * 5:(i + 1) * 5] for i in range(4)]
    first = _play_round('H', '2', 0, hands, deck[20:28], leader=rng.randrange(4),
                        attacker_points=0)
    roots, current = [first], first
    for _ in range(3):
        current = copy.deepcopy(current)
        a, b = rng.sample(range(4), 2)
        i, j = rng.randrange(5), rng.randrange(5)
        current.hands[a][i], current.hands[b][j] = current.hands[b][j], current.hands[a][i]
        roots.append(current)
        for action in exhaustive_legal_actions(current, current.turn, max_hand_cards=8)[:2]:
            child = _clone_for_play(current)
            child.play(current.turn, list(action))
            roots.append(child)
    return roots + [first]


def _canonical_work(roots, bypass):
    session = CompactWorldSession(roots[0], max_hand_cards=8, max_nodes=200000,
                                  alpha_beta=True, backend='compiled', level=True)
    session._check_root(roots[0])
    assert session.solver.canon_bypass is False
    session.solver.canon_bypass = bypass
    native_solver = session.solver
    rows = []
    for rnd in roots:
        try:
            value = session.solve_level(rnd)
        except ExactEndgameBudgetExceeded:
            value = 'cap'
        if session.backend != 'compiled':
            break
        rows.append((value, session.nodes, session.cache_hits, session.solver.probes))
    if bypass:
        assert native_solver.canon_hits == 0
    return rows


@pytest.mark.skipif(not HAVE_FAST, reason='native canonicalization cache')
def test_canonical_cache_keeps_the_uncached_search_through_slot_growth():
    compared = 0
    for seed in range(40):
        roots = _canonical_growing_roots(seed)
        cached, plain = _canonical_work(roots, False), _canonical_work(roots, True)
        assert cached == plain, seed
        compared += len(cached)
    assert compared >= 200
