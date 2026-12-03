"""Evaluate an allocation's pre-replay likelihood under the capacity proposal."""

from dataclasses import dataclass
from math import fsum, isfinite, log

import numpy as np


@dataclass(frozen=True)
class ProposalLikelihood:
    count_log_probability: float
    labelled_log_probability: float
    positive_mass_case: int | None
    residual_history_passes: bool


def proposal_likelihood(sampler, allocation) -> ProposalLikelihood:
    """Score a free-copy allocation with the capacity sampler's exact case model.

    Count probability sums over every assignment of distinguishable free
    copies with these receiver counts. Labelled probability is for one such
    assignment. Both use natural logs and the pre-replay normalizer. Residual
    replay determines support after rejection, but its acceptance mass is
    outside this calculation.
    """
    position = sampler.position
    allocation = np.asarray(allocation)
    counts = np.asarray(position.counts)
    if (allocation.shape != (len(counts), 4) or allocation.dtype.kind not in "iu"
            or (allocation < 0).any() or (allocation > 2).any()
            or not np.array_equal(allocation.sum(axis=1), counts)
            or not np.array_equal(allocation.sum(axis=0), position.sizes)):
        raise ValueError("allocation must conserve free card copies and receiver sizes")
    rows = [tuple(row) for row in allocation.tolist()]

    log_mass = float("-inf")
    case_index = None
    for i, case in enumerate(sampler._cases):
        if not isfinite(case.log_mass):
            continue
        weights = []
        for row, options in zip(case._active, case._options, strict=True):
            for delta, weight in options:
                if rows[row] == delta:
                    weights.append(weight)
                    break
            else:
                break
        else:
            if case_index is not None:
                raise ValueError("allocation satisfies multiple positive-mass cases")
            case_index = i
            log_mass = fsum(weights)

    log_normalizer = float(np.logaddexp.reduce(sampler.case_logs))
    count_log = log_mass - log_normalizer
    splits = sum(row.count(1) == 2 for row in rows)
    return ProposalLikelihood(count_log, count_log - splits * log(2), case_index,
                              position.world(allocation) is not None)
