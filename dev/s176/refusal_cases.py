"""Disjoint bounds on free card counts from compiled public refusal evidence."""

from collections import Counter, defaultdict

import numpy as np

from dev.s176.legal_fallback import MAX_NODES
from dev.s176.short_pair_caps import follow_copy_caps
from shengji.ai.belief_constraints import RefusalReplay, compile_accepted_throws, compile_refusal
from shengji.ai.history_legality import throw_events
from shengji.rl.encode import CARD_INDEX
from shengji.train.belief_seq import _SUBSETS


_SUBSET_CAPACITY = _SUBSETS.T.astype(np.int64)


def _feasible(counts, sizes, lower, upper):
    if (lower > upper).any():
        return False
    supply = counts - lower.sum(axis=1)
    demand = sizes - lower.sum(axis=0)
    if (supply < 0).any() or (demand < 0).any() or supply.sum() != demand.sum():
        return False
    # A min cut can demand any subset of receivers. Each card contributes up
    # to its supply or the sum of its remaining edges into that subset.
    capacity = (upper - lower) @ _SUBSET_CAPACITY
    return bool((demand @ _SUBSET_CAPACITY <= np.minimum(supply[:, None], capacity).sum(0)).all())


def refusal_cases(rnd, seat, refusals, inp, mask, *, max_nodes=MAX_NODES):
    """Yield disjoint feasible (lower, upper) free-copy bounds in notice order.

    The input mask describes admissible receivers and K describes known copies.
    The result covers all worlds allowed by the compiled bounds and positive
    refusal clauses. The caller still checks residual public history.
    """
    counts = np.asarray(inp["n_c"], dtype=np.int64)
    sizes = np.asarray(inp["sizes"], dtype=np.int64)
    known = inp["K"]
    own = Counter(rnd.hands[seat])
    lower = np.zeros(known.shape, dtype=np.int64)
    upper = np.where(mask, np.minimum(follow_copy_caps(rnd, seat, inp), sizes), 0)
    rules = [rule for refusal in refusals if not isinstance(rule := compile_refusal(rnd, refusal), RefusalReplay)]
    accepted = compile_accepted_throws(throw_events(rnd), rnd.ordering)

    def coordinate(holder, code, minimum):
        row = CARD_INDEX[code]
        receiver = (holder - seat) % 4 - 1
        return row, receiver, minimum - int(known[row, receiver])

    def apply_upper(bounds):
        for (holder, code), maximum in bounds.items():
            if holder == seat:
                if own[code] > maximum:
                    return False
            else:
                row, receiver, cap = coordinate(holder, code, maximum)
                upper[row, receiver] = min(upper[row, receiver], cap)
        return True

    if not apply_upper(accepted.upper):
        return
    for rule in rules:
        for literal in rule.ownership:
            if literal.holder == seat:
                if own[literal.code] < literal.minimum:
                    return
            else:
                row, receiver, required = coordinate(literal.holder, literal.code, literal.minimum)
                lower[row, receiver] = max(lower[row, receiver], required)
        if not apply_upper(getattr(rule, "upper", {})):
            return

    clauses = []
    for rule in rules:
        alternatives = []
        for literal in rule.witness:
            if literal.holder == seat:
                if own[literal.code] >= literal.minimum:
                    break
                continue
            row, receiver, required = coordinate(literal.holder, literal.code, literal.minimum)
            if lower[row, receiver] >= required:
                break
            if upper[row, receiver] >= required:
                alternatives.append((row, receiver, required))
        else:
            clauses.append(alternatives)

    visited = 0

    def partition(index, low, high):
        nonlocal visited
        visited += 1
        if visited > max_nodes:
            raise ValueError("refusal partition exceeded its node limit")
        if not _feasible(counts, sizes, low, high):
            return
        if index == len(clauses):
            yield low, high
            return
        clause = clauses[index]
        if any(low[row, receiver] >= required for row, receiver, required in clause):
            yield from partition(index + 1, low, high)
            return
        negated_rows = defaultdict(dict)
        for row, receiver, required in clause:
            row_caps = negated_rows[row]
            row_caps[receiver] = min(row_caps.get(receiver, high[row, receiver]), required - 1)
        for row, caps in negated_rows.items():
            without_witness = high[row].copy()
            for receiver, cap in caps.items():
                without_witness[receiver] = min(without_witness[receiver], cap)
            if without_witness.sum() < counts[row]:
                # This code alone guarantees a witness, even if no particular
                # receiver does. Keep the case independent of its placement.
                yield from partition(index + 1, low, high)
                return

        earlier_false = high.copy()
        for row, receiver, required in clause:
            if earlier_false[row, receiver] < required:
                continue
            first_true = low.copy()
            first_true[row, receiver] = required
            yield from partition(index + 1, first_true, earlier_false.copy())
            earlier_false[row, receiver] = required - 1

    yield from partition(0, lower, upper)
