"""Public copy-count constraints for accepted and refused multi-component leads."""
from collections import Counter
from dataclasses import dataclass

from ..engine.cards import Ordering, make_deck
from ..engine.combos import decompose
from ..engine.legal import IllegalPlay, uniform_suit, validate_lead
from .history_legality import ThrowEvent, first_throw_violation
from .refusal import Refusal, plays_since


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


@dataclass(frozen=True)
class CopyMinimum:
    holder: int
    code: str
    minimum: int

    def holds(self, counts: list[Counter[str]]) -> bool:
        return counts[self.holder][self.code] >= self.minimum


@dataclass(frozen=True)
class PairRefusalConstraints:
    witness: tuple[CopyMinimum, ...]
    ownership: tuple[CopyMinimum, ...]
    upper: dict[tuple[int, str], int]

    def accepts(self, hands) -> bool:
        """A candidate needs one witness and must meet every ownership and single cap."""
        counts = [Counter(hand) for hand in hands]
        return (any(literal.holds(counts) for literal in self.witness)
                and all(literal.holds(counts) for literal in self.ownership)
                and all(counts[holder][code] <= maximum
                        for (holder, code), maximum in self.upper.items()))


@dataclass(frozen=True)
class RefusalReplay:
    refusal: Refusal
    later: tuple[tuple[str, ...], ...]
    ordering: Ordering

    def accepts(self, hands) -> bool:
        """Replay the original notice against the reconstructed throw-time hands."""
        full = [list(hand) + list(later) for hand, later in zip(hands, self.later, strict=True)]
        others = [hand for seat, hand in enumerate(full) if seat != self.refusal.seat]
        try:
            actual, message = validate_lead(list(self.refusal.attempted), full[self.refusal.seat],
                                            others, self.ordering)
        except IllegalPlay:
            return False
        return message is not None and Counter(actual) == Counter(self.refusal.forced)


def compile_refusal(rnd, refusal: Refusal) -> PairRefusalConstraints | RefusalReplay:
    """Compile a canonical forced pair using only the notice and public plays."""
    ordering = rnd.ordering
    later = plays_since(rnd, refusal.trick_index)
    attempted = list(refusal.attempted)
    suit = uniform_suit(attempted, ordering)
    components = decompose(attempted, ordering).components if suit is not None else ()
    pair = min((c for c in components if c.pair_len == 1), key=lambda c: c.top, default=None)
    if len(components) < 2 or pair is None or tuple(pair.cards) != refusal.forced:
        return RefusalReplay(refusal, tuple(tuple(later[s].elements()) for s in range(4)), ordering)

    # The engine checks the lowest single before the lowest pair. Longer
    # components cannot change which pair is forced.
    single_top = min((c.top for c in components if c.pair_len == 0), default=None)
    opponents = [holder for holder in range(4) if holder != refusal.seat]
    suited = [code for code in _CODES if ordering.eff_suit(code) == suit]
    witness = tuple(CopyMinimum(holder, code, max(0, 2 - later[holder][code]))
                    for code in suited if ordering.level(code) > pair.top
                    for holder in opponents)
    ownership = tuple(CopyMinimum(refusal.seat, code, n - later[refusal.seat][code])
                      for code, n in Counter(attempted).items() if n > later[refusal.seat][code])
    upper = {(holder, code): -later[holder][code]
             for code in suited if single_top is not None and ordering.level(code) > single_top
             for holder in opponents}
    return PairRefusalConstraints(witness, ownership, upper)
