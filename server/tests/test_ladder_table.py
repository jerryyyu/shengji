"""A ladder match (``shengji.ladder.table``) on a virtual clock: the slow
live deal, the final window in turn, deadlines, strikes and forfeits,
illegal attempts, duplicates and stale revs, a cancel that commits nothing,
and a game rebuilt from its log that goes on exactly as if never stopped."""
from __future__ import annotations

import asyncio
import heapq
import itertools
import random
import sqlite3
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from shengji.engine.round import Round
from shengji.ladder.house import Bot, RandomBot, View, house_bot
from shengji.ladder.store import ActionRow, LadderStore
from shengji.ladder.table import (AUTO_FORFEIT, AUTO_ILLEGAL, AUTO_NONE, AUTO_TIMEOUT, DEAL_CARD_ENV, LadderError,
                                  LadderTable, Runtime, TableConfig, round_seed)
from shengji.ladder.view import DEAL_CARDS, LadderSeat

SECRET = bytes(range(32))
GAME_ID = "g_00112233445566aa"
FAST = TableConfig(start_level="Q")


# ------------------------------------------------------------- the clock
class VirtualClock:
    """Time moves only when every task is idle: ``drive`` jumps it to the
    earliest sleeper."""

    def __init__(self) -> None:
        self.t = 0.0
        self._sleepers: list[tuple[float, int, asyncio.Future[None]]] = []
        self._n = 0

    def now(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._n += 1
        heapq.heappush(self._sleepers, (self.t + max(0.0, seconds), self._n, fut))
        await fut

    def advance(self) -> bool:
        while self._sleepers and self._sleepers[0][2].done():
            heapq.heappop(self._sleepers)
        if not self._sleepers:
            return False
        self.t = max(self.t, self._sleepers[0][0])
        while self._sleepers and self._sleepers[0][0] <= self.t:
            fut = heapq.heappop(self._sleepers)[2]
            if not fut.done():
                fut.set_result(None)
        return True


async def settle() -> None:
    """Yield until no other callback is ready to run."""
    loop = asyncio.get_running_loop()
    for _ in range(100_000):
        await asyncio.sleep(0)
        if not loop._ready:
            return
    raise AssertionError("the loop never went idle")


async def drive(clock: VirtualClock, done: Callable[[], bool]) -> None:
    while True:
        await settle()
        if done():
            return
        if not clock.advance():
            raise AssertionError("nothing left to wake and not done")


async def inline_db[T](fn: Callable[[], T]) -> T:
    return fn()


# ------------------------------------------------------------- the seats
Policy = Callable[[int, Mapping[str, Any]], dict[str, Any] | None]


def seeded_policy(seat: int, view: Mapping[str, Any]) -> dict[str, Any] | None:
    """A remote bot whose every answer is a function of its view: it may
    declare its first option, buries and plays at random."""
    rng = random.Random(f"{seat}:{view['rev']}")
    decision = view["decision"]
    if decision["type"] == "declare":
        if decision["options"] and rng.random() < 0.3:
            return {"type": "declare", "cards": decision["options"][0]}
        return {"type": "pass"} if view["round"]["deal"]["final"] else None
    if decision["type"] == "bury":
        return {"type": "bury", "cards": rng.sample(view["round"]["hand"], 8)}
    return {"type": "play", "cards": rng.choice(decision["legal"]["actions"])}


class Remote:
    """One task answering for every remote seat, in seat order, once per
    seat and rev."""

    def __init__(self, table: LadderTable, policy: Policy = seeded_policy) -> None:
        self.table = table
        self.policy = policy
        self.seats = [s for s, info in enumerate(table.seats) if not info.house]
        self.asked: set[tuple[int, int]] = set()
        self.replies: list[tuple[int, dict[str, Any], dict[str, Any] | LadderError]] = []

    async def run(self) -> None:
        while self.table.status == "active":
            rev = self.table.rev
            for seat in self.seats if self.table.game.round is not None else ():
                view = self.table.view(seat)
                if view["decision"] is None or (seat, view["rev"]) in self.asked:
                    continue
                self.asked.add((seat, view["rev"]))
                action = self.policy(seat, view)
                if action is None:
                    continue
                try:
                    reply: dict[str, Any] | LadderError = await self.table.submit(seat, view["rev"], action)
                except LadderError as exc:
                    reply = exc
                self.replies.append((seat, action, reply))
            await self.table.wait_rev(rev, 1e9)


def _seats(remote: tuple[int, ...]) -> list[LadderSeat]:
    return [LadderSeat(bot_id=f"b_r{s}" if s in remote else "h_random", name=f"seat{s}" if s in remote else "Random",
                       house=s not in remote) for s in range(4)]


def _new(tmp: Path, *, remote: tuple[int, ...] = (), config: TableConfig = FAST,
         house: Mapping[int, Bot] | None = None, run_db: Any = inline_db) -> tuple[LadderTable, VirtualClock]:
    store = LadderStore(tmp / "ladder.db")
    store.ensure_house_bot(bot_id="h_random", name="Random", policy="random")
    for s in remote:
        store.create_bot(bot_id=f"b_r{s}", name=f"seat{s}", description="", reg_tag=f"{s:016x}",
                         key_hash=f"{s:064x}")
    row = store.create_game(game_id=GAME_ID, seed_secret=SECRET, config=config.__dict__,
                            seats=[seat.bot_id for seat in _seats(remote)], engine_digest="test")
    clock = VirtualClock()
    bots = house if house is not None else {s: RandomBot() for s in range(4) if s not in remote}
    table = LadderTable(row, _seats(remote), house=bots, runtime=Runtime(store, clock, run_db))
    return table, clock


async def _play_out(table: LadderTable, clock: VirtualClock, policy: Policy = seeded_policy,
                    until: Callable[[], bool] | None = None) -> Remote:
    remote = Remote(table, policy)
    driver = asyncio.ensure_future(remote.run())
    task = table.start()
    try:
        await drive(clock, lambda: task.done() or (until is not None and until()))
        if task.done() and not task.cancelled():
            task.result()
    finally:
        if until is not None:
            await table.stop()
        driver.cancel()
        crashed = await asyncio.gather(driver, return_exceptions=True)
    assert not isinstance(crashed[0], Exception), crashed
    return remote


def _log(table: LadderTable) -> list[ActionRow]:
    return [replace(r, at=0, latency_ms=None) for r in table._rt.store.actions(table.game_id)]


def _state(table: LadderTable) -> tuple[object, ...]:
    game = table.game
    return (table.rev, table.status, game.round_no, game.levels, tuple(game.games_won), game.game_over,
            [table.strikes(s) for s in range(4)], sorted(table.forfeited))


# ------------------------------------------------------------ full games
@pytest.mark.parametrize(("start", "seed"), [("2", 0), ("10", 1), ("K", 2)])
def test_four_random_bots_finish_a_full_game_to_a(tmp_path, start, seed):
    table, clock = _new(tmp_path, config=TableConfig(start_level=start))
    table._secret = bytes([seed]) * 32

    async def main() -> None:
        await _play_out(table, clock)

    asyncio.run(main())
    store = table._rt.store
    game = store.game(table.game_id)
    assert game is not None and game.status == "finished" and table.status == "finished"
    assert table.game.game_over and max(table.game.games_won) == 1
    rounds = store.rounds(table.game_id)
    assert [r.round_no for r in rounds] == list(range(1, table.game.round_no + 1))
    assert game.result is not None and game.result["rounds"] == len(rounds)
    log = store.actions(table.game_id)
    assert [r.seq for r in log] == list(range(len(log)))
    # each round: 4 passes at least, a burial and 100 plays' worth of cards
    per_round = Counter(r.round_no for r in log if r.kind == "bury")
    assert set(per_round.values()) == {1}
    assert all(r.auto == AUTO_NONE for r in log)
    # the deal is paced: 100 cards at deal_card_s each, every round
    assert clock.t >= len(rounds) * DEAL_CARDS * table.config.deal_card_s


def test_each_round_is_dealt_from_its_own_hmac_seed(tmp_path):
    table, clock = _new(tmp_path)
    decks: list[list[str]] = []

    async def main() -> None:
        task = table.start()

        def at_new_round() -> bool:
            rnd = table.game.round
            if rnd is not None and (not decks or decks[-1] is not rnd.deck) and table.game.round_no > len(decks):
                decks.append(rnd.deck)
            return len(decks) >= 2 or task.done()

        await drive(clock, at_new_round)
        await table.stop()

    asyncio.run(main())
    for n, deck in enumerate(decks, start=1):
        assert deck == Round("2", None, random.Random(round_seed(SECRET, GAME_ID, n))).deck


def test_the_deal_card_time_is_configurable(monkeypatch):
    monkeypatch.setenv(DEAL_CARD_ENV, "0.5")
    assert TableConfig.from_env().deal_card_s == 0.5
    monkeypatch.delenv(DEAL_CARD_ENV)
    assert TableConfig.from_env().deal_card_s == 2.0


# --------------------------------------------------------------- the deal
def test_one_card_every_deal_card_s_and_rev_rises_with_each(tmp_path):
    table, clock = _new(tmp_path, config=replace(FAST, deal_card_s=2.0))
    seen: list[tuple[float, int, int]] = []

    async def main() -> None:
        task = table.start()

        def dealt() -> bool:
            rnd = table.game.round
            n = sum(len(h) for h in rnd.hands) if rnd is not None and rnd.phase == "deal" else -1
            if n >= 0 and (not seen or seen[-1][1] != n):
                seen.append((clock.t, n, table.rev))
            return n >= 10 or task.done()

        await drive(clock, dealt)
        await table.stop()

    asyncio.run(main())
    cards = [(t, n, rev) for t, n, rev in seen if n > 0]
    assert [n for _, n, _ in cards] == list(range(1, 11))
    assert [t for t, _, _ in cards] == [2.0 * n for n in range(1, 11)]
    assert all(b[2] > a[2] for a, b in itertools.pairwise(cards))


class DeclaringBot(RandomBot):
    """Declares its first option whenever it holds one."""

    async def declare(self, view: View, rng: random.Random) -> list[str] | None:
        options = view["decision"]["options"] if view["decision"] else []
        return list(options[0]) if options else None


def test_any_seat_declares_mid_deal_and_the_final_window_asks_in_turn(tmp_path):
    windows: list[tuple[int | None, list[int]]] = []
    table: LadderTable | None = None

    def policy(seat: int, view: Mapping[str, Any]) -> dict[str, Any] | None:
        assert table is not None
        rnd = view["round"]
        if rnd["deal"]["final"]:
            asked = [s for s in range(4) if table.view(s)["decision"] is not None]
            windows.append((rnd["turn"], asked))
            return {"type": "pass"}
        if view["decision"]["type"] != "declare":
            return seeded_policy(seat, view)
        options = view["decision"]["options"]
        return {"type": "declare", "cards": options[-1]} if options and seat == 1 else None

    for secret in range(30):
        table, clock = _new(tmp_path / str(secret), remote=(1, 3), house={0: DeclaringBot(), 2: RandomBot()})
        table._secret = bytes([secret]) * 32
        windows.clear()

        async def main(t: LadderTable = table, c: VirtualClock = clock) -> None:
            await _play_out(t, c, policy, until=lambda: t.game.round_no >= 2)

        asyncio.run(main())
        log = [r for r in _log(table) if r.round_no == 1]
        if {r.seat for r in log if r.kind == "declare"} >= {0, 1}:
            break
    else:
        pytest.fail("no seed let seats 0 and 1 both declare")
    assert {r.seat for r in log if r.kind == "declare"} >= {0, 1}
    assert all(r.auto == AUTO_NONE for r in log)
    # in the final window only the seat whose turn it is holds a decision
    assert windows and all(asked == [turn] for turn, asked in windows)


def test_a_declaration_in_the_final_window_asks_everyone_again(tmp_path):
    table, clock = _new(tmp_path, remote=(0, 1, 2, 3))

    def policy(seat: int, view: Mapping[str, Any]) -> dict[str, Any] | None:
        decision = view["decision"]
        if decision["type"] != "declare" or not view["round"]["deal"]["final"]:
            return None if decision["type"] == "declare" else seeded_policy(seat, view)
        options = decision["options"]
        if seat == 2 and options and not view["round"]["declarations"]:
            return {"type": "declare", "cards": options[0]}
        return {"type": "pass"}

    for secret in range(40):
        table, clock = _new(tmp_path / str(secret), remote=(0, 1, 2, 3))
        table._secret = bytes([secret]) * 32

        async def main(t: LadderTable = table, c: VirtualClock = clock) -> None:
            await _play_out(t, c, policy, until=lambda: t.game.round_no >= 2)

        asyncio.run(main())
        order = [(r.seat, r.kind) for r in _log(table) if r.round_no == 1 and r.kind in ("declare", "pass")]
        if (2, "declare") in order:
            break
    else:
        pytest.fail("no seed gave seat 2 a declaration")
    assert order == [(0, "pass"), (1, "pass"), (2, "declare"), (3, "pass"), (0, "pass"), (1, "pass"), (2, "pass")]


# ------------------------------------------------ revs and duplicates
async def _until_decision(table: LadderTable, clock: VirtualClock, seat: int, kind: str) -> None:
    def ready() -> bool:
        d = table.view(seat)["decision"]
        return d is not None and d["type"] == kind and (kind != "declare" or table.view(seat)["round"]["deal"]["final"])

    await drive(clock, ready)


def test_a_stale_or_future_rev_is_refused(tmp_path):
    table, clock = _new(tmp_path, remote=(0,))

    async def main() -> None:
        table.start()
        await _until_decision(table, clock, 0, "declare")
        rev = table.rev
        for bad in (rev - 1, rev + 1):
            with pytest.raises(LadderError) as info:
                await table.submit(0, bad, {"type": "pass"})
            assert info.value.code == "stale_rev" and info.value.status == 409
        await table.stop()

    asyncio.run(main())


def test_a_duplicate_submit_returns_the_stored_answer(tmp_path):
    table, clock = _new(tmp_path, remote=(0,))

    async def main() -> None:
        table.start()
        await _until_decision(table, clock, 0, "declare")
        rev = table.rev
        first = await table.submit(0, rev, {"type": "pass"})
        mine = [r for r in _log(table) if r.seat == 0]
        again = await table.submit(0, rev, {"type": "pass"})
        assert again == {**first, "duplicate": True}
        assert [r for r in _log(table) if r.seat == 0] == mine
        with pytest.raises(LadderError) as info:
            await table.submit(0, rev, {"type": "declare", "cards": ["BJ", "BJ"]})
        assert info.value.code in ("stale_rev", "not_your_turn")
        await table.stop()

    asyncio.run(main())


def test_a_seat_without_a_decision_is_not_your_turn(tmp_path):
    table, clock = _new(tmp_path, remote=(1,))

    async def main() -> None:
        driver = asyncio.ensure_future(Remote(table).run())
        table.start()
        await drive(clock, lambda: table.game.round is not None and len(table.game.round.hands[3]) >= 2)
        with pytest.raises(LadderError) as info:
            await table.submit(1, table.rev, {"type": "play", "cards": ["S2"]})
        assert info.value.code == "not_your_turn"
        with pytest.raises(LadderError) as info:
            await table.submit(0, table.rev, {"type": "pass"})
        assert info.value.code == "not_seated"
        with pytest.raises(LadderError) as info:
            await table.submit(1, table.rev, {"type": "fold"})
        assert info.value.code == "bad_action"
        await table.stop()
        driver.cancel()
        await asyncio.gather(driver, return_exceptions=True)

    asyncio.run(main())


# ------------------------------------------------- deadlines and strikes
def test_a_silent_seat_is_autoplayed_struck_and_forfeited(tmp_path):
    table, clock = _new(tmp_path, remote=(2,))

    async def main() -> None:
        await _play_out(table, clock, lambda _s, _v: None, until=lambda: table.game.round_no >= 2)

    asyncio.run(main())
    log = [r for r in _log(table) if r.seat == 2]
    autos = [r.auto for r in log]
    assert autos[:3] == [AUTO_TIMEOUT] * 3
    assert set(autos[3:]) == {AUTO_FORFEIT}
    strikes = table._rt.store.strikes(table.game_id)
    assert [(s.seat, s.kind) for s in strikes] == [(2, "timeout")] * 3
    assert table.forfeited == {2}
    assert table.strikes(2).in_row == 3
    # each timeout waited out the full deadline on the clock
    assert clock.t >= 3 * table.config.action_deadline_s


def test_eight_strikes_in_a_match_forfeit_even_when_never_three_in_a_row(tmp_path):
    table, clock = _new(tmp_path, remote=(1,))
    calls = Counter[int]()

    def policy(seat: int, view: Mapping[str, Any]) -> dict[str, Any] | None:
        if view["decision"]["type"] == "declare" and not view["round"]["deal"]["final"]:
            return None
        calls[seat] += 1
        return None if calls[seat] % 2 else seeded_policy(seat, view)

    async def main() -> None:
        await _play_out(table, clock, policy, until=lambda: 1 in table.forfeited or table.status != "active")

    asyncio.run(main())
    log = [r for r in _log(table) if r.seat == 1]
    timeouts = [r for r in log if r.auto == AUTO_TIMEOUT]
    assert len(timeouts) == 8 and table.forfeited == {1}
    assert table.strikes(1).match == 8 and table.strikes(1).in_row == 1


def _passes_only(_seat: int, view: Mapping[str, Any]) -> dict[str, Any] | None:
    """Passes in the final window and answers nothing else."""
    final = view["decision"]["type"] == "declare" and view["round"]["deal"]["final"]
    return {"type": "pass"} if final else None


def test_five_illegal_attempts_autoplay_with_a_strike(tmp_path):
    table, clock = _new(tmp_path, remote=(0,))

    async def main() -> None:
        driver = asyncio.ensure_future(Remote(table, _passes_only).run())
        table.start()
        await drive(clock, lambda: table.game.round is not None and table.view(0)["decision"] is not None
                    and table.view(0)["decision"]["type"] in ("bury", "play"))
        view = table.view(0)
        rev, kind, hand = view["rev"], view["decision"]["type"], view["round"]["hand"]
        missing = next(c for c in ("BJ", "LJ", "SA", "HA", "S2", "H2", "D2", "C2") if c not in hand)
        bad = {"type": kind, "cards": [missing, *hand[:7]] if kind == "bury" else [missing]}
        lefts = []
        for _ in range(5):
            with pytest.raises(LadderError) as info:
                await table.submit(0, rev, bad)
            assert info.value.code == "illegal_action" and info.value.status == 422
            lefts.append(info.value.extra["attempts_left"])
        assert lefts == [4, 3, 2, 1, 0]
        assert info.value.extra["autoplayed"] is True
        row = [r for r in _log(table) if r.seat == 0][-1]
        assert (row.auto, row.kind, row.rev) == (AUTO_ILLEGAL, kind, rev)
        assert [(s.seat, s.kind) for s in table._rt.store.strikes(table.game_id)] == [(0, "illegal_cap")]
        assert table.strikes(0).in_row == 1
        with pytest.raises(LadderError) as info:
            await table.submit(0, rev, bad)
        assert info.value.code == "stale_rev" and info.value.extra["reason"] == "autoplayed"
        await table.stop()
        driver.cancel()
        await asyncio.gather(driver, return_exceptions=True)

    asyncio.run(main())


# --------------------------------------------------------- throw downgrade
def _thrower(seat: int, view: Mapping[str, Any]) -> dict[str, Any] | None:
    """Leads every plain card of its longest side suit at once: a throw
    the engine often downgrades."""
    decision = view["decision"]
    if decision["type"] != "play" or decision["legal"]["kind"] != "lead":
        return seeded_policy(seat, view)
    trump = view["round"]["trump"]
    rank = view["round"]["trump_rank"]
    plain = [c for c in view["round"]["hand"] if c not in ("BJ", "LJ") and c[1:] != rank and c[0] != trump["suit"]]
    by_suit = Counter(c[0] for c in plain)
    if not by_suit:
        return seeded_policy(seat, view)
    suit = by_suit.most_common(1)[0][0]
    cards = [c for c in plain if c[0] == suit]
    return {"type": "play", "cards": cards} if len(set(cards)) > 1 else seeded_policy(seat, view)


def test_a_failed_throw_reports_what_was_played(tmp_path):
    table, clock = _new(tmp_path, remote=(0, 1, 2, 3))

    async def main() -> Remote:
        return await _play_out(table, clock, _thrower,
                               until=lambda: any(r.played is not None for r in _log(table)) or table.game.round_no > 3)

    remote = asyncio.run(main())
    downgrades = [(a, r) for _, a, r in remote.replies if isinstance(r, dict) and r["downgraded"]]
    assert downgrades, "no throw was downgraded"
    action, reply = downgrades[0]
    assert reply["played"] != action["cards"]
    assert not Counter(reply["played"]) - Counter(action["cards"])
    row = next(r for r in _log(table) if r.played is not None)
    assert list(row.played or ()) == reply["played"] and list(row.cards) == action["cards"]
    assert table.view(0)["round"]["notice"] is None or table.view(0)["round"]["notice"]["kind"] == "failed_throw"


# -------------------------------------------------- cancel and pause
def test_a_cancel_while_awaiting_a_remote_seat_commits_nothing(tmp_path):
    table, clock = _new(tmp_path, remote=(3,))

    async def main() -> None:
        task = table.start()
        await _until_decision(table, clock, 3, "declare")
        before = (_log(table), _state(table), table.view(3)["round"])
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await table.stop()
        assert _log(table) == before[0]
        assert table.view(3)["round"] == before[2]
        assert table.status == "paused"
        with pytest.raises(LadderError) as info:
            await table.submit(3, table.rev, {"type": "pass"})
        assert info.value.code == "paused" and info.value.status == 503
        assert _log(table) == before[0]
        clock.advance()
        await settle()
        assert _log(table) == before[0]

    asyncio.run(main())


class SlowBot(RandomBot):
    def __init__(self) -> None:
        self.thinking = asyncio.Event()
        self.release = asyncio.Event()

    async def bury(self, view: View, rng: random.Random) -> list[str]:
        self.thinking.set()
        await self.release.wait()
        return await super().bury(view, rng)


def test_a_cancel_while_a_house_bot_thinks_commits_nothing(tmp_path):
    slow = {s: SlowBot() for s in range(4)}
    table, clock = _new(tmp_path, house=slow)

    async def main() -> None:
        table.start()
        await drive(clock, lambda: any(b.thinking.is_set() for b in slow.values()))
        before = _log(table)
        rev = table.rev
        await table.stop()
        for b in slow.values():
            b.release.set()
        await settle()
        assert _log(table) == before
        assert table.rev == rev
        assert table.game.round is not None and table.game.round.phase == "bury"

    asyncio.run(main())


class SlowDeclarer(RandomBot):
    """Picks its first declaration, then waits to be released before
    answering."""

    def __init__(self) -> None:
        self.thinking = asyncio.Event()
        self.release = asyncio.Event()
        self.choice: list[str] = []

    async def declare(self, view: View, rng: random.Random) -> list[str] | None:
        decision = view["decision"]
        if decision is None or not decision["options"] or view["round"]["deal"]["final"]:
            return None
        self.choice = list(decision["options"][0])
        self.thinking.set()
        await self.release.wait()
        return self.choice


def _strength(cards: list[str]) -> int:
    return {"LJ": 3, "BJ": 4}.get(cards[0], 1) if len(cards) == 2 and cards[0] in ("LJ", "BJ") else len(cards)


def test_a_declaration_overtaken_while_a_house_bot_thinks_is_dropped(tmp_path):
    for secret in range(40):
        slow = SlowDeclarer()
        table, clock = _new(tmp_path / str(secret), remote=(1,), house={0: slow, 2: RandomBot(), 3: RandomBot()})
        table._secret = bytes([secret]) * 32

        async def main(t: LadderTable = table, c: VirtualClock = clock, slow: SlowDeclarer = slow) -> bool:
            t.start()
            await drive(c, lambda: slow.thinking.is_set() or t.game.round_no > 1)
            decision = t.view(1)["decision"] if slow.thinking.is_set() else None
            options = decision["options"] if decision is not None and decision["type"] == "declare" else []
            if not options or _strength(options[-1]) < _strength(slow.choice):
                await t.stop()
                return False
            # seat 1 shows at least that strength first; seat 0's choice is no longer stronger
            await t.submit(1, t.rev, {"type": "declare", "cards": options[-1]})
            before = _log(t)
            slow.release.set()
            await settle()
            after = _log(t)
            assert after == before, "an overtaken house declaration was committed"
            await t.stop()
            return True

        if asyncio.run(main()):
            break
    else:
        pytest.fail("no seed let seat 1 declare while seat 0 thought")


# ----------------------------------------------------------------- resume
def _uninterrupted(tmp: Path, remote: tuple[int, ...], start: str) -> tuple[list[ActionRow], tuple[object, ...]]:
    table, clock = _new(tmp, remote=remote, config=TableConfig(start_level=start))

    async def main() -> None:
        await _play_out(table, clock)

    asyncio.run(main())
    return _log(table), _state(table)


def _killed_and_resumed(tmp: Path, remote: tuple[int, ...], start: str, *, kill_at: int,
                        run_db: Any = inline_db) -> tuple[list[ActionRow], tuple[object, ...], int]:
    table, clock = _new(tmp, remote=remote, config=TableConfig(start_level=start), run_db=run_db)

    async def first() -> None:
        await _play_out(table, clock, until=lambda: table.rev >= kill_at or table.status != "active")

    asyncio.run(first())
    killed_rev = table.rev
    store = table._rt.store
    row = store.game(table.game_id)
    assert row is not None and row.status == "active"
    clock2 = VirtualClock()
    again = LadderTable.resume(Runtime(store, clock2, inline_db), table.game_id, house_bot)
    assert again.replaying or not store.actions(table.game_id)

    async def second() -> None:
        await _play_out(again, clock2)

    asyncio.run(second())
    return _log(again), _state(again), killed_rev


@pytest.mark.parametrize("remote", [(0, 1, 2, 3), (1, 2)])
def test_a_game_killed_anywhere_resumes_bit_identically(tmp_path, remote):
    want_log, want_state = _uninterrupted(tmp_path / "whole", remote, "K")
    assert want_state[1] == "finished"
    rng = random.Random(7)
    # the last few revs can pass without a pause to stop at
    points = sorted(rng.sample(range(2, int(want_state[0] * 0.9)), 6))
    for kill_at in points:
        got_log, got_state, killed = _killed_and_resumed(tmp_path / f"k{kill_at}", remote, "K", kill_at=kill_at)
        assert killed >= kill_at
        assert got_log == want_log, kill_at
        assert got_state == want_state, kill_at


def test_a_kill_after_the_write_and_before_the_apply_resumes_from_the_log(tmp_path):
    want_log, want_state = _uninterrupted(tmp_path / "whole", (0, 2), "K")
    # a write of a remote seat's answer, then of a house seat's move
    for n, seat in ((len(want_log) // 2, 0), (len(want_log) // 3, 1)):
        nth = next(i for i, r in enumerate(want_log) if i >= n and r.seat == seat)
        died: list[int] = []

        async def dies_after_write[T](fn: Callable[[], T], nth: int = nth, died: list[int] = died) -> T:
            out = fn()
            args = getattr(fn, "args", ())
            if args and isinstance(args[0], ActionRow) and args[0].seq == nth and not died:
                died.append(nth)
                raise asyncio.CancelledError
            return out

        got_log, got_state, _ = _killed_and_resumed(tmp_path / f"k{seat}", (0, 2), "K", kill_at=10**9,
                                                    run_db=dies_after_write)
        assert died == [nth]
        assert got_log == want_log
        assert got_state == want_state


def test_a_deadline_open_at_the_kill_starts_afresh_on_resume(tmp_path):
    table, clock = _new(tmp_path, remote=(2,))

    def waiting(t: LadderTable) -> bool:
        return t.game.round is not None and t.deadline_ms(2) is not None

    async def first() -> None:
        table.start()
        await drive(clock, lambda: waiting(table))
        await table.stop()

    asyncio.run(first())
    assert [r for r in _log(table) if r.seat == 2] == []
    clock2 = VirtualClock()
    clock2.t = 1000.0
    again = LadderTable.resume(Runtime(table._rt.store, clock2, inline_db), table.game_id, house_bot)

    async def second() -> None:
        again.start()
        await drive(clock2, lambda: waiting(again))
        assert again.deadline_ms(2) == 30_000
        await drive(clock2, lambda: any(r.seat == 2 for r in _log(again)))
        await again.stop()

    asyncio.run(second())
    row = next(r for r in _log(again) if r.seat == 2)
    assert row.auto == AUTO_TIMEOUT
    assert clock2.t == 1030.0
    assert again.rev > table.rev


def test_resume_refuses_a_log_that_does_not_fit(tmp_path):
    table, clock = _new(tmp_path, remote=(0, 1, 2, 3))

    async def first() -> None:
        await _play_out(table, clock, until=lambda: len(_log(table)) >= 12)

    asyncio.run(first())
    store = table._rt.store
    conn = sqlite3.connect(store.path)
    conn.execute("UPDATE ladder_actions SET rev = rev + 1000 WHERE seq = 3")
    conn.commit()
    conn.close()
    again = LadderTable.resume(Runtime(store, VirtualClock(), inline_db), table.game_id, house_bot)

    async def second() -> None:
        task = again.start()
        await settle()
        assert task.done()
        with pytest.raises(Exception, match="log entry"):
            task.result()

    asyncio.run(second())
    assert again.status == "failed"
