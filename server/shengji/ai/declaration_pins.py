"""Public card-holder pins from earlier declarations."""

from __future__ import annotations

from collections import Counter

from ..engine.round import Round
from .memory import Memory


def pin_prior_declarations(mem: Memory, rnd: Round, seat: int) -> None:
    """Add surviving cards shown in overcalled declarations as public pins.

    A nonbanker's declared cards can leave their hand only through play.
    Repeated observations of the same code in that hand give a lower bound
    equal to the largest remaining count, including any existing pin.
    """
    for decl in getattr(rnd, "declarations", ()) or ():
        holder = decl["seat"]
        if holder is None or holder == seat or holder == rnd.banker:
            continue
        for code, shown in Counter(decl["cards"]).items():
            left = shown - mem.played_by[holder][code]
            if left <= 0:
                continue
            legacy = mem.known.get(code)
            if legacy is None:
                mem.known[code] = (holder, left)
            elif legacy[0] == holder:
                mem.known[code] = (holder, max(legacy[1], left))
            else:
                key = (code, holder)
                mem.known_by_holder[key] = max(mem.known_by_holder.get(key, 0), left)
