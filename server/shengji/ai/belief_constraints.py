"""Public copy-count constraints for accepted multi-component leads."""
from collections import Counter
from dataclasses import dataclass

from ..engine.cards import Ordering, make_deck
from ..engine.combos import decompose
from .history_legality import ThrowEvent, first_throw_violation


_CODES = tuple(sorted(set(make_deck())))


@dataclass
class AcceptedThrowConstraints:
    upper: dict[tuple[int, str], int]
    residual: tuple[ThrowEvent, ...]
    ordering: Ordering

    def accepts(self, hands) -> bool:
        """Test complete candidate hands against the public accepted throws."""
        counts = [Counter(hand) for hand in hands]
        return (all(counts[holder][code] <= maximum
                    for (holder, code), maximum in self.upper.items())
                and first_throw_violation(self.residual, hands, self.ordering) is None)


def compile_accepted_throws(events, ordering):
    """Express singleton and pair witnesses as per-holder bounds; replay tractor events."""
    upper = {}
    residual = []
    for event in events:
        components = decompose(list(event.cards), ordering).components
        if any(component.pair_len > 1 for component in components):
            residual.append(event)
        suit = ordering.eff_suit(event.cards[0])
        later = [Counter(cards) for cards in event.later]
        for component in components:
            if component.pair_len > 1:
                continue
            for code in _CODES:
                if ordering.eff_suit(code) != suit or ordering.level(code) <= component.top:
                    continue
                for holder in range(4):
                    if holder != event.seat:
                        # One higher copy beats a single; two copies in the same hand beat a pair.
                        cap = component.pair_len - later[holder][code]
                        key = holder, code
                        upper[key] = min(upper.get(key, cap), cap)
    return AcceptedThrowConstraints(upper, tuple(residual), ordering)
