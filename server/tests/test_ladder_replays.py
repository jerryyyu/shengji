"""House R56's replays of rated rounds (``shengji.ladder.replays``): the deal
each replay gets, giving way to games and rooms, failures, and what a fit
does with the results."""
from __future__ import annotations

import asyncio
import random
from dataclasses import replace
from functools import partial
from typing import Any, cast

import pytest

from shengji.ai.smart import SmartBot
from shengji.ladder import ratings, replays, routes
from shengji.ladder.model_worker import HouseUnavailable, ModelWorker, decide_on_view
from shengji.ladder.replays import Replay, Replayer
from shengji.ladder.store import LadderStore, RoundRow
from shengji.ladder.watch import watch_round
from tests.ladder_routes_helpers import SETTINGS, Env
from tests.ladder_table_helpers import _new, _play_out, drive, seeded_policy
from tests.test_ladder_ratings import TRUE, _add_game, _round


class _Worker:
    """House R56's worker with the hand-written bot in its place."""

    def __init__(self) -> None:
        self.wanted = False
        self.offered = True
        self.asked: list[dict] = []
        self.breaks: Any = lambda _view: False

    def offers(self, policy: str) -> bool:
        return self.offered and policy == "r56"

    async def decide(self, policy, kind, view, *, seed):
        assert policy == "r56" and not self.wanted
        self.asked.append({"kind": kind, "view": view, "seed": seed})
        if self.breaks(view):
            raise HouseUnavailable("no answer")
        return decide_on_view(SmartBot(), kind, view, seed=seed)


def _played(tmp_path) -> tuple[LadderStore, Any, _Worker, Replayer]:
    table, clock = _new(tmp_path, remote=(0, 1, 2, 3))
    asyncio.run(_play_out(table, clock, seeded_policy))
    store = table._rt.store
    assert store.rated_rounds()
    worker = _Worker()
    return store, table._rt, worker, Replayer(table._rt, cast("ModelWorker", worker))


def _saved(store: LadderStore) -> dict[tuple[str, int], Replay]:
    return store.using(replays.saved)


def _run(rt, step):
    """``step`` to its end on the virtual clock."""
    async def go():
        task = asyncio.ensure_future(step)
        await drive(rt.clock, task.done)
        return task.result()
    return asyncio.run(go())


def test_each_rated_round_is_replayed_once_from_its_own_deal(tmp_path):
    store, rt, worker, replayer = _played(tmp_path)
    game, = store.recent_games()
    assert _run(rt, replayer.next_game()) is True
    rounds = store.rounds(game["id"])
    first = _saved(store)
    assert sorted(first) == [(game["id"], r.round_no) for r in rounds]
    assert _run(rt, replayer.next_game()) is False
    assert replayer.health() == {"done": len(rounds), "failed": 0}
    for r in rounds:
        shown = watch_round(store, game["id"], r.round_no)
        assert shown is not None
        start = shown["events"][0]
        asked = [a["view"] for a in worker.asked if a["view"]["match"]["round_no"] == r.round_no]
        final = [v for v in asked if v["phase"] != "declare" or v["round"]["deal"]["final"]]
        for view in final[:1]:
            dealt = sorted(c for i, c in enumerate(start["deck"][:100]) if i % 4 == view["you"])
            assert set(dealt) <= set(view["round"]["hand"])
        assert {v["round"]["trump_rank"] for v in asked} == {start["trump_rank"]}
        assert all(v["match"]["levels"] == start["levels"] for v in asked)
        if r.round_no > 1:
            assert first[game["id"], r.round_no].banker == start["banker"]
    # again from the same secret: the same decisions and results
    again = Replayer(rt, cast("ModelWorker", worker))
    row = store.game(game["id"])
    assert row is not None
    assert _run(rt, again.play(row, rounds, number=1)) == first[game["id"], 1]


def test_a_replay_waits_for_games_and_rooms_and_rests_between_decisions(tmp_path):
    _store, rt, worker, replayer = _played(tmp_path)
    decide = worker.decide

    async def slow(*args, **kw):
        await rt.clock.sleep(2.0)
        return await decide(*args, **kw)

    worker.decide = slow

    async def go():
        worker.wanted = True
        task = asyncio.ensure_future(replayer.next_game())
        until = rt.clock.now() + 5
        await drive(rt.clock, lambda: rt.clock.now() >= until)
        assert not worker.asked
        worker.wanted, began = False, rt.clock.now()
        await drive(rt.clock, lambda: len(worker.asked) >= 10)
        assert rt.clock.now() - began >= 10 * 2.0 + 9 * 2.0
        task.cancel()

    asyncio.run(go())


def test_a_round_that_fails_twice_is_left_and_the_rest_go_on(tmp_path):
    store, rt, worker, replayer = _played(tmp_path)
    game, = store.recent_games()
    worker.breaks = lambda view: view["match"]["round_no"] == 1
    assert [_run(rt, replayer.next_game()) for _ in range(4)] == [False, False, True, False]
    assert sorted(n for _, n in _saved(store)) == [r.round_no for r in store.rounds(game["id"])][1:]
    assert replayer.health()["failed"] == 2


def test_only_rated_rounds_are_replayed(tmp_path):
    store = LadderStore(tmp_path / "ladder.db")
    seats = ["b_a", "b_b", "b_c", "b_d"]
    for name, status in (("g_void", "void"), ("g_unrated", "finished"), ("g_live", "active")):
        _add_game(store, name, seats, [_named(name)], status=status, rated=False)
    find = partial(replays.missing, frozenset())
    assert store.using(find) is None
    _add_game(store, "g_rated", seats, [_named("g_rated")])
    assert store.using(find) == ("g_rated", [1])
    assert store.using(partial(replays.missing, frozenset({("g_rated", 1)}))) is None


def _named(game_id: str) -> RoundRow:
    return RoundRow(game_id, 1, 0, True, "S", 0, 0, 0, 1)


# ------------------------------------------------------------- the fit
def _lucky(games: int = 200, per_game: int = 20, seed: int = 3):
    """A league whose cards decide as much as its players, and each deal's
    replay between equals."""
    rng = random.Random(seed)
    pool = {b: 1000.0 if b.startswith("h_") and b != "h_r56" else r for b, r in TRUE.items() if b != "h_random"}
    rounds, again = [], {}
    for g in range(games):
        seats = rng.sample(sorted(pool), 4)
        for n in range(1, per_game + 1):
            base = _round(f"g_{g:03}", n, seats, rng)
            team = base.banker % 2
            cards = rng.gauss(0, 1.0)
            skill = sum((0.5 if s % 2 == team else -0.5) * pool[b] for s, b in enumerate(seats)) / 400
            won, luck = skill + cards + rng.gauss(0, .5) > 0, cards + rng.gauss(0, .5) > 0
            rounds.append((seats, replace(base, winner_team=team if won else 1 - team, level_change=1)))
            again[f"g_{g:03}", n] = Replay(f"g_{g:03}", n, base.banker, team if luck else 1 - team, 1)
    return rounds, again


def test_replays_narrow_the_errors_and_leave_the_ratings_centred():
    rounds, again = _lucky()
    plain, fitted = ratings.fit(rounds), ratings.fit(rounds, replays=again)
    assert (plain.replayed, fitted.replayed) == (0, len(rounds)) and fitted.converged
    before, after = ({r.bot_id: r for r in f.ratings} for f in (plain, fitted))
    free = [b for b in before if b not in ratings.ANCHORS]
    assert free
    for bot in free:
        assert after[bot].se < 0.92 * before[bot].se
        assert abs(after[bot].rating - before[bot].rating) < 3 * before[bot].se
    assert fitted.banker == pytest.approx(plain.banker, abs=10)


def test_random_replays_change_nothing_that_matters():
    rounds, again = _lucky()
    rng = random.Random(1)
    noise = {key: replace(r, winner_team=rng.randrange(2)) for key, r in again.items()}
    plain, fitted = ratings.fit(rounds), ratings.fit(rounds, replays=noise)
    for a, b in zip(plain.ratings, fitted.ratings, strict=True):
        assert b.rating == pytest.approx(a.rating, abs=3) and b.se == pytest.approx(a.se, rel=0.05)


def test_a_fit_waits_until_most_rounds_are_replayed():
    rounds, again = _lucky(games=40)
    keys = sorted(again)
    some = {k: again[k] for k in keys[:int(0.89 * len(keys))]}
    assert ratings.fit(rounds, replays=some) == ratings.fit(rounds)
    most = {k: again[k] for k in keys[:int(0.95 * len(keys))]}
    assert ratings.fit(rounds, replays=most).replayed == len(most)


def test_too_few_rounds_of_a_kind_of_banker_are_left_as_they_were():
    rounds, again = _lucky(games=4)
    assert ratings.fit(rounds, replays=again) == ratings.fit(rounds)


def test_a_replay_that_arrives_alone_starts_a_new_fit(tmp_path):
    store, rt, _worker, replayer = _played(tmp_path)
    assert ratings.refit(store) is not None and ratings.refit(store) is None
    _run(rt, replayer.next_game())
    assert ratings.refit(store) is not None and ratings.refit(store) is None


# ------------------------------------------------------------- the switch
def test_the_job_runs_only_when_switched_on_and_stops_with_the_ladder(tmp_path):
    async def go(*, on: bool) -> None:
        env = await Env(tmp_path / str(on), settings=replace(SETTINGS, replays=on)).start()
        replayer = env.ladder.replayer
        assert (replayer is not None) is on
        assert routes.health().get("replays") == ({"done": 0, "failed": 0} if on else None)
        running = [t for t in asyncio.all_tasks() if t.get_name() == "ladder replays"]
        assert len(running) == on
        await env.close()
        assert all(t.done() for t in running)

    asyncio.run(go(on=False))
    asyncio.run(go(on=True))
    from shengji.ladder.config import load
    assert not load({}).replays and load({"SHENGJI_LADDER_REPLAYS": "1"}).replays
