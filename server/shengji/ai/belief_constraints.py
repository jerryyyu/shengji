"""Public copy-count constraints for accepted and refused multi-component leads."""
from collections import Counter
from dataclasses import dataclass

from ..engine.cards import Ordering, make_deck
from ..engine.combos import decompose, find_tractor_runs
from ..engine.legal import IllegalPlay, uniform_suit, validate_lead
from .history_legality import ThrowEvent, first_throw_violation
from .refusal import Refusal, plays_since


_CODES = tuple(sorted(set(make_deck())))


@dataclass(frozen=True)
class CopyMinimum:
    holder: int
    code: str
    minimum: int

    def holds(self, counts: list[Counter[str]]) -> bool:
        return counts[self.holder][self.code] >= self.minimum


@dataclass
class AcceptedThrowConstraints:
    upper: dict[tuple[int, str], int]
    forbidden_tractors: tuple[tuple[CopyMinimum, ...], ...]
    residual: tuple[ThrowEvent, ...]
    ordering: Ordering

    def accepts(self, hands) -> bool:
        """Test complete candidate hands against the public accepted throws."""
        counts = [Counter(hand) for hand in hands]
        return (all(counts[holder][code] <= maximum
                    for (holder, code), maximum in self.upper.items())
                and not any(all(literal.holds(counts) for literal in run)
                            for run in self.forbidden_tractors)
                and (not self.residual or
                     first_throw_violation(self.residual, hands, self.ordering) is None))


def compile_accepted_throws(events, ordering):
    """Compile copy bounds and same-holder runs that would beat an accepted lead."""
    upper = {}
    forbidden_tractors = {}
    residual = []
    for event in events:
        cards = list(event.cards)
        suit = uniform_suit(cards, ordering)
        later = [Counter(cards) for cards in event.later]
        components = decompose(cards, ordering).components if suit is not None else ()
        if len(components) < 2 or Counter(cards) - later[event.seat]:
            residual.append(event)
            continue
        opponents = [holder for holder in range(4) if holder != event.seat]
        suited = [code for code in _CODES if ordering.eff_suit(code) == suit]
        lowest_top = {}
        for component in components:
            length, top = component.pair_len, component.top
            lowest_top[length] = min(lowest_top.get(length, top), top)
        for length, top in lowest_top.items():
            if length > 1:
                # Each run uses one concrete pair per level. Played copies
                # count toward that pair for the same holder only.
                for run in find_tractor_runs(suited * 2, ordering, length):
                    if ordering.level(run[-1]) <= top:
                        continue
                    for holder in opponents:
                        clause = tuple(CopyMinimum(holder, code, 2 - later[holder][code])
                                       for code in run[::2] if later[holder][code] < 2)
                        forbidden_tractors[clause] = None
                continue
            for code in suited:
                if ordering.level(code) <= top:
                    continue
                for holder in opponents:
                    # One higher copy beats a single; two copies in the same hand beat a pair.
                    cap = length - later[holder][code]
                    key = holder, code
                    upper[key] = min(upper.get(key, cap), cap)
    return AcceptedThrowConstraints(upper, tuple(forbidden_tractors), tuple(residual), ordering)


@dataclass(frozen=True)
class SingleRefusalConstraints:
    witness: tuple[CopyMinimum, ...]
    ownership: tuple[CopyMinimum, ...]

    def accepts(self, hands) -> bool:
        counts = [Counter(hand) for hand in hands]
        return (any(literal.holds(counts) for literal in self.witness)
                and all(literal.holds(counts) for literal in self.ownership))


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


def compile_refusal(rnd, refusal: Refusal) -> SingleRefusalConstraints | PairRefusalConstraints | RefusalReplay:
    """Compile a canonical forced single or pair using the notice and public plays."""
    ordering = rnd.ordering
    later = plays_since(rnd, refusal.trick_index)
    attempted = list(refusal.attempted)
    suit = uniform_suit(attempted, ordering)
    components = decompose(attempted, ordering).components if suit is not None else ()
    copies = len(refusal.forced)
    pair_len = copies - 1
    component = min((c for c in components if c.pair_len == pair_len), key=lambda c: c.top, default=None)
    if (copies not in (1, 2) or len(components) < 2
            or component is None or tuple(component.cards) != refusal.forced):
        return RefusalReplay(refusal, tuple(tuple(later[s].elements()) for s in range(4)), ordering)

    opponents = [holder for holder in range(4) if holder != refusal.seat]
    suited = [code for code in _CODES if ordering.eff_suit(code) == suit]
    witness = tuple(CopyMinimum(holder, code, max(0, copies - later[holder][code]))
                    for code in suited if ordering.level(code) > component.top
                    for holder in opponents)
    ownership = tuple(CopyMinimum(refusal.seat, code, n - later[refusal.seat][code])
                      for code, n in Counter(attempted).items() if n > later[refusal.seat][code])
    if pair_len == 0:
        return SingleRefusalConstraints(witness, ownership)

    # The lowest single takes priority over the lowest pair.
    single = min((c for c in components if c.pair_len == 0), key=lambda c: c.top, default=None)
    upper = {(holder, code): -later[holder][code]
             for code in suited if single is not None and ordering.level(code) > single.top
             for holder in opponents}
    return PairRefusalConstraints(witness, ownership, upper)
