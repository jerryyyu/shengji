"""Independent physical-deal reference worlds for small, recorded Shengji positions."""
from bisect import bisect_right
from dataclasses import dataclass
from itertools import accumulate
from math import exp, gcd, isfinite
from operator import index

import numpy as np

from dev.s176.capacity_mass import CapacityMass
from dev.s176.case_mass import BoundedDeals
from dev.s176.legal_fallback import MAX_RESIDUAL_COPIES
from dev.s176.refusal_cases import refusal_cases
from shengji.ai.belief_numpy import _codes, belief_memory, decision_inputs, draw_mask
from shengji.ai.history_legality import (
    _current_caps_hold, draw_constraints, first_throw_violation, first_violation, follow_events, throw_events,
)
from shengji.ai.belief_constraints import RefusalReplay
from shengji.ai.refusal import plays_since
from shengji.train.belief_seq import project_sizes


@dataclass
class ReferenceBatch:
    worlds: list
    requested: int
    attempts: int

    @property
    def independent_draws(self):
        return len(self.worlds)

    @property
    def shortfall(self):
        return self.requested - self.independent_draws


def _integer_rows(probabilities):
    """Represent each binary-float row exactly in integer units.

    Every deal uses the same number of copies of a given card, so rescaling an
    entire row cancels when its probability is normalized across legal deals.
    """
    result = []
    for row in probabilities:
        ratios = [float(value).as_integer_ratio() for value in row]
        common = max(denominator for _, denominator in ratios)
        weights = [numerator * (common // denominator) for numerator, denominator in ratios]
        divisor = gcd(*weights) or 1
        result.append(tuple(weight // divisor for weight in weights))
    return result


class _WorldPosition:
    """Shared public bounds, projected prior and final history checks for both draws."""

    def __init__(self, rnd, seat, refusals, declarations, marginals, model=None):
        self._ordering = rnd.ordering
        self._own_hand = tuple(rnd.hands[seat])
        self.seat = seat
        refusals = tuple(refusals)
        memory = belief_memory(rnd, seat, refusals, declarations=declarations)
        self._memory = memory
        inputs = decision_inputs(rnd, seat, refusals, mem=memory)
        counts = inputs["n_c"]
        self._follows = follow_events(rnd, seat)
        self._throws = throw_events(rnd)
        self._replays = []
        for notice in refusals:
            later = plays_since(rnd, notice.trick_index)
            plays = tuple(tuple(later[s].elements()) for s in range(4))
            self._replays.append(RefusalReplay(notice, plays, self._ordering))
        self.constraints = draw_constraints(rnd, seat, self._follows)
        mask = draw_mask(inputs, rnd, seat, self.constraints)
        self.current_trick = len(rnd.history)
        self._known = inputs["K"]
        hidden_kitty = inputs["M"][:, 3].any() or inputs["sizes"][3]
        self._own_kitty = None if hidden_kitty else tuple(rnd.buried)
        self.snapshot = None
        if model is not None:
            if marginals is not None:
                raise ValueError("choose a model or recorded marginals")
            from shengji.ai.belief_numpy import decode_snapshot, encode_snapshot
            self.snapshot = encode_snapshot(model.marginals(inputs))
            marginals = decode_snapshot(self.snapshot)
        self.projected = None
        if marginals is not None:
            probabilities = np.asarray(marginals, dtype=float)
            if (probabilities.shape != mask.shape or not np.isfinite(probabilities).all()
                    or (probabilities < 0).any()):
                raise ValueError("invalid copy marginals")
            self.projected = project_sizes(probabilities, counts, inputs["sizes"], mask)
        self.counts = counts
        self.sizes = inputs["sizes"]
        self.cases = refusal_cases(rnd, seat, refusals, inputs, mask)

    def world(self, allocation, on_reject=None):
        held = self._known + allocation
        codes = _codes()
        receivers = [np.repeat(codes, counts).tolist() for counts in held.T]
        hands = [None] * 4
        hands[self.seat] = list(self._own_hand)
        for rel in (1, 2, 3):
            hands[(self.seat + rel) % 4] = receivers[rel - 1]
        if not _current_caps_hold(hands, self.seat, self._memory, self._ordering):
            if on_reject:
                on_reject("history_cap_rejected")
            return None
        bad = first_violation(self._follows, hands, self._ordering)
        if bad is not None:
            if on_reject:
                on_reject("history_rejections", self.current_trick - self._follows[bad].trick)
            return None
        if first_throw_violation(self._throws, hands, self._ordering) is not None:
            if on_reject:
                on_reject("history_throw_rejections")
            return None
        if not all(replay.accepts(hands) for replay in self._replays):
            if on_reject:
                on_reject("refusal_rejections")
            return None
        kitty = receivers[3] if self._own_kitty is None else list(self._own_kitty)
        return hands, kitty


class IndependentWorldReference:
    """Count physical deals once; draw with replacement and reject by engine replay."""

    def __init__(self, rnd, seat, refusals, *, declarations, marginals=None, max_states=100_000):
        position = _WorldPosition(rnd, seat, refusals, declarations, marginals)
        if position.counts.sum() > MAX_RESIDUAL_COPIES:
            raise ValueError("position exceeds the small-deal reference limit")
        self._position = position
        weights = None if position.projected is None else _integer_rows(position.projected)
        states_left = index(max_states)

        def charge_state():
            nonlocal states_left
            if states_left <= 0:
                raise ValueError("reference exceeded its exact completion state limit")
            states_left -= 1

        self._cases = tuple(
            BoundedDeals(position.counts, position.sizes, low, high, copy_weights=weights, charge_state=charge_state)
            for low, high in position.cases
        )
        self.case_masses = tuple(case.mass for case in self._cases)
        self._ends = tuple(accumulate(self.case_masses))
        self.mass = sum(self.case_masses)

    def world_at(self, ticket):
        """Decode one unit of physical-deal mass; return None if the full history rejects it."""
        ticket = index(ticket)
        if not 0 <= ticket < self.mass:
            raise IndexError("ticket outside the bounded physical-deal mass")
        i = bisect_right(self._ends, ticket)
        start = self._ends[i - 1] if i else 0
        return self._position.world(self._cases[i].allocation_at(ticket - start))

    def draw(self, rng, *, worlds, max_attempts):
        """Spend one fresh global ticket per attempt, including after a rejection."""
        if not self.mass:
            raise ValueError("no physical deal satisfies the compiled bounds")
        return _draw_batch(lambda: self.world_at(rng.randrange(self.mass)), worlds, max_attempts)


def _draw_batch(propose, worlds, max_attempts):
    worlds, max_attempts = index(worlds), index(max_attempts)
    if worlds < 0 or max_attempts < 0:
        raise ValueError("world count and attempt limit must be nonnegative")
    batch = ReferenceBatch([], worlds, 0)
    while batch.independent_draws < worlds and batch.attempts < max_attempts:
        batch.attempts += 1
        world = propose()
        if world is not None:
            batch.worlds.append(world)
    return batch


class CapacityWorlds:
    """Draw from disjoint bounded cases using floating-point completion masses."""

    def __init__(self, rnd, seat, refusals, *, declarations, marginals=None, max_cells=4_000_000,
                 model=None, check_budget=None):
        self.position = position = _WorldPosition(rnd, seat, refusals, declarations, marginals, model)
        self.cells = 0
        max_cells = index(max_cells)

        def charge_cells(count):
            if self.cells + count > max_cells:
                raise ValueError("capacity tables exceed the cell budget")
            self.cells += count

        self._cases = [
            CapacityMass(position.counts, position.sizes, low, high,
                         probabilities=position.projected, charge_cells=charge_cells, check_budget=check_budget)
            for low, high in position.cases
        ]
        self.case_logs = [case.log_mass for case in self._cases]
        peak = max(self.case_logs, default=float("-inf"))
        if not isfinite(peak):
            raise ValueError("no positive-mass deal satisfies the compiled bounds")
        positive = [(case, exp(case.log_mass - peak)) for case in self._cases]
        self._choices = [case for case, weight in positive if weight > 0]
        self._ends = list(accumulate(weight for _, weight in positive if weight > 0))

    def draw(self, rng, *, worlds, max_attempts, check_budget=None, on_reject=None):
        def propose():
            if check_budget is not None:
                check_budget()
            case = rng.choices(self._choices, cum_weights=self._ends, k=1)[0]
            return self.position.world(case.draw(rng), on_reject)

        return _draw_batch(propose, worlds, max_attempts)


def main():
    """Report evidence delivery on one saved decision."""
    import argparse
    import json
    from random import Random

    from server.scripts.belief_debug import refusals_of, room_log_decision
    from shengji.ai.belief_numpy import decode_snapshot

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", required=True)
    parser.add_argument("--round", required=True, type=int, dest="round_number")
    parser.add_argument("--ply", required=True, type=int)
    parser.add_argument("--prior", choices=("snapshot", "flat"), required=True)
    parser.add_argument("--method", choices=("reference", "capacity"), default="reference")
    parser.add_argument("--worlds", required=True, type=int)
    parser.add_argument("--max-attempts", required=True, type=int)
    args = parser.parse_args()
    rnd, seat, record = room_log_decision(args.log, args.round_number, args.ply)
    p = decode_snapshot(record["belief_snapshot"]) if args.prior == "snapshot" else None
    cls = CapacityWorlds if args.method == "capacity" else IndependentWorldReference
    sampler = cls(rnd, seat, refusals_of(record), marginals=p,
                  declarations=record.get("belief_declarations") == 1)
    batch = sampler.draw(Random(record["belief_seed"]), worlds=args.worlds, max_attempts=args.max_attempts)
    masses = ({"bounded_case_log_masses": [x if isfinite(x) else None for x in sampler.case_logs],
               "cells": sampler.cells}
              if args.method == "capacity" else {"bounded_case_masses": sampler.case_masses})
    print(json.dumps({"round": args.round_number, "ply": args.ply, "seat": seat,
                      "prior": args.prior, **masses,
                      "requested": batch.requested, "attempts": batch.attempts,
                      "independent_draws": batch.independent_draws, "shortfall": batch.shortfall}))


if __name__ == "__main__":
    main()
