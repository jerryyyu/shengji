"""Fast declaration options for live tables. Round remains the checkpoint reference."""

from .cards import BJ, LJ, SUITS
from .round import Round


def declare_options(rnd: Round, seat: int) -> list[list[str]]:
    """Preserve custom round implementations and the reference option order."""
    if type(rnd) is not Round or "declare_options" in vars(rnd):
        return rnd.declare_options(seat)
    if rnd.phase not in ("deal", "declare"):
        return []
    current = rnd.declaration["strength"] if rnd.declaration else 0
    hand = rnd.hands[seat]
    options: list[list[str]] = []
    if current < 2:
        for suit in SUITS:
            code = suit + rnd.trump_rank
            count = hand.count(code)
            if count and current < 1:
                options.append([code])
            if count >= 2:
                options.append([code, code])
    if current < 3 and hand.count(LJ) >= 2:
        options.append([LJ, LJ])
    if current < 4 and hand.count(BJ) >= 2:
        options.append([BJ, BJ])
    # Ties depend on card-code order, with each single before its pair.
    options.sort()
    return options
