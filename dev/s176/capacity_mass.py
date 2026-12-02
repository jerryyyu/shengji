"""Log partition and conditional draws for bounded hidden card allocations."""

from itertools import combinations_with_replacement
from math import exp, fsum, log, prod
from operator import index

import numpy as np


class CapacityMass:
    """Weight each labelled physical deal by its product of copy weights."""

    def __init__(self, counts, sizes, lower, upper, *, probabilities, charge_cells, check_budget=None):
        self._counts = tuple(map(index, counts))
        self._sizes = tuple(map(index, sizes))
        shape = (len(self._counts), 4)
        lower, upper = np.asarray(lower), np.asarray(upper)
        if (len(self._sizes) != 4 or min(self._sizes) < 0
                or any(n not in (0, 1, 2) for n in self._counts)):
            raise ValueError("invalid card counts or receiver sizes")
        if (lower.shape != shape or upper.shape != shape
                or lower.dtype.kind not in "iu" or upper.dtype.kind not in "iu"
                or (lower < 0).any()):
            raise ValueError("invalid copy bounds")
        if probabilities is None:
            log_weights = np.zeros(shape)
        else:
            weights = np.asarray(probabilities, dtype=np.float64)
            if weights.shape != shape or not np.isfinite(weights).all() or (weights < 0).any():
                raise ValueError("expected finite nonnegative copy weights")
            log_weights = np.full(shape, -np.inf)
            np.log(weights, where=weights > 0, out=log_weights)

        self.log_mass = -np.inf
        if ((lower > upper).any() or sum(self._counts) != sum(self._sizes)
                or any(n < sum(row) for n, row in zip(self._counts, lower, strict=True))):
            return

        omitted = max(range(4), key=self._sizes.__getitem__)
        self._tracked = tuple(seat for seat in range(4) if seat != omitted)
        self._active = tuple(row for row, n in enumerate(self._counts) if n)
        array_shape = tuple(self._sizes[seat] + 1 for seat in self._tracked)
        self._options = []
        for row in self._active:
            options = []
            for receivers in combinations_with_replacement(range(4), self._counts[row]):
                delta = tuple(receivers.count(seat) for seat in range(4))
                if any(lo > n or n > min(hi, size)
                       for lo, n, hi, size in zip(lower[row], delta, upper[row], self._sizes, strict=True)):
                    continue
                weight = sum(float(log_weights[row, seat]) for seat in receivers)
                if np.isfinite(weight):
                    weight += log(2) if len(set(receivers)) == 2 else 0.0
                    options.append((delta, weight))
            if not options:
                return
            self._options.append(tuple(options))

        charge_cells((len(self._active) + 1) * prod(array_shape))
        self._tables = np.full((len(self._active) + 1, *array_shape), -np.inf)
        self._tables[-1, 0, 0, 0] = 0.0
        axes = np.ogrid[tuple(slice(n) for n in array_shape)]
        tracked_total = axes[0] + axes[1] + axes[2]
        suffix_copies = 0
        for layer in reversed(range(len(self._active))):
            if check_budget is not None:
                check_budget()
            suffix_copies += self._counts[self._active[layer]]
            table = self._tables[layer]
            successor = self._tables[layer + 1]
            for delta, weight in self._options[layer]:
                increments = tuple(delta[seat] for seat in self._tracked)
                dest = tuple(slice(n, None) for n in increments)
                source = tuple(slice(None, -n if n else None) for n in increments)
                target = table[dest]
                np.logaddexp(target, successor[source] + weight, out=target)
            # The omitted receiver's room is fixed by the suffix supply and
            # the room left across the other receivers.
            table[(tracked_total > suffix_copies)
                  | (tracked_total < suffix_copies - self._sizes[omitted])] = -np.inf

        self.log_mass = float(self._tables[0][tuple(self._sizes[seat] for seat in self._tracked)])

    def draw(self, rng):
        """Generate one count allocation with conditional suffix weights."""
        if not np.isfinite(self.log_mass):
            raise ValueError("no positive-mass physical deal")
        result = np.zeros((len(self._counts), 4), dtype=np.int64)
        remaining = self._sizes
        for layer, row in enumerate(self._active):
            choices = []
            for delta, weight in self._options[layer]:
                after = tuple(left - n for left, n in zip(remaining, delta, strict=True))
                if min(after) < 0:
                    continue
                mass = weight + self._tables[layer + 1][tuple(after[seat] for seat in self._tracked)]
                if np.isfinite(mass):
                    choices.append((delta, after, mass))
            largest = max(mass for _, _, mass in choices)
            weights = [exp(mass - largest) for _, _, mass in choices]
            ticket = rng.random() * fsum(weights)
            chosen = choices[weights.index(1.0)]
            for choice, weight in zip(choices, weights, strict=True):
                if weight == 0:
                    continue
                chosen = choice
                ticket -= weight
                if ticket < 0:
                    break
            delta, remaining, _ = chosen
            result[row] = delta
        return result
