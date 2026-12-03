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
    # A unique allocation can differ from its normalizer by log-sum roundoff.
    count_log = min(0.0, log_mass - log_normalizer)
    splits = sum(row.count(1) == 2 for row in rows)
    return ProposalLikelihood(count_log, count_log - splits * log(2), case_index,
                              position.world(allocation) is not None)


def main(argv=None):
    import argparse
    from hashlib import sha256
    import json
    from pathlib import Path

    from dev.s176.independent_worlds import CapacityWorlds
    from server.scripts.belief_debug import _inputs_for_fields, refusals_of, room_log_decision, truth_counts
    from shengji.ai.belief_numpy import decode_snapshot

    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--log", required=True, type=Path)
    parser.add_argument("--round", required=True, type=int, dest="round_number")
    parser.add_argument("--ply", required=True, type=int)
    parser.add_argument("--prior", choices=("snapshot", "flat"), default="snapshot")
    args = parser.parse_args(argv)
    rnd, seat, record = room_log_decision(args.log, args.round_number, args.ply)
    snapshot_digest = None
    marginals = None
    if args.prior == "snapshot":
        snapshot = record["belief_snapshot"]
        marginals = decode_snapshot(snapshot)
        snapshot_digest = sha256(json.dumps(snapshot, sort_keys=True, separators=(",", ":"),
                                            allow_nan=False).encode()).hexdigest()
    sampler = CapacityWorlds(rnd, seat, refusals_of(record), marginals=marginals,
                             declarations=record.get("belief_declarations") == 1)
    truth = truth_counts(rnd, seat, _inputs_for_fields(rnd, seat, record))
    result = proposal_likelihood(sampler, truth)
    support = result.positive_mass_case is not None
    report = dict(
        scope="pre-residual proposal", room=args.log.stem, round=args.round_number, ply=args.ply, seat=seat,
        prior=args.prior, snapshot_sha256=snapshot_digest, copies=int(truth.sum()),
        cases=len(sampler.case_logs), positive_mass_cases=sum(map(isfinite, sampler.case_logs)),
        positive_mass_case=result.positive_mass_case, positive_proposal_support=support,
        count_log_probability=result.count_log_probability if support else None,
        labelled_log_probability=result.labelled_log_probability if support else None,
        residual_history_passes=result.residual_history_passes,
    )
    print(json.dumps(report, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
