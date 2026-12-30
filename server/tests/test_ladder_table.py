"""A ladder match (``shengji.ladder.table``) on a virtual clock: the slow
live deal, the final window in turn, deadlines, strikes and forfeits,
illegal attempts, duplicates and stale revs, and a cancel that commits
nothing. Resuming from the log is in ``test_ladder_table_resume``."""
from __future__ import annotations

import asyncio
import itertools
import random
from collections import Counter
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

import pytest

from shengji.engine.round import Round
from shengji.ladder.house import RandomBot, View
from shengji.ladder.store import RoundRow
from shengji.ladder.table import (AUTO_ILLEGAL, AUTO_NONE, AUTO_TIMEOUT, DEAL_CARD_ENV, LadderError,
                                  LadderTable, TableConfig, round_seed)
from shengji.ladder.view import DEAL_CARDS
from shengji.ladder.watch import round_listing, watch_round
from tests.ladder_table_helpers import (FAST, GAME_ID, SECRET, Remote, VirtualClock, _final_turn, _log, _new, _play_out, _state, drive, seeded_policy, settle)

# ------------------------------------------------------------ full games
@pytest.mark.parametrize(("start", "seed"), [("2", 0), ("10", 1), ("K", 2)])
def test_four_random_bots_finish_a_full_game_to_a(tmp_path, start, seed):
    table, clock = _new(tmp_path, config=TableConfig(start_level=start), secret=bytes([seed]) * 32)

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
        table, clock = _new(tmp_path / str(secret), remote=(1, 3), house={0: DeclaringBot(), 2: RandomBot()}, secret=bytes([secret]) * 32)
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
        table, clock = _new(tmp_path / str(secret), remote=(0, 1, 2, 3), secret=bytes([secret]) * 32)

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
def test_active_turn_matches_every_remote_view_through_a_game(tmp_path, monkeypatch):
    table, clock = _new(tmp_path, remote=(0, 1, 2, 3), config=TableConfig(start_level="K"))
    original = table.view
    observed = set()

    def checked(seat):
        view = original(seat)
        offered = view["decision"] is not None
        assert table.remote_to_act(seat) == offered
        observed.add((table._rnd.phase, offered))
        return view

    assert not table.remote_to_act(0)
    monkeypatch.setattr(table, "view", checked)
    asyncio.run(_play_out(table, clock))
    assert {("deal", False), ("deal", True), ("declare", True), ("bury", True), ("play", True)} <= observed
    assert not any(table.remote_to_act(seat) for seat in range(4))


def test_levels_restart_between_the_games_of_a_match_and_stay_after_its_last(tmp_path):
    table, _ = _new(tmp_path, config=TableConfig(start_level="K", games_to_win=2))
    row = table._rt.store.game(GAME_ID)
    assert row is not None
    # team 0 defends every round: up to A, then a game won, twice
    rounds = [RoundRow(GAME_ID, n, banker=2 * (n % 2), banker_declared=False, trump="S", attacker_points=40,
                       kitty_points=0, winner_team=0, level_change=1) for n in (1, 2, 3, 4)]
    assert [round_listing(row, rounds[:n])["levels"] for n in range(5)] == [
        ["K", "K"], ["A", "K"], ["K", "K"], ["A", "K"], ["A", "K"]]


def test_a_forfeit_ends_the_game_where_it_stands(tmp_path):
    table, clock = _new(tmp_path, remote=(0, 2))
    asyncio.run(_play_out(table, clock, lambda s, v: seeded_policy(s, v) if s == 0 or v["match"]["round_no"] < 3 else None))
    store = table._rt.store
    assert table.status == "finished" and table.forfeited == {2} and table.game.round_no == 3
    log, row = _log(table), store.game(GAME_ID)
    assert [r.auto for r in log if r.seat == 2][-3:] == [AUTO_TIMEOUT] * 3
    assert (log[-1].seat, log[-1].auto) == (2, AUTO_TIMEOUT)
    assert row is not None and row.status == "finished" and row.rated and row.result is not None
    assert (row.result["forfeited"], row.result["winner_team"], row.result["rounds"]) == ([2], None, 2)
    assert [r.round_no for _, r in store.rated_rounds()] == [1, 2]
    assert [(s.seat, s.kind) for s in store.strikes(GAME_ID)] == [(2, "timeout")] * 3
    view = table.view(0)
    assert view["forfeited"] == [2] and view["status"] == "finished" and view["decision"] is None
    # every finished round still replays, the last one marked as the last
    docs = [watch_round(store, GAME_ID, n) for n in (1, 2)]
    assert [d is not None and d["last"] for d in docs] == [False, True]


@pytest.mark.parametrize("final", [False, True])
def test_a_forfeit_on_a_rounds_last_play(tmp_path, final):
    everyone = (0, 1, 2, 3)
    whole, clock = _new(tmp_path / "whole", remote=everyone)
    asyncio.run(_play_out(whole, clock))
    ends = {r.round_no: r for r in _log(whole)}
    number = max(ends) if final else 1
    missed = ends[number]
    table, clock = _new(tmp_path / "missed", remote=everyone, config=replace(FAST, strikes_in_row=1))
    asyncio.run(_play_out(table, clock, lambda s, v: None if v["rev"] == missed.rev else seeded_policy(s, v)))
    store, row = table._rt.store, table._rt.store.game(GAME_ID)
    assert table.forfeited == {missed.seat} and row is not None and row.result is not None
    # the play was forced, so the round ended as it would have; only the match's last round decides a winner
    whole_row = whole._rt.store.game(GAME_ID)
    assert whole_row is not None and whole_row.result is not None
    # a won game shows the levels its last round was played at, not the next game's
    assert round_listing(whole_row, whole._rt.store.rounds(GAME_ID))["levels"][whole_row.result["winner_team"]] == "A"
    assert row.result["winner_team"] == (whole_row.result["winner_team"] if final else None)
    assert row.result["rounds"] == number == len(store.rounds(GAME_ID))
    assert len(store.rated_rounds()) == number - 1
    doc = watch_round(store, GAME_ID, number)
    assert doc is not None and doc["last"] and doc["events"][-1]["game_over"] is final


def test_the_first_of_two_silent_seats_to_strike_out_ends_the_game(tmp_path):
    table, clock = _new(tmp_path, remote=(1, 2))
    asyncio.run(_play_out(table, clock, lambda _s, _v: None))
    [gone] = table.forfeited
    other = 3 - gone
    assert table.status == "finished" and table.strikes(other).in_row < 3
    assert table._rt.store.forfeits(f"b_r{gone}") == (1, None)
    assert table._rt.store.forfeits(f"b_r{other}") == (0, None)


def test_a_silent_seat_is_autoplayed_struck_and_forfeited(tmp_path):
    table, clock = _new(tmp_path, remote=(2,))

    async def main() -> None:
        await _play_out(table, clock, lambda _s, _v: None, until=lambda: table.game.round_no >= 2)

    asyncio.run(main())
    log = [r for r in _log(table) if r.seat == 2]
    autos = [r.auto for r in log]
    assert autos == [AUTO_TIMEOUT] * 3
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
        table, clock = _new(tmp_path / str(secret), remote=(1,), house={0: slow, 2: RandomBot(), 3: RandomBot()}, secret=bytes([secret]) * 32)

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


@pytest.mark.parametrize("late", [True, False])
def test_an_answer_after_the_deadline_loses_to_the_timeout_whatever_the_timer(tmp_path, late):
    table, clock = _new(tmp_path, remote=(0,))

    async def main() -> None:
        table.start()
        await drive(clock, lambda: _final_turn(table, 0))
        rev = table.rev
        deadline = table._open[0].deadline
        # the clock passes (or nears) the deadline before the timer callback runs
        clock.t = deadline + 0.01 if late else deadline - 0.01
        if late:
            assert table.deadline_ms(0) == 0
            with pytest.raises(LadderError) as info:
                await table.submit(0, rev, {"type": "pass"})
            assert info.value.code == "stale_rev" and info.value.extra["reason"] == "autoplayed"
        else:
            reply = await table.submit(0, rev, {"type": "pass"})
            assert reply["ok"] and not reply["duplicate"]
        clock.advance()
        await settle()
        rows = [r for r in _log(table) if r.seat == 0]
        assert len(rows) == 1
        assert (rows[0].rev, rows[0].kind) == (rev, "pass")
        assert rows[0].auto == (AUTO_TIMEOUT if late else AUTO_NONE)
        strikes = [(x.seat, x.rev, x.kind) for x in table._rt.store.strikes(table.game_id)]
        assert strikes == ([(0, rev, "timeout")] if late else [])
        await table.stop()

    asyncio.run(main())
