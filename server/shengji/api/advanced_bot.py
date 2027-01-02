"""Advanced's own bot: a compiled search that plays Advanced seats in place of the release's bot.

``SHENGJI_ADVANCED_BOT`` is the sha256 of the package's ``package.json``, and the package is the folder
``native-<first 8 digits>`` beside the release's model files.  ``package.json`` lists the package's
files with their sha256 and how the library loads each, so the one setting pins the library and every
network.  A server whose package is missing or differs does not start.  Unset, Advanced is the
release's bot.  Standard, Beginner and the ladder's house bots are built on the release's bot either
way, so their strength does not move with this setting.

The library is compiled for the server's processor and kept off this repository, like the networks.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import random
import re
import threading
from collections import Counter
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any, cast

from ..ai.registry import make_bot
from ..engine.cards import RANKS, SUITS, Ordering, make_deck, points
from ..engine.round import Round, TrickPlay
from ..served_release import model_path, served_bot_name

SETTING = "SHENGJI_ADVANCED_BOT"
SCHEMA = "shengji-native-bot-v1"
#: the most seconds one play may search, by position in the trick: with more than 16 cards in
#: hand, then with fewer.  The search stops by itself long before, once more of it is not worth it.
EARLY_SECONDS = (0.87, 0.605, 0.58, 0.505)
LATE_SECONDS = (1.11, 0.72, 0.71, 0.66)
BURY_SECONDS = 1.13
_ANSWER_CARDS = 32
_CARDS = 54  # kinds of card


class PackageError(RuntimeError):
    """The package is missing, incomplete or not the one the setting names."""


class NativeSearch:
    """A package's library with its networks loaded.  Searches run one at a time: a library built
    without thread-local tables keeps the trump's card tables in globals, and a call from another
    room's thread would overwrite them.  A declaration reads none of them, so it never waits."""

    def __init__(self, folder: Path, sha256: str) -> None:
        listing = _checked(folder / "package.json", sha256)
        package = json.loads(listing)
        if package.get("schema") != SCHEMA:
            raise PackageError(f"{folder.name} is not a {SCHEMA} package")
        library = package["library"]
        _checked(folder / library["file"], library["sha256"])
        self.name = f"native-{sha256[:8]}"
        self._lib = ctypes.CDLL(str(folder / library["file"]))
        for model in package["models"]:
            data = _checked(folder / model["file"], model["sha256"])
            load = getattr(self._lib, model["load"])
            slot = [ctypes.c_int(model["slot"])] if "slot" in model else []
            if not load(*slot, ctypes.c_char_p(data), ctypes.c_int(len(data))):
                raise PackageError(f"the library refused {model['file']}")
        self._one_search = threading.Lock()
        numbers, number = ctypes.POINTER(ctypes.c_int), ctypes.c_int
        self._choose = self._entry("choose", [numbers, numbers, ctypes.c_uint64, ctypes.c_double, number])
        self._declare = self._entry("auction4_decide", [numbers, *[number] * 8])

    def _entry(self, name: str, arguments: list[Any]) -> Callable[..., int]:
        """The library's function ``name``: one without it does not load."""
        entry: Any = getattr(self._lib, name, None)
        if entry is None:
            raise PackageError(f"the library has no {name}")
        entry.argtypes, entry.restype = arguments, ctypes.c_int
        return cast("Callable[..., int]", entry)

    def __deepcopy__(self, memo: dict[int, Any]) -> NativeSearch:
        return self

    def choose(self, data: list[int], seed: int, seconds: float) -> list[int]:
        answer = (ctypes.c_int * _ANSWER_CARDS)()
        with self._one_search:
            count = self._choose((ctypes.c_int * len(data))(*data), answer, seed, seconds, 0)
        if not 1 <= count <= _ANSWER_CARDS or not all(0 <= code < _CARDS for code in answer[:count]):
            raise RuntimeError(f"{self.name} answered {count} cards, or a card that does not exist")
        return list(answer[:count])

    def declare(self, counts: list[int], *rest: int) -> int:
        """The number of the card to declare with, or -1 to pass."""
        card = int(self._declare((ctypes.c_int * len(counts))(*counts), *rest))
        if not -1 <= card < _CARDS:
            raise RuntimeError(f"{self.name} declared with card {card}, which does not exist")
        return card


def _checked(path: Path, sha256: str) -> bytes:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise PackageError(f"{path.name}: {type(exc).__name__}") from exc
    if hashlib.sha256(data).hexdigest() != sha256:
        raise PackageError(f"{path.name} does not have the sha256 its package names")
    return data


@lru_cache(maxsize=1)
def _layouts() -> dict[tuple[str | None, str], tuple[list[str], dict[str, int], list[int]]]:
    """For every trump: the cards in the order the library numbers them, each one's number, and
    each one's suit, level and points."""
    layouts = {}
    for suit in (*SUITS, None):
        for rank in RANKS:
            order = Ordering(suit, rank)
            cards = sorted(set(make_deck()), key=order.sort_key)
            # the plain suits come first and trump is always the fifth
            suits = "SHCD".replace(suit or "!", "").ljust(4, "-") + "T"
            facts = [n for c in cards for n in (suits.index(order.eff_suit(c)), order.level(c), points(c))]
            layouts[suit, rank] = cards, {c: i for i, c in enumerate(cards)}, facts
    return layouts


class AdvancedBot:
    """One room's Advanced bot.  A decision for a seat reads that seat's own cards (and the kitty it
    buried) and what the table has seen, nothing else of the round."""

    #: its card play and burying wait their turn with the other rooms' searches
    queued_search = True

    def __init__(self, search: NativeSearch, seed: int) -> None:
        self.search = search
        self.policy_name = search.name
        # one stream per seat: what one seat decides does not depend on how often another searched
        self._rngs = [random.Random(f"{seed}:{seat}") for seat in range(4)]
        self._deck: list[str] | None = None
        # a failed throw's notice leaves the round after a few plays; what it showed stays known
        self._throws: dict[int, tuple[int, Counter[str], int]] = {}

    def _enter(self, rnd: Round) -> None:
        """Forget the last round: a room keeps its bot, and the shuffle tells rounds apart."""
        if rnd.deck != self._deck:
            self._deck, self._throws = list(rnd.deck), {}

    def observe_public(self, rnd: Round) -> None:
        self._enter(rnd)
        note = rnd.notice
        if note and note["id"] not in self._throws:
            start = len(_plays(rnd)) - 1
            self._throws[note["id"]] = note["seat"], Counter(note["attempted"]), start

    def decide_declare(self, rnd: Round, seat: int, *, final: bool = False) -> list[str] | None:
        options: list[list[str]] = rnd.declare_options(seat)
        if not options:
            return None
        current = rnd.declaration
        ours = current is not None and current["seat"] % 2 == seat % 2
        if rnd.first_round and not ours:
            strongest = max(options, key=lambda o: (len(o), o[0] == "BJ", o[0] == "LJ"))
            # a joker can still take the bid after the deal
            return None if current and not final and strongest[0] in ("LJ", "BJ") else strongest
        if not rnd.first_round and ours and current is not None:
            for option in options:
                if option[0] == current["cards"][0]:
                    return option
        return self._declare_by_value(rnd, seat, final=final)

    def _declare_by_value(self, rnd: Round, seat: int, *, final: bool) -> list[str] | None:
        counts = Counter(rnd.hands[seat])
        rank, current = rnd.trump_rank, rnd.declaration
        order = [s + r for s in SUITS for r in RANKS if r != rank] + [s + rank for s in SUITS] + ["LJ", "BJ"]
        suit = 5
        if current:
            shown = current["cards"][0]
            suit = 4 if shown in ("LJ", "BJ") else SUITS.index(shown[0])
        banker = 0 if rnd.first_round or rnd.banker is None else (seat - rnd.banker) % 4
        index = self.search.declare(
            [counts[c] for c in order], RANKS.index(rank), seat, banker, int(rnd.first_round), int(final),
            current["seat"] if current else 0, suit, current["strength"] if current else 0)
        return [order[index]] * counts[order[index]] if index >= 0 else None

    def decide_bury(self, rnd: Round, seat: int) -> list[str]:
        return self._decide(rnd, seat, BURY_SECONDS, bury=True)

    def decide_play(self, rnd: Round, seat: int) -> list[str]:
        self.observe_public(rnd)
        hand, plays = rnd.hands[seat], rnd.trick.plays if rnd.trick else []
        if plays and len(hand) == len(plays[0].cards):
            return list(hand)
        seconds = (EARLY_SECONDS if len(hand) > 16 else LATE_SECONDS)[len(plays)]
        return self._decide(rnd, seat, seconds, bury=False)

    def _decide(self, rnd: Round, seat: int, seconds: float, *, bury: bool) -> list[str]:
        self._enter(rnd)
        cards, code, facts = _layouts()[rnd.trump_suit, rnd.trump_rank]
        data = [*facts, rnd.banker, seat, int(bury), *self._table(rnd, seat, code)]
        chosen = [cards[i] for i in self.search.choose(data, self._rngs[seat].getrandbits(64), seconds)]
        if Counter(chosen) - Counter(rnd.hands[seat]):
            raise RuntimeError(f"{self.policy_name} answered cards seat {seat} does not hold")
        return chosen

    def _table(self, rnd: Round, seat: int, code: dict[str, int]) -> list[int]:
        """The seat's cards, the declaration, every play so far, and the cards others have shown
        without playing them."""
        def pack(held: list[str]) -> list[int]:
            return [len(held), *(code[c] for c in held)]

        declaration = rnd.declaration
        data = pack(rnd.hands[seat]) + pack(rnd.buried if seat == rnd.banker else [])
        data.append(declaration["seat"] + (4 if rnd.first_round else 0) if declaration else -1)
        data += pack(declaration["cards"] if declaration else [])
        plays = _plays(rnd)
        data.append(len(plays))
        for play in plays:
            data += pack(play.cards)
        declared = {(d["seat"], d["cards"][0]): Counter(d["cards"]) for d in rnd.declarations}
        shown = [*self._throws.values(), *(
            (who, held, 0) for (who, _), held in declared.items() if who not in (seat, rnd.banker))]
        data.append(len(shown) + len(self._throws))
        for who, held, start in shown:
            left = held.copy()
            for play in plays[start:]:
                if play.seat == who:
                    left.subtract(play.cards)
            data += [who, *pack(list(left.elements()))]
        # again for each failed throw, with the play it was: which part of it was beaten is public
        for _, held, start in self._throws.values():
            data += [-1 - start, *pack(list(held.elements()))]
        return data


def _plays(rnd: Round) -> list[TrickPlay]:
    return [p for t in (*rnd.history, *([rnd.trick] if rnd.trick else [])) for p in t.plays]


@lru_cache(maxsize=1)
def _search(sha256: str) -> NativeSearch:
    if not re.fullmatch(r"[0-9a-f]{64}", sha256):
        raise PackageError(f"{SETTING} is a sha256 in 64 lowercase hex digits")
    return NativeSearch(Path(model_path(f"native-{sha256[:8]}")), sha256)


def chosen() -> bool:
    """Whether the setting names a package, without loading it."""
    return bool(os.environ.get(SETTING))


def configured() -> NativeSearch | None:
    """The package the setting names, loaded once per process; None without the setting."""
    sha256 = os.environ.get(SETTING, "")
    return _search(sha256) if sha256 else None


def build(seed: int) -> AdvancedBot | None:
    """A room's Advanced bot, or None where the release's bot plays it."""
    search = configured()
    return AdvancedBot(search, seed) if search else None


def release_bot(bot: object, seed: int) -> object:
    """What Standard and Beginner wrap: ``bot``, or a release's bot when ``bot`` is this module's."""
    return make_bot(served_bot_name(), seed=seed) if isinstance(bot, AdvancedBot) else bot


def searches(bot: object) -> bool:
    """Whether the bot's turns take a search permit (``model_serving.run_model_search``)."""
    return bool(getattr(bot, "queued_search", False)) or getattr(
        getattr(bot, "evaluator", None), "backend", None) == "numpy"


def health() -> str | None:
    """``/healthz``: the package playing Advanced, or None for the release's bot."""
    search = configured()
    return search.name if search else None
