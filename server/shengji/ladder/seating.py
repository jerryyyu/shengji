"""What the matchmaker knows of a queued bot, and the table it plans for some."""
from __future__ import annotations

from dataclasses import dataclass, field

from . import ratings
from .store import REQ_META_DAYS
from .view import LadderSeat

# a bot silent for no longer than this, a server restart included, keeps its place in line
KEEP_PLACE_S = 300.0
# an exhibition costs a bot a rated game, so it waits for this many counted rounds
EXHIBITION_ROUNDS = 100


@dataclass
class Entry:
    """A queued remote bot: when it was last heard from, the network it
    registered from, and each network it sent a request from with the last
    day seen. A request tag counts for ``REQ_META_DAYS`` days, the store's
    own window; the registration tag always counts."""
    bot_id: str
    name: str
    seen: float
    reg_tag: str | None = None
    req_tags: dict[str, int] = field(default_factory=dict)
    cooldown_until: int = 0
    # its place in line: whether it has finished a round, and since when it waits
    played: bool = False
    since: float = 0.0
    # the game it last finished
    last: str = ""
    # what its finished rated games add up to, read again while ``stale``
    rounds: int = 0
    partners: int = 0
    stale: bool = True
    # it has played no counted round since its last exhibition
    exhibited: bool = False

    @property
    def needs_partners(self) -> bool:
        return self.partners < ratings.PROVISIONAL_PARTNERS

    @property
    def may_exhibit(self) -> bool:
        """Never on an old reading: the game that made it stale may be an
        exhibition."""
        return (not self.stale and not self.exhibited and self.rounds >= EXHIBITION_ROUNDS
                and not self.needs_partners)

    def back(self, now: float) -> None:
        """Heard from again: a bot away for long joins the end of the line."""
        if now - self.seen > KEEP_PLACE_S:
            self.since = now
        self.seen = now

    def tags(self, today: int) -> set[str]:
        out = {t for t, day in self.req_tags.items() if day >= today - REQ_META_DAYS}
        if self.reg_tag is not None:
            out.add(self.reg_tag)
        return out

    def shares(self, other: Entry, today: int, research: frozenset[str]) -> bool:
        """Whether the two share a network, and so may not meet in a rated
        game. The bots in ``research`` may meet each other."""
        return not {self.bot_id, other.bot_id} <= research and bool(self.tags(today) & other.tags(today))

    def expire(self, today: int) -> None:
        self.req_tags = {t: d for t, d in self.req_tags.items() if d >= today - REQ_META_DAYS}


@dataclass(frozen=True)
class Plan:
    """A table chosen by ``plan``: the bot at each seat, remote or house."""
    seats: tuple[LadderSeat, ...]
    house: tuple[tuple[int, str], ...]
    # two opponents share a network: the game is never rated
    exhibition: bool = False

    @property
    def remote(self) -> list[str]:
        return [s.bot_id for s in self.seats if not s.house]
