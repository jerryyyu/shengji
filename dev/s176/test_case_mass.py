from collections import Counter
from itertools import product

from dev.s176.case_mass import BoundedDeals


def test_case_masses_match_individual_physical_card_assignments():
    counts = (2, 1, 1)
    for lower_pair in ((0, 0, 0), (1, 0, 0)):
        for first_pair_cap in (0, 1, 2):
            lower = (lower_pair, (0, 0, 0), (0, 0, 0))
            upper = ((first_pair_cap, 2, 2), (1, 0, 1), (1, 1, 1))
            oracle = Counter()
            allocations = Counter()
            for first, second, third, fourth in product(range(3), repeat=4):
                by_code = ((first, second), (third,), (fourth,))
                if all(lo <= copies.count(j) <= hi for copies, lows, highs in
                       zip(by_code, lower, upper) for j, (lo, hi) in enumerate(zip(lows, highs))):
                    assignment = (first, second, third, fourth)
                    sizes = tuple(assignment.count(j) for j in range(3))
                    oracle[sizes] += 1
                    rows = tuple(tuple(hand.count(j) for j in range(3)) for hand in by_code)
                    allocations[(sizes, rows)] += 1
            for a in range(5):
                for b in range(5-a):
                    sizes = (a, b, 4-a-b)
                    case = BoundedDeals(counts, sizes, lower, upper)
                    assert case.mass == oracle[sizes]
                    tickets = Counter(case.allocation_at(i) for i in range(case.mass))
                    assert tickets == {rows: n for (s, rows), n in allocations.items() if s == sizes}
