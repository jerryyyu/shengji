"""Bounded legal-world recovery for the faithful history research arm."""
from collections import Counter
from itertools import combinations_with_replacement

from shengji.ai.belief_numpy import BeliefProposal, _codes
from shengji.ai.history_legality import HistoryRecoveryUnavailable

MAX_RESIDUAL_COPIES = 24
MAX_NODES = 4096
RECIPE = "legal-world-fallback"


def solve_world(proposal, accepts, check_budget, *, max_nodes=MAX_NODES):
    """Find one legal assignment using only the learned proposal's hard inputs.

    Model probabilities order the search. Zero probability does not rule out
    a receiver. The validator checks the nonlinear constraints on full worlds.
    """
    if not isinstance(proposal, BeliefProposal):
        raise HistoryRecoveryUnavailable("legal-world recovery requires a belief proposal")
    if not proposal.faithful:
        raise HistoryRecoveryUnavailable("legal-world recovery requires a faithful belief proposal")
    inp = proposal.inp
    if inp["n_c"].sum() > MAX_RESIDUAL_COPIES:
        raise HistoryRecoveryUnavailable("too many residual copies for legal-world recovery")

    rnd, seat = proposal.rnd, proposal.seat
    codes = _codes()
    remaining = [int(size) for size in inp["sizes"]]
    receivers = [
        [code for code, copies in zip(codes, inp["K"][:, receiver])
         for _ in range(copies)]
        for receiver in range(4)
    ]
    rows = []
    copy_caps = getattr(proposal, "free_copy_caps", None)
    for row, count in enumerate(inp["n_c"]):
        if not count:
            continue
        eligible = [receiver for receiver in range(4) if proposal.M[row, receiver]]
        placements = combinations_with_replacement(eligible, count)
        if copy_caps is not None:
            placements = (seats for seats in placements
                          if all(copies <= copy_caps[row, receiver]
                                 for receiver, copies in Counter(seats).items()))
        placements = sorted(placements, key=lambda seats: -sum(proposal.Q[row, other] for other in seats))
        rows.append((codes[row], placements))
    rows.sort(key=lambda row: len(row[1]))

    nodes = 0

    def search(index):
        nonlocal nodes
        if check_budget is not None:
            check_budget()
        nodes += 1
        if nodes > max_nodes:
            raise HistoryRecoveryUnavailable("legal-world search exhausted its node budget")
        if index == len(rows):
            if any(remaining):
                return None
            hands = {(seat + rel) % 4: list(receivers[rel - 1]) for rel in (1, 2, 3)}
            buried = list(receivers[3] if proposal.kitty_hidden else rnd.buried)
            return (hands, buried) if accepts(hands, buried) else None

        code, placements = rows[index]
        for placement in placements:
            need = Counter(placement)
            if any(remaining[receiver] < count for receiver, count in need.items()):
                continue
            for receiver in placement:
                remaining[receiver] -= 1
                receivers[receiver].append(code)
            witness = search(index + 1)
            if witness is not None:
                return witness
            for receiver in placement:
                remaining[receiver] += 1
                receivers[receiver].pop()
        return None

    witness = search(0)
    if witness is None:
        raise HistoryRecoveryUnavailable("no legal assignment satisfies the public constraints")
    return witness


def bind_legal_fallback(bot):
    """Bind recovery to an existing faithful, history-checked research bot."""
    options = bot._history_throws_kw
    if not (bot.belief_worlds and bot.belief_faithful and bot.world_history_legal
            and options().get("valid_fill") and options().get("throws")):
        raise ValueError("legal-world recovery requires faithful belief and full history validation")

    def with_recovery():
        return {**options(), "recover": solve_world}

    bot._history_throws_kw = with_recovery
    bot.policy_name = f"{getattr(bot, 'policy_name', type(bot).__name__)}-{RECIPE}"
