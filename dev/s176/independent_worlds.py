"""Independent physical-deal reference worlds for small, recorded Shengji positions."""
from bisect import bisect_right
from dataclasses import dataclass
from itertools import accumulate
from math import gcd
from operator import index

import numpy as np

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


class IndependentWorldReference:
    """Count physical deals once; draw with replacement and reject by engine replay."""

    def __init__(self, rnd, seat, refusals, *, declarations, marginals=None, max_states=100_000):
        self._ordering = rnd.ordering
        self._own_hand = tuple(rnd.hands[seat])
        self.seat = seat
        refusals = tuple(refusals)
        memory = belief_memory(rnd, seat, refusals, declarations=declarations)
        self._memory = memory
        inputs = decision_inputs(rnd, seat, refusals, mem=memory)
        counts = inputs["n_c"]
        if counts.sum() > MAX_RESIDUAL_COPIES:
            raise ValueError("position exceeds the small-deal reference limit")
        self._follows = follow_events(rnd, seat)
        self._throws = throw_events(rnd)
        self._replays = []
        for notice in refusals:
            later = plays_since(rnd, notice.trick_index)
            plays = tuple(tuple(later[s].elements()) for s in range(4))
            self._replays.append(RefusalReplay(notice, plays, self._ordering))
        mask = draw_mask(inputs, rnd, seat, draw_constraints(rnd, seat, self._follows))
        self._known = inputs["K"]
        hidden_kitty = inputs["M"][:, 3].any() or inputs["sizes"][3]
        self._own_kitty = None if hidden_kitty else tuple(rnd.buried)
        weights = None
        if marginals is not None:
            probabilities = np.asarray(marginals, dtype=float)
            if (probabilities.shape != mask.shape or not np.isfinite(probabilities).all()
                    or (probabilities < 0).any()):
                raise ValueError("invalid copy marginals")
            projected = project_sizes(probabilities, counts, inputs["sizes"], mask)
            weights = _integer_rows(projected)
        states_left = index(max_states)

        def charge_state():
            nonlocal states_left
            if states_left <= 0:
                raise ValueError("reference exceeded its exact completion state limit")
            states_left -= 1

        self._cases = tuple(
            BoundedDeals(counts, inputs["sizes"], low, high, copy_weights=weights, charge_state=charge_state)
            for low, high in refusal_cases(rnd, seat, refusals, inputs, mask)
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
        held = self._known + self._cases[i].allocation_at(ticket - start)
        codes = _codes()
        receivers = [np.repeat(codes, counts).tolist() for counts in held.T]
        hands = [None] * 4
        hands[self.seat] = list(self._own_hand)
        for rel in (1, 2, 3):
            hands[(self.seat + rel) % 4] = receivers[rel - 1]
        if (not _current_caps_hold(hands, self.seat, self._memory, self._ordering)
                or first_violation(self._follows, hands, self._ordering) is not None
                or first_throw_violation(self._throws, hands, self._ordering) is not None
                or not all(replay.accepts(hands) for replay in self._replays)):
            return None
        kitty = receivers[3] if self._own_kitty is None else list(self._own_kitty)
        return hands, kitty

    def draw(self, rng, *, worlds, max_attempts):
        """Spend one fresh global ticket per attempt, including after a rejection."""
        worlds, max_attempts = index(worlds), index(max_attempts)
        if worlds < 0 or max_attempts < 0:
            raise ValueError("world count and attempt limit must be nonnegative")
        if not self.mass:
            raise ValueError("no physical deal satisfies the compiled bounds")
        batch = ReferenceBatch([], worlds, 0)
        while batch.independent_draws < worlds and batch.attempts < max_attempts:
            batch.attempts += 1
            world = self.world_at(rng.randrange(self.mass))
            if world is not None:
                batch.worlds.append(world)
        return batch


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
    parser.add_argument("--worlds", required=True, type=int)
    parser.add_argument("--max-attempts", required=True, type=int)
    args = parser.parse_args()
    rnd, seat, record = room_log_decision(args.log, args.round_number, args.ply)
    p = decode_snapshot(record["belief_snapshot"]) if args.prior == "snapshot" else None
    reference = IndependentWorldReference(rnd, seat, refusals_of(record), marginals=p,
                                          declarations=record.get("belief_declarations") == 1)
    batch = reference.draw(Random(record["belief_seed"]), worlds=args.worlds,
                           max_attempts=args.max_attempts)
    print(json.dumps({"round": args.round_number, "ply": args.ply, "seat": seat,
                      "prior": args.prior, "bounded_case_masses": reference.case_masses,
                      "requested": batch.requested, "attempts": batch.attempts,
                      "independent_draws": batch.independent_draws, "shortfall": batch.shortfall}))


if __name__ == "__main__":
    main()
