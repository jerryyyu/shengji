"""Measure two delivered draws against one frozen receiver target at a saved decision."""
import argparse
from collections import Counter
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
from random import Random
from time import perf_counter
from types import SimpleNamespace

import numpy as np

from dev.s176.independent_worlds import CapacityWorlds
from dev.s176.proposal_truth import proposal_likelihood
from server.scripts import belief_debug as debug
from shengji.ai import belief_numpy as bn
from shengji.ai.declaration_pins import pin_prior_declarations
from shengji.ai.history_legality import (
    draw_constraints, first_throw_violation, first_violation, follow_events,
    sample_worlds_history_legal, throw_events,
)
from shengji.ai.mcbot import MCBot
from shengji.ai.memory import Memory
from shengji.ai.refusal import refusal_consistent
from shengji.train import pv_native
from shengji.train.data import deal_key

WORLDS = 64
SCHEMA = "s181-paired-fidelity-root-v4"


class FrozenMarginals:
    def __init__(self, probabilities):
        self.probabilities = probabilities

    def marginals(self, inputs):
        return self.probabilities


def _validity(rnd, seat, refusals, inp, worlds):
    follows, throws = follow_events(rnd, seat), throw_events(rnd)
    own = Counter(rnd.hands[seat])
    kitty_known = not (inp["M"][:, 3].any() or inp["sizes"][3])
    kitty = Counter(rnd.buried)
    invalid = 0
    distinct = set()
    for hands, buried in worlds:
        try:
            residual = debug._unknown_counts(hands, buried, seat, inp)
            valid = np.array_equal(residual.sum(axis=0), inp["sizes"])
        except (debug.BeliefDebugError, KeyError, IndexError):
            valid = False
        if (not valid or Counter(hands[seat]) != own or (kitty_known and Counter(buried) != kitty)
                or first_violation(follows, hands, rnd.ordering) is not None
                or first_throw_violation(throws, hands, rnd.ordering) is not None
                or not all(refusal_consistent(rnd, hands, refusal) for refusal in refusals)):
            invalid += 1
            continue
        distinct.add((tuple(tuple(sorted(hand)) for hand in hands), tuple(sorted(buried))))
    return invalid, len(distinct)


def _worlds_sha256(worlds):
    ordered = [([sorted(hand) for hand in hands], sorted(buried)) for hands, buried in worlds]
    return sha256(json.dumps(ordered, separators=(",", ":")).encode()).hexdigest()


def _arm(rnd, seat, refusals, target, truth, worlds, independent, padding, seconds, requested):
    if independent + padding != len(worlds) or len(worlds) > requested:
        raise ValueError("draw provenance disagrees with delivered worlds")
    invalid, distinct = _validity(rnd, seat, refusals, target.inp, worlds)
    complete = len(worlds) == requested and invalid == 0
    return dict(
        requested=requested, delivered=len(worlds), independent=independent,
        shortfall=requested - len(worlds), distinct_valid_worlds=distinct,
        invalid=invalid, padding=padding, draw_seconds=seconds, worlds_sha256=_worlds_sha256(worlds),
        draw_status="no_worlds" if independent == 0 else "short" if independent < requested else "complete",
        metrics=debug.draw_fidelity(target, worlds, seat, truth) if complete else None,
    )


def require_faithful_mode(native):
    if native and not pv_native.HAVE_NATIVE:
        raise ValueError("native faithful draw requested but its kernel is unavailable")


def compare(rnd, seat, recorded, max_attempts, *, worlds=WORLDS, faithful_native=False):
    require_faithful_mode(faithful_native)
    if type(worlds) is not int or worlds < 1 or type(max_attempts) is not int or max_attempts < 1:
        raise ValueError("expected positive integer world count and attempt limit")
    seed = recorded["belief_seed"]
    if type(seed) is not int or seed < 0:
        raise ValueError("expected a nonnegative recorded belief seed")
    probabilities = bn.decode_snapshot(recorded["belief_snapshot"])
    refusals = debug.refusals_of(recorded)
    declarations = recorded.get("belief_declarations") == 1
    constraints = draw_constraints(rnd, seat)

    start = perf_counter()
    faithful = bn.BeliefProposal(
        FrozenMarginals(probabilities), rnd, seat, refusals, seed=seed,
        batch=worlds, forbidden=constraints, declarations=declarations, faithful=True, native=faithful_native,
        condition_single_refusals=True, condition_accepted_throws=True,
    )
    sampler = MCBot(seed=seed)
    memory = Memory(rnd, seat, own_kitty=getattr(sampler, "BANKER_KITTY", True))
    if declarations:
        pin_prior_declarations(memory, rnd, seat)
    try:
        faithful_worlds, _, stats = sample_worlds_history_legal(
            sampler, rnd, seat, worlds, refusals, mem=memory,
            propose=faithful, constrain=True, throws=True, valid_fill=True,
        )
    except ValueError as exc:
        if str(exc) != "history-valid fill has no validated worlds":
            raise
        faithful_worlds = []
        stats = dict(history_valid_worlds=0, history_resampled_worlds=0)
    faithful_seconds = perf_counter() - start

    start = perf_counter()
    capacity = CapacityWorlds(rnd, seat, refusals, declarations=declarations, marginals=probabilities)
    draw = capacity.draw(Random(seed), worlds=worlds, max_attempts=max_attempts)
    capacity_seconds = perf_counter() - start

    # Score both delivered populations against the same pre-clause projected target.
    # A different target per arm would confound distribution shift with sampling error.
    inp = debug._inputs_for_fields(rnd, seat, recorded)
    target = SimpleNamespace(inp=inp, P=probabilities, Q=capacity.position.projected)
    truth = debug.truth_counts(rnd, seat, inp)
    control = _arm(
        rnd, seat, refusals, target, truth, faithful_worlds, stats["history_valid_worlds"],
        stats["history_resampled_worlds"], faithful_seconds, worlds,
    )
    candidate = _arm(
        rnd, seat, refusals, target, truth, draw.worlds, draw.independent_draws,
        0, capacity_seconds, worlds,
    )
    candidate["attempts"] = draw.attempts
    likelihood = proposal_likelihood(capacity, truth)
    supported = likelihood.positive_mass_case is not None
    candidate["true_deal_pre_replay"] = dict(
        count_log_probability=likelihood.count_log_probability if supported else None,
        labelled_log_probability=likelihood.labelled_log_probability if supported else None,
        hidden_copies=int(truth.sum()),
        residual_history_passes=likelihood.residual_history_passes,
    )
    delta = None
    if all(arm["independent"] == worlds and arm["metrics"] is not None for arm in (control, candidate)):
        delta = control["metrics"]["copy_weighted_tv"] - candidate["metrics"]["copy_weighted_tv"]
    return dict(
        schema=SCHEMA, seed=seed, seat=seat, deal_key=deal_key(rnd.deck),
        projected_q_sha256=sha256(np.asarray(target.Q, dtype="<f8").tobytes(order="C")).hexdigest(),
        capacity_max_attempts=max_attempts, faithful_native=faithful_native, faithful=control, capacity=candidate,
        faithful_minus_capacity_copy_weighted_tv=delta,
    )


def file_identity(stat: os.stat_result) -> tuple[int, int, int, int, int]:
    """A read may advance access time without changing the input."""
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--log-sha256", required=True)
    parser.add_argument("--round", type=int, dest="round_no", required=True)
    parser.add_argument("--ply", type=int, required=True)
    parser.add_argument("--max-attempts", type=int, required=True)
    parser.add_argument("--faithful-native", action="store_true")
    args = parser.parse_args(argv)
    with args.log.open("rb") as stream:
        stamp = file_identity(os.fstat(stream.fileno()))
        if file_digest(stream, "sha256").hexdigest() != args.log_sha256:
            raise ValueError("saved room log differs from the pinned input")
        rnd, seat, recorded = debug.room_log_decision(args.log, args.round_no, args.ply)
        if file_identity(args.log.stat()) != stamp:
            raise ValueError("saved room log changed during read")
    row = compare(rnd, seat, recorded, args.max_attempts, faithful_native=args.faithful_native)
    print(json.dumps(dict(row, room=args.log.stem, round=args.round_no, ply=args.ply,
                          log_sha256=args.log_sha256), sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
