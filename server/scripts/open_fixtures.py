"""Golden games for the public engine's parity test.

Each game is played to its end by a seeded random policy on the server engine,
following the ladder table's order: the deal card by card with declarations
between cards, the final window asked in turn from seat 0, the burial, then
every play. A record keeps each decision with a digest of the deciding seat's
view, the legal list it was shown (count, completeness, digest), the cards the
engine played (a failed throw is downgraded), each trick's winner and points,
and each round's result. ``replay`` drives another copy of the engine through
the same decisions and refuses at the first difference; the public repo runs
the same replay against its exported engine.
"""
from __future__ import annotations

import hashlib
import json
import random
from collections.abc import Callable, Mapping
from dataclasses import asdict
from types import ModuleType
from typing import Any, NamedTuple

from shengji.engine import game as game_mod
from shengji.engine import round as round_mod
from shengji.harvest import legal as enumerate_mod
from shengji.ladder import view as view_mod

# (seed, start level): one game from 2, the rest nearer A to cover the end of a game
GAMES = ((1, "2"), (2, "10"), (3, "J"), (4, "Q"), (5, "K"), (6, "A"), (7, "Q"), (8, "K"), (9, "A"), (10, "J"))
LEGAL_CAP = 256
DEAL_DECLARE_P = 0.04
WINDOW_DECLARE_P = 0.3
THROW_P = 0.15
Record = dict[str, Any]


def digest(obj: object) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]


class Engine(NamedTuple):
    """The modules a game is played with: the server's, or an export's."""
    game: ModuleType
    round: ModuleType
    enumerate: ModuleType
    view: ModuleType


SERVER = Engine(game_mod, round_mod, enumerate_mod, view_mod)


class FixtureTable:
    """The least a seat view needs: the rev is the game's event count."""

    def __init__(self, engine: Engine, game: Any) -> None:  # noqa: ANN401 - either engine's Game
        self.game_id = "g_fixture"
        self.rev = 0
        self.status = "active"
        self.engine = "fixture"
        self.game = game
        self.seats = tuple(engine.view.LadderSeat(bot_id=f"b_seat{s}", name=f"Seat {s}", house=False)
                           for s in range(4))
        self._strikes = engine.view.Strikes()

    def deadline_ms(self, seat: int) -> int | None:  # noqa: ARG002 - no clock in a fixture
        return None

    def strikes(self, seat: int) -> Any:  # noqa: ANN401, ARG002
        return self._strikes


def next_unpassed(rnd: Any, seat: int) -> int | None:  # noqa: ANN401
    return next(((seat + k) % 4 for k in range(1, 5) if (seat + k) % 4 not in rnd.passed), None)


def _quiet(rnd: Any) -> bool:  # noqa: ANN401
    """About one round in eight nobody declares, so trump is flipped from the kitty."""
    return digest(rnd.deck)[0] in "01"


class Policy:
    """The seeded random chooser that plays the golden games."""

    def __init__(self, seed: int) -> None:
        self.rng = random.Random(f"policy-{seed}")

    def deal(self, rnd: Any, options: list[list[str]]) -> list[str] | None:  # noqa: ANN401
        if _quiet(rnd) or not options or self.rng.random() >= DEAL_DECLARE_P:
            return None
        return self.rng.choice(options)

    def window(self, rnd: Any, options: list[list[str]]) -> list[str] | None:  # noqa: ANN401
        if _quiet(rnd) or not options or self.rng.random() >= WINDOW_DECLARE_P:
            return None
        return self.rng.choice(options)

    def bury(self, hand: list[str]) -> list[str]:
        return self.rng.sample(hand, round_mod.KITTY_SIZE)

    def play(self, rnd: Any, seat: int, actions: list[list[str]]) -> list[str]:  # noqa: ANN401
        if not rnd.trick.plays and self.rng.random() < THROW_P:
            suits: dict[str, list[str]] = {}
            for code in sorted(rnd.hands[seat]):
                suits.setdefault(rnd.ordering.eff_suit(code), []).append(code)
            long = sorted(s for s, cards in suits.items() if len(cards) > 1)
            if long:
                return suits[self.rng.choice(long)]
        return list(self.rng.choice(actions))


class Ask(NamedTuple):
    """One decision put to a chooser: its kind (``deal``, ``window``,
    ``bury``, ``play``), the round, the seat, and the declaration options
    or legal actions it is offered."""
    kind: str
    rnd: Any
    seat: int
    offered: list[list[str]] | None


Chooser = Callable[[Ask], list[str] | None]


class Driver:
    """Plays one game in the table's order. ``choose`` answers each decision
    by kind; ``check`` sees every event as it is recorded."""

    def __init__(self, engine: Engine, seed: int, start_level: str,
                 *, choose: Chooser) -> None:
        self.e = engine
        self.game = engine.game.Game(rng=random.Random(seed), start_level=start_level, games_to_win=1)
        self.table = FixtureTable(engine, self.game)
        self.choose = choose
        self.views: dict[str, Any] = {}
        self.events: list[Record] = []

    def view(self, seat: int, label: str | None = None) -> str:
        self.table.rev = len(self.events)
        view = self.e.view.seat_view(self.table, seat)
        if label is not None and label not in self.views:
            self.views[label] = view
        return digest(view)

    def emit(self, event: Record) -> None:
        self.events.append(event)

    def deal(self, rnd: Any) -> None:  # noqa: ANN401
        for dealt in range(1, 4 * round_mod.HAND_SIZE + 1):
            rnd.deal_next()
            if rnd.phase == "declare":
                rnd.turn = 0
                continue
            for seat in range(4):
                options = rnd.declare_options(seat)
                if not options:
                    continue
                sha = self.view(seat, "declare_deal")
                cards = self.choose(Ask("deal", rnd, seat, options))
                if cards:
                    rnd.declare(seat, list(cards))
                    self.emit({"e": "declare", "seat": seat, "cards": list(cards), "dealt": dealt, "view": sha})

    def window(self, rnd: Any) -> None:  # noqa: ANN401
        while rnd.turn is not None:
            seat = rnd.turn
            sha = self.view(seat, "declare_window")
            cards = self.choose(Ask("window", rnd, seat, rnd.declare_options(seat)))
            if cards:
                rnd.declare(seat, list(cards))
            else:
                rnd.pass_declare(seat)
            rnd.turn = next_unpassed(rnd, seat)
            self.emit({"e": "window", "seat": seat, "cards": list(cards or []), "view": sha})

    def play(self, rnd: Any) -> None:  # noqa: ANN401
        while rnd.phase == "play":
            seat = rnd.turn
            lead = not rnd.trick.plays
            legal = self.e.enumerate.enumerate_legal(rnd, seat, cap=LEGAL_CAP)
            sha = self.view(seat, "play_lead" if lead else "play_follow")
            cards = list(self.choose(Ask("play", rnd, seat, legal.actions)) or [])
            before = rnd.last_trick
            rnd.play(seat, cards)
            event: Record = {"e": "play", "seat": seat, "cards": cards, "view": sha,
                             "legal": [legal.count, legal.complete, digest(legal.actions)]}
            played = self.e.round.actual_play_after(rnd, seat, before)
            if sorted(played) != sorted(cards):
                event["played"] = played
                self.view(seat, "failed_throw")
            if rnd.last_trick is not before:
                event["trick"] = [rnd.last_trick.winner, rnd.last_trick.points]
            self.emit(event)

    def round(self) -> Record:
        rnd = self.game.start_round()
        start = len(self.events)
        deck = digest(rnd.deck)
        self.deal(rnd)
        self.window(rnd)
        rnd.finalize_declare()
        banker = rnd.banker
        sha = self.view(banker, "bury")
        cards = list(self.choose(Ask("bury", rnd, banker, None)) or [])
        rnd.bury(banker, cards)
        self.emit({"e": "bury", "seat": banker, "cards": cards, "view": sha})
        self.play(rnd)
        result = json.loads(json.dumps(asdict(self.game.finish_round())))
        return {"deck": deck, "events": self.events[start:], "result": result,
                "end_view": self.view(0, "round_end")}

    def run(self) -> list[Record]:
        rounds = []
        while not self.game.game_over:
            rounds.append(self.round())
        return rounds


def _policy_chooser(policy: Policy) -> Chooser:
    def choose(ask: Ask) -> list[str] | None:
        offered = ask.offered or []
        if ask.kind == "deal":
            return policy.deal(ask.rnd, offered)
        if ask.kind == "window":
            return policy.window(ask.rnd, offered)
        if ask.kind == "bury":
            return policy.bury(ask.rnd.hands[ask.seat])
        return policy.play(ask.rnd, ask.seat, offered)
    return choose


def generate(seed: int, start_level: str) -> tuple[Record, dict[str, Any]]:
    """One golden game and the first view of each kind it showed."""
    driver = Driver(SERVER, seed, start_level, choose=_policy_chooser(Policy(seed)))
    rounds = driver.run()
    record = {"seed": seed, "start_level": start_level, "rounds": rounds,
              "final": {"levels": list(driver.game.levels), "games_won": list(driver.game.games_won)}}
    return record, driver.views


class Mismatch(AssertionError):
    """A replayed game left the recorded one."""


def replay(record: Mapping[str, Any], engine: Engine) -> int:
    """Play ``record``'s decisions on ``engine``; the number of events
    checked. Raises ``Mismatch`` at the first difference."""
    events = [e for r in record["rounds"] for e in r["events"]]
    queue = list(events)

    def choose(ask: Ask) -> list[str] | None:
        if ask.kind == "deal":
            nxt = queue[0] if queue else None
            dealt = sum(len(h) for h in ask.rnd.hands)
            if nxt and nxt["e"] == "declare" and nxt["seat"] == ask.seat and nxt["dealt"] == dealt:
                return queue.pop(0)["cards"]
            return None
        event = queue.pop(0)
        return event["cards"]

    driver = Driver(engine, record["seed"], record["start_level"], choose=choose)
    rounds = driver.run()
    got = {"seed": record["seed"], "start_level": record["start_level"], "rounds": rounds,
           "final": {"levels": list(driver.game.levels), "games_won": list(driver.game.games_won)}}
    if got != record:
        raise Mismatch(_first_difference(record, got))
    return len(events)


def _first_difference(want: Mapping[str, Any], got: Mapping[str, Any]) -> str:
    for i, (a, b) in enumerate(zip(want["rounds"], got["rounds"], strict=False)):
        for j, (x, y) in enumerate(zip(a["events"], b["events"], strict=False)):
            if x != y:
                return f"round {i + 1} event {j}: want {x} got {y}"
        if a != b:
            return f"round {i + 1}: want {a['result']} got {b['result']}"
    return f"rounds: want {len(want['rounds'])} got {len(got['rounds'])}"


def write_fixtures(package: str) -> dict[str, bytes]:  # noqa: ARG001 - the export's name, for the caller's manifest
    """``games.jsonl`` (one game per line) and ``views.json`` (one full view
    of each kind, from the first game that showed it)."""
    lines: list[str] = []
    views: dict[str, Any] = {}
    for seed, level in GAMES:
        record, seen = generate(seed, level)
        lines.append(json.dumps(record, sort_keys=True, separators=(",", ":")))
        for label, view in seen.items():
            views.setdefault(label, view)
    return {"games.jsonl": ("\n".join(lines) + "\n").encode(),
            "views.json": (json.dumps(views, indent=1, sort_keys=True) + "\n").encode()}
