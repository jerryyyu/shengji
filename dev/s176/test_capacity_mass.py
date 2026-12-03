from collections import Counter
from itertools import product
from math import comb, exp, log
from random import Random

import numpy as np
import pytest

from dev.s176.capacity_mass import CapacityMass


def _exact_allocations(counts, sizes, lower, upper, weights):
    allocations = Counter()
    for places in product(range(4), repeat=sum(counts)):
        if tuple(places.count(seat) for seat in range(4)) != sizes:
            continue
        rows = []
        allocation_weight = 1
        start = 0
        for row, n in enumerate(counts):
            targets = places[start:start + n]
            delta = tuple(targets.count(seat) for seat in range(4))
            if np.any(delta < lower[row]) or np.any(delta > upper[row]):
                break
            for seat in targets:
                allocation_weight *= weights[row][seat]
            rows.append(delta)
            start += n
        else:
            if allocation_weight:
                allocations[tuple(rows)] += allocation_weight
    return allocations


class FixedQuantile:
    def __init__(self, value):
        self.value = value

    def random(self):
        return self.value


@pytest.mark.parametrize("weighted", [False, True])
def test_mass_and_conditional_quantiles_against_exact_physical_deals(weighted):
    counts, sizes = (2, 0, 1, 2), (1, 0, 3, 1)
    lower = np.zeros((4, 4), dtype=int)
    lower[3, 2] = 1
    upper = np.broadcast_to(np.array(counts)[:, None], lower.shape).copy()
    upper[3, 0] = 0
    weights = [[3, 1, 2, 1], [1, 1, 1, 1], [3, 2, 1, 2], [1, 1, 2, 0]] if weighted else None
    oracle = _exact_allocations(counts, sizes, lower, upper, weights or [[1] * 4] * 4)
    charged = []
    sampler = CapacityMass(counts, sizes, lower, upper,
                           probabilities=weights, charge_cells=charged.append)
    assert charged == [16]  # Three active cards plus base, with dimensions (2, 1, 2).
    assert exp(sampler.log_mass) == pytest.approx(sum(oracle.values()))

    # Sampling order is lexicographic by the actual receiver tuples per card.
    def traversal_order(rows):
        return tuple(tuple(seat for seat, count in enumerate(delta) for _ in range(count)) for delta in rows)

    by_first = Counter()
    for rows, mass in oracle.items():
        by_first[rows[0]] += mass
    preceding = 0
    for delta in sorted(by_first, key=lambda first: traversal_order((first,))):
        mass = by_first[delta]
        draw = sampler.draw(FixedQuantile((preceding + mass / 2) / sum(by_first.values())))
        assert tuple(draw[0]) == delta
        assert tuple(map(tuple, draw)) in oracle
        preceding += mass


def test_large_capacity_mass_and_small_weights_remain_finite():
    counts = [1] * 36
    sizes = (10, 9, 9, 8)
    upper = np.ones((len(counts), 4), dtype=int)
    charged = []
    weight = 1e-100
    sampler = CapacityMass(counts, sizes, np.zeros_like(upper), upper,
                           probabilities=np.full_like(upper, weight, dtype=float), charge_cells=charged.append)
    expected = comb(36, 10) * comb(26, 9) * comb(17, 9)
    assert sampler.log_mass == pytest.approx(log(expected) + 36 * log(weight))
    assert charged == [37 * 10 * 10 * 9]
    drawn = sampler.draw(Random(1))
    np.testing.assert_array_equal(drawn.sum(axis=0), sizes)
    np.testing.assert_array_equal(drawn.sum(axis=1), counts)


def test_no_mass_when_available_copy_weight_is_zero():
    upper = np.ones((1, 4), dtype=int)
    sampler = CapacityMass([1], [1, 0, 0, 0], np.zeros_like(upper), upper,
                           probabilities=[[0, 1, 1, 1]], charge_cells=lambda _: pytest.fail("no table needed"))
    assert sampler.log_mass == -np.inf
    with pytest.raises(ValueError, match="no positive-mass"):
        sampler.draw(Random(0))


def test_rejects_at_charge_before_allocating_table(monkeypatch):
    upper = np.ones((3, 4), dtype=int)

    class LimitReached(Exception):
        pass

    def charge(cells):
        assert cells == 16
        raise LimitReached

    def cause_failure(*args, **kwargs):
        pytest.fail("must reject charge before allocating DP storage")

    monkeypatch.setattr(np, "full", cause_failure)
    with pytest.raises(LimitReached):
        CapacityMass([1, 1, 1], [1, 1, 1, 0], np.zeros_like(upper), upper,
                     probabilities=None, charge_cells=charge)
