from collections import Counter
from itertools import product
import json
from math import log, prod
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from dev.s176.capacity_mass import CapacityMass
from dev.s176.independent_worlds import CapacityWorlds, IndependentWorldReference, _integer_rows
from dev.s176.proposal_truth import main, proposal_likelihood
from server.scripts.belief_debug import _inputs_for_fields, refusals_of, room_log_decision, truth_counts
from shengji.ai.belief_numpy import decode_snapshot


def miniature():
    counts, sizes = (2, 1, 1), (2, 2, 0, 0)
    weights = ((2, 3, 0, 0), (4, 1, 0, 0), (1, 2, 0, 0))
    low = np.zeros((3, 4), dtype=int)
    high = np.full((3, 4), 2, dtype=int)
    # Omit both copies going to receiver 1, and partition the other deals
    # according to whether receiver 0 holds one copy or the pair.
    cases = []
    for n in (1, 2):
        a, b = low.copy(), high.copy()
        a[0, 0] = b[0, 0] = n
        cases.append(CapacityMass(counts, sizes, a, b, probabilities=weights, charge_cells=lambda _: None))
    position = SimpleNamespace(counts=counts, sizes=sizes,
                               world=lambda allocation: allocation if allocation[1, 0] else None)
    sampler = SimpleNamespace(position=position, _cases=cases, case_logs=[c.log_mass for c in cases])
    return sampler, weights


def test_count_and_labelled_probabilities_reconcile_labelled_enumeration():
    sampler, weights = miniature()
    physical_weights = {}
    count_weights = Counter()
    excluded = None
    for places in product(range(2), repeat=4):
        if places.count(0) != 2:
            continue
        groups = places[:2], places[2:3], places[3:]
        allocation = tuple(tuple(g.count(r) for r in range(4)) for g in groups)
        if allocation[0][0] == 0:
            excluded = allocation
            continue
        weight = prod(weights[c][r] for c, group in enumerate(groups) for r in group)
        physical_weights[allocation] = weight
        count_weights[allocation] += weight

    total = sum(count_weights.values())
    supported = set()
    for allocation, weight in count_weights.items():
        result = proposal_likelihood(sampler, allocation)
        assert result.count_log_probability == pytest.approx(log(weight / total))
        assert result.labelled_log_probability == pytest.approx(log(physical_weights[allocation] / total))
        assert result.positive_mass_case == allocation[0][0] - 1
        assert result.residual_history_passes == bool(allocation[1][0])
        supported.add(result.residual_history_passes)
    assert supported == {False, True}

    result = proposal_likelihood(sampler, excluded)
    assert result.count_log_probability == result.labelled_log_probability == -np.inf
    assert result.positive_mass_case is None and result.residual_history_passes


def test_bad_allocations_and_overlapping_cases_refuse():
    sampler, _ = miniature()
    allocation = np.array([[2, 0, 0, 0], [0, 1, 0, 0], [0, 1, 0, 0]])
    for invalid in (allocation.astype(float), allocation[:, :3], [[0] * 4] * 3):
        with pytest.raises(ValueError, match="conserve"):
            proposal_likelihood(sampler, invalid)
    sampler._cases.append(sampler._cases[-1])
    sampler.case_logs.append(sampler.case_logs[-1])
    with pytest.raises(ValueError, match="multiple"):
        proposal_likelihood(sampler, allocation)


def test_wbgh_recorded_truth_matches_the_exact_small_deal_reference(capsys):
    log_path = Path.home() / "Projects/shengji/logs/WBGH.jsonl"
    if not log_path.is_file():
        pytest.skip("requires the existing WBGH fixture")
    rnd, seat, fields = room_log_decision(log_path, 5, 56)
    refusals = refusals_of(fields)
    options = dict(declarations=fields.get("belief_declarations") == 1)
    truth = truth_counts(rnd, seat, _inputs_for_fields(rnd, seat, fields))
    truth_key = tuple(map(tuple, truth.tolist()))
    sampler = CapacityWorlds(rnd, seat, refusals, marginals=decode_snapshot(fields["belief_snapshot"]), **options)
    reference = IndependentWorldReference(rnd, seat, refusals, **options)
    assert reference.case_masses == (420, 1176, 66, 102)
    weights = _integer_rows(sampler.position.projected)

    def label_weight(allocation):
        return prod(p ** n for row, w in zip(allocation, weights, strict=True)
                    for p, n in zip(w, row, strict=True) if n)

    total = truth_mass = 0
    for case in reference._cases:
        for ticket in range(case.mass):
            allocation = case.allocation_at(ticket)
            weight = label_weight(allocation)
            total += weight
            if allocation == truth_key:
                truth_mass += weight
    assert truth_mass > 0
    result = proposal_likelihood(sampler, truth)
    assert result.residual_history_passes
    assert result.count_log_probability == pytest.approx(log(truth_mass / total))
    assert result.labelled_log_probability == pytest.approx(log(label_weight(truth_key) / total))

    main(["--log", str(log_path), "--round", "5", "--ply", "56", "--prior", "snapshot"])
    report = json.loads(capsys.readouterr().out)
    assert (report["room"], report["round"], report["ply"]) == ("WBGH", 5, 56)
    assert report["prior"] == "snapshot" and len(report["snapshot_sha256"]) == 64
    assert report["scope"] == "pre-residual proposal"
    assert report["copies"] == truth.sum() and report["cases"] == report["positive_mass_cases"] == 4
    assert report["positive_mass_case"] == result.positive_mass_case
    assert report["positive_proposal_support"] and report["residual_history_passes"]
    assert report["count_log_probability"] == result.count_log_probability
    assert report["labelled_log_probability"] == result.labelled_log_probability
