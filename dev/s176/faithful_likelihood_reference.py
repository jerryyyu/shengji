"""Exact small-state likelihood of a faithful batch after history rejection.

Intended as an oracle for likelihood estimators. The output is the law of a
uniformly sampled selected slot conditional on its passing the supplied
history predicate. Multi-refill delivery and padding are outside this law.
"""
from collections import defaultdict
from itertools import permutations, product
from math import prod

import numpy as np

from shengji.train.belief_seq import select_matching


def _plain_order_law(probabilities, mask, sizes, order):
    """Enumerate legal receiver assignments, then score sequential draws."""
    paths = [
        owners for owners in product(*(np.flatnonzero(mask[card]) for card in order))
        if np.array_equal(np.bincount(owners, minlength=len(sizes)), sizes)
    ]
    if not paths:
        raise ValueError("infeasible world sizes")
    receivers = defaultdict(set)
    for owners in paths:
        for i, receiver in enumerate(owners):
            receivers[owners[:i]].add(int(receiver))
    law = defaultdict(float)
    for owners in paths:
        mass = 1.0
        for i, (card, receiver) in enumerate(zip(order, owners, strict=True)):
            feasible = sorted(receivers[owners[:i]])
            weights = probabilities[card, feasible]
            peak = weights.max()
            if peak > 0:
                weights = weights / peak
                mass *= float(weights[feasible.index(receiver)] / weights.sum())
            else:
                mass /= len(feasible)
            if mass == 0:
                break
        if mass > 0:
            counts = np.zeros_like(mask, dtype=int)
            np.add.at(counts, (order, owners), 1)
            law[tuple(counts.flat)] += mass
    return law


def faithful_selected_law(probabilities, copies, mask, sizes, *, worlds, pool, accepts,
                          pool_state_limit=100_000):
    """Return count-allocation masses and selected-slot acceptance probability."""
    probabilities = np.asarray(probabilities, dtype=float)
    copies, mask, sizes = map(np.asarray, (copies, mask, sizes))
    if (mask.ndim != 2 or mask.dtype.kind != "b" or mask.shape != probabilities.shape
            or len(mask) == 0 or mask.shape[1] != 4 or copies.shape != (len(mask),)
            or sizes.shape != (4,) or copies.dtype.kind not in "iu" or sizes.dtype.kind not in "iu"
            or np.any(copies < 0) or np.any(sizes < 0) or not 1 <= int(copies.sum()) <= 5
            or np.any(copies > 2) or sizes.sum() != copies.sum()
            or not np.isfinite(probabilities).all() or np.any(probabilities < 0)
            or type(worlds) is not int or not 1 <= worlds <= 4
            or type(pool) is not int or not 1 <= pool <= 8
            or type(pool_state_limit) is not int or pool_state_limit < 1):
        raise ValueError("expected a bounded small-state faithful fixture")
    rows = np.repeat(np.arange(len(copies)), copies)
    orders = sorted(set(permutations(rows.tolist())))
    # Duplicate copy labels give each distinct card-code order equal mass.
    batch_law = defaultdict(float)
    for order in orders:
        law = _plain_order_law(probabilities, mask, sizes, order)
        if len(law) ** worlds > pool_state_limit:
            raise ValueError("plain batch state limit exceeded")
        for batch in product(law.items(), repeat=worlds):
            states, weights = zip(*batch, strict=True)
            batch_law[states] += prod(weights) / len(orders)
        if len(batch_law) ** pool > pool_state_limit:
            raise ValueError("faithful pool state limit exceeded")

    target = copies[:, None] * probabilities
    states_in_pool = {state for batch in batch_law for state in batch}
    valid = {state: accepts(np.asarray(state).reshape(mask.shape)) for state in states_in_pool}
    kept = defaultdict(float)
    for sample in product(batch_law.items(), repeat=pool):
        batches, weights = zip(*sample, strict=True)
        states = sum(batches, ())
        counts = np.asarray(states).reshape((-1, *mask.shape))
        mass_per_slot = prod(weights) / worlds
        for index in select_matching(counts, target, worlds):
            state = states[index]
            if valid[state]:
                kept[state] += mass_per_slot
    acceptance = sum(kept.values())
    if not acceptance:
        raise ValueError("no selected slot passes history")
    return {state: mass / acceptance for state, mass in kept.items()}, acceptance
