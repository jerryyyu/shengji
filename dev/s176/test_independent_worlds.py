from collections import Counter
from fractions import Fraction
from itertools import product
from pathlib import Path
from random import Random

import numpy as np
import pytest

from dev.s176.case_mass import BoundedDeals
from dev.s176.independent_worlds import IndependentWorldReference, _integer_rows
from server.scripts.belief_debug import refusals_of, room_log_decision, _unknown_counts
from shengji.ai.belief_numpy import decode_snapshot
from shengji.train.belief_seq import project_sizes


def test_integer_weights_and_each_ticket_match_exhaustive_copy_placements():
    projected = [[0.125, 0.375], [0.5, 0.5]]
    assert _integer_rows(projected) == [(1, 3), (1, 1)]
    case = BoundedDeals([2, 1], [2, 1], [[0, 0], [0, 0]], [[2, 2], [1, 1]],
                        copy_weights=_integer_rows(projected))
    expected = Counter()
    for a, b, c in product(range(2), repeat=3):
        if [a, b, c].count(0) == 2:
            allocation = tuple(tuple(seats.count(j) for j in range(2))
                               for seats in ((a, b), (c,)))
            expected[allocation] += (1, 3)[a] * (1, 3)[b]
    assert case.mass == 7
    assert Counter(case.allocation_at(t) for t in range(case.mass)) == expected


def test_rejected_ticket_draws_again_globally_and_shortfall_counts_only_accepts():
    class Tickets:
        def __init__(self, tickets):
            self.tickets = iter(tickets)

        def randrange(self, stop):
            assert stop == 7
            return next(self.tickets)

    reference = object.__new__(IndependentWorldReference)
    reference.mass = 7
    reference.world_at = lambda t: None if t == 0 else t
    batch = reference.draw(Tickets([0, 4, 0, 4]), worlds=3, max_attempts=4)
    assert batch.worlds == [4, 4]
    assert (batch.independent_draws, batch.attempts, batch.shortfall) == (2, 4, 1)


def _position(room, number, ply):
    log = Path.home() / "Projects" / "shengji" / "logs" / f"{room}.jsonl"
    if not log.exists():
        pytest.skip("requires the saved R55 control")
    rnd, seat, fields = room_log_decision(log, number, ply)
    return rnd, seat, fields, dict(declarations=fields.get("belief_declarations") == 1)


def test_wbgh_case_weighting_reaches_the_engine_and_matches_the_stored_snapshot():
    rnd, seat, fields, options = _position("WBGH", 5, 56)
    notices = refusals_of(fields)
    uniform = IndependentWorldReference(rnd, seat, notices, **options)
    assert uniform.case_masses == (420, 1176, 66, 102)
    with pytest.raises(ValueError, match="state limit"):
        IndependentWorldReference(rnd, seat, notices, max_states=1, **options)
    weighted = IndependentWorldReference(rnd, seat, notices,
                                         marginals=decode_snapshot(fields["belief_snapshot"]), **options)
    assert len(weighted.case_masses) == 4
    # Enumerate the flat physical deals, independently evaluate their product
    # weights, and classify each by the first outstanding diamond witness.
    from shengji.ai.belief_numpy import belief_memory, decision_inputs, draw_mask
    from shengji.ai.history_legality import draw_constraints

    inp = decision_inputs(rnd, seat, notices, mem=belief_memory(rnd, seat, notices, **options))
    mask = draw_mask(inp, rnd, seat, draw_constraints(rnd, seat))
    q = project_sizes(decode_snapshot(fields["belief_snapshot"]), inp["n_c"], inp["sizes"], mask)
    rows = np.flatnonzero(inp["n_c"])
    weights = [[Fraction(float(x)) for x in q[row]] for row in rows]
    case_counts = Counter()
    case_weight = Counter()
    for t in range(uniform.mass):
        hands, kitty = uniform.world_at(t)
        witness = next((holder, code) for code in ("DA", "DK") for holder in (1, 2)
                       if code in hands[holder])
        case_counts[witness] += 1
        free = _unknown_counts(hands, kitty, seat, inp)
        weight = Fraction(1)
        for row, row_weights in zip(rows, weights):
            for j in range(4):
                weight *= row_weights[j] ** int(free[row, j])
        case_weight[witness] += weight
    witness_order = [(1, "DA"), (2, "DA"), (1, "DK"), (2, "DK")]
    assert tuple(case_counts[w] for w in witness_order) == uniform.case_masses
    total = sum(case_weight.values())
    assert [case_weight[w]/total for w in witness_order] == [
        Fraction(m, weighted.mass) for m in weighted.case_masses]
    batch = weighted.draw(Random(123), worlds=64, max_attempts=64)
    assert (batch.independent_draws, batch.attempts, batch.shortfall) == (64, 64, 0)


def test_named_previous_fill_root_supplies_64_independent_worlds():
    rnd, seat, fields, options = _position("9ZY7", 40, 61)
    assert fields["history_fill_worlds"] == 41
    ref = IndependentWorldReference(rnd, seat, refusals_of(fields),
                                    marginals=decode_snapshot(fields["belief_snapshot"]), **options)
    batch = ref.draw(Random(fields["belief_seed"]), worlds=64, max_attempts=64)
    assert batch.independent_draws == batch.attempts == 64 and batch.shortfall == 0
    assert all(hands[2].count("LJ") == 1 and hands[3].count("BJ") == 2
               for hands, kitty in batch.worlds)


def test_capacity_cases_match_reference_and_deliver_independent_draws():
    from dev.s176.independent_worlds import CapacityWorlds

    rnd, seat, record, options = _position("WBGH", 5, 56)
    notices = refusals_of(record)
    options["marginals"] = decode_snapshot(record["belief_snapshot"])
    ref = IndependentWorldReference(rnd, seat, notices, **options)
    sampler = CapacityWorlds(rnd, seat, notices, **options)
    predicted = np.exp(sampler.case_logs - np.logaddexp.reduce(sampler.case_logs))
    assert predicted == pytest.approx([m / ref.mass for m in ref.case_masses])
    with pytest.raises(ValueError, match="cell budget"):
        CapacityWorlds(rnd, seat, notices, max_cells=sampler.cells - 1, **options)
    batch = sampler.draw(Random(record["belief_seed"]), worlds=1024, max_attempts=1024)
    assert (batch.independent_draws, batch.attempts, batch.shortfall) == (1024, 1024, 0)
    observed = sum("DA" in hands[1] for hands, kitty in batch.worlds) / 1024
    assert abs(observed - predicted[0]) < 0.035


def test_capacity_draw_reaches_early_position_beyond_reference_limit():
    from dev.s176.independent_worlds import CapacityWorlds

    rnd, seat, record, options = _position("WBGH", 5, 0)
    sampler = CapacityWorlds(rnd, seat, refusals_of(record),
                             marginals=decode_snapshot(record["belief_snapshot"]), **options)
    assert sampler.position.counts.sum() == 74
    batch = sampler.draw(Random(record["belief_seed"]), worlds=64, max_attempts=64)
    assert (batch.independent_draws, batch.attempts, batch.shortfall) == (64, 64, 0)
    assert all(hands[seat] == rnd.hands[seat] and kitty == rnd.buried for hands, kitty in batch.worlds)
