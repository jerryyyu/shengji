"""Construction and time-cap checks on synthetic fourth-seat follows, one known world each."""
import json
import random
from time import process_time

from shengji.ai.endgame import _clone_for_play, exhaustive_legal_actions
from shengji.ai.endgame_compact import CompactWorldSession, level_points
from shengji.engine.cards import RANKS, make_deck
from test_endgame_compact import _play_round


def position(size, wide, seed=174):
    deck = make_deck()
    if wide:
        width = max(2, 2 * ((size - 8 + 1) // 2))
        hands = [[suit + rank for rank in RANKS for _ in range(2)][:size] for suit in "CDSH"]
        actions = [hands[3][:width], hands[3][:width-1] + [hands[3][-1]]]
        for hand in hands:
            for card in hand:
                deck.remove(card)
    else:
        width = 1
        hands = [["C3"], ["C4"], ["C6"], ["C5", "CJ"]]
        actions = [["C5"], ["CJ"]]
        for hand in hands:
            for card in hand:
                deck.remove(card)
        random.Random(seed).shuffle(deck)
        for hand in hands:
            while len(hand) < size:
                hand.append(deck.pop())
    rnd = _play_round("H", "A", 0, hands, deck[:8], leader=0, attacker_points=0)
    for seat in range(3):
        rnd.play(seat, hands[seat][:width])
        assert len(rnd.trick.plays[seat].cards) == width
    return rnd, actions


def measure(size, wide, cap=.25, seed=174, native_limit=8):
    rnd, actions = position(size, wide, seed)
    start = process_time()
    leaves = 0
    values = []

    def guard():
        if process_time() - start >= cap:
            raise TimeoutError

    def solve(state, alpha, beta):
        nonlocal leaves
        guard()
        if state.phase == "round_end":
            return level_points(state.attacker_points)
        if max(map(len, state.hands)) <= native_limit:
            session = CompactWorldSession(state, backend="compiled", level=True, max_hand_cards=8,
                                          max_nodes=10_000_000, check_budget=guard)
            score = session.solve_level(state)
            assert session.backend == "compiled"
            leaves += 1
            return level_points(score)
        maximize = state.is_attacker(state.turn)
        best = -1 if maximize else 10000
        for action in exhaustive_legal_actions(state, state.turn, max_hand_cards=size):
            child = _clone_for_play(state)
            child.play(state.turn, action)
            score = solve(child, alpha, beta)
            best = max(best, score) if maximize else min(best, score)
            if maximize:
                alpha = max(alpha, best)
            else:
                beta = min(beta, best)
            if beta <= alpha:
                break
        return best

    try:
        for action in actions:
            child = _clone_for_play(rnd)
            child.play(rnd.turn, action)
            assert not child.trick.plays
            values.append(solve(child, -1, 10000))
        guard()
    except TimeoutError:
        values = None
    return dict(cards=size, seed=seed, width=len(actions[0]), level_floors=values, native_leaves=leaves,
                cpu_ms=round(1000 * (process_time() - start), 2))


if __name__ == "__main__":
    for size in range(9, 26):
        print(json.dumps(measure(size, True)), flush=True)
    for seed in range(174, 182):
        for size in range(9, 13):
            print(json.dumps(measure(size, False, seed=seed)), flush=True)
