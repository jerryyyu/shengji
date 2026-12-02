"""Uniform physical-deal reference for small bounded card allocation problems."""
from functools import cache
from itertools import combinations_with_replacement
from operator import index


class BoundedDeals:
    """Index distinct physical deals inside one case, before residual replay.

    A split pair has two assignments of the distinguishable physical copies.
    Both yield the same row of card counts.
    """

    def __init__(self, counts, sizes, lower, upper):
        counts = tuple(map(index, counts))
        self.sizes = tuple(map(index, sizes))
        if not self.sizes or min(self.sizes) < 0 or any(n not in (0, 1, 2) for n in counts):
            raise ValueError("invalid receiver sizes or free card counts")
        if len(lower) != len(counts) or len(upper) != len(counts):
            raise ValueError("expected one bounds row per card code")
        rows = []
        for n, low, high in zip(counts, lower, upper, strict=True):
            low, high = tuple(map(index, low)), tuple(map(index, high))
            if len(low) != len(self.sizes) or len(high) != len(self.sizes) or min(low) < 0:
                raise ValueError("invalid receiver bounds")
            options = []
            for seats in combinations_with_replacement(range(len(self.sizes)), n):
                delta = tuple(seats.count(j) for j in range(len(self.sizes)))
                if all(lo <= d <= hi for lo, d, hi in zip(low, delta, high)):
                    multiplicity = 2 if n == 2 and seats[0] != seats[1] else 1
                    options.append((delta, multiplicity))
            rows.append(tuple(options))

        rows = tuple(rows)
        self._rows = rows

        @cache
        def suffix_mass(row, remaining):
            if row == len(rows):
                return int(not any(remaining))
            total = 0
            for delta, multiplicity in rows[row]:
                left = tuple(a - b for a, b in zip(remaining, delta))
                if min(left) >= 0:
                    total += multiplicity * suffix_mass(row + 1, left)
            return total

        self._suffix_mass = suffix_mass
        self.mass = suffix_mass(0, self.sizes) if sum(counts) == sum(self.sizes) else 0

    def allocation_at(self, ticket):
        """Map a uniform integer below mass to a copy-count allocation."""
        ticket = index(ticket)
        if not 0 <= ticket < self.mass:
            raise IndexError("ticket outside the case mass")
        remaining = self.sizes
        result = []
        for row, options in enumerate(self._rows):
            for delta, multiplicity in options:
                left = tuple(a - b for a, b in zip(remaining, delta))
                if min(left) < 0:
                    continue
                width = multiplicity * self._suffix_mass(row + 1, left)
                if ticket < width:
                    ticket //= multiplicity
                    result.append(delta)
                    remaining = left
                    break
                ticket -= width
        return tuple(result)
