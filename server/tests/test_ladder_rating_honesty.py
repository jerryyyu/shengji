"""What the board claims about a bot: an error that covers the truth, a rank
that follows the rating, and which bots it leaves off. Then House R56's replays
of rated rounds (``ladder.replays``), which take the cards' luck out of a
rating: the deal and the turns each replay gets, giving way to games and
rooms, failures, shutdown, and what a fit does with the results."""
from __future__ import annotations

import asyncio
import random
import sqlite3
import statistics
import time
from contextlib import closing
from dataclasses import replace
from functools import partial
from typing import Any, cast

import pytest

from shengji.ai.smart import SmartBot
from shengji.api.ratings import round_score
from shengji.ladder import matchmaker, ratings, replays, routes
from shengji.ladder.house import ModelBot
from shengji.ladder.model_worker import HouseUnavailable, ModelWorker, _Bots, decide_on_view
from shengji.ladder.replays import Replay, Replayer
from shengji.ladder.store import LadderStore, RatingRow, RoundRow
from shengji.ladder.watch import watch_round
from tests.ladder_routes_helpers import ADMIN, SETTINGS, Env
from tests.ladder_table_helpers import _new, _play_out, drive, seeded_policy
from tests.test_ladder_house import _until, _worker, cheap_env, sf_package  # noqa: F401 - fixtures
from tests.test_ladder_ratings import TRUE as STRENGTHS, _add_game, _all_house, _round
from tests.test_ladder_routes import run

TRUE = {"b_a": 1040.0, "b_b": 990.0, "b_c": 960.0, "b_d": 1010.0, "h_standard": 1000.0, "h_r56": 1059.0}


def _play(seats: list[str], rng: random.Random, gid: str, *, graded: bool) -> list[tuple[list[str], RoundRow]]:
    """Twenty rounds whose expected score is the model's: graded as real rounds
    are (a narrow win or a takeover), or all-or-nothing."""
    # (team 0 wins, levels) at each end; its score is worth the same whoever is banker
    high, low = ((True, 1), (False, 0)) if graded else ((True, 3), (False, 3))
    top, bottom = round_score(*high), round_score(*low)
    gap = (TRUE[seats[0]] + TRUE[seats[2]] - TRUE[seats[1]] - TRUE[seats[3]]) / 2 + 40
    p = 1 / (1 + 10 ** (-gap / 400))
    out = []
    for n in range(1, 21):
        won, levels = high if rng.random() < (p - bottom) / (top - bottom) else low
        out.append((seats, RoundRow(gid, n, 0, False, "S", 0, 0, 0 if won else 1, levels)))
    return out


@pytest.mark.parametrize("graded", [True, False])
def test_the_published_error_matches_the_spread_of_repeated_ladders(graded):
    off, reported, dispersion = [], [], []
    for seed in range(40):
        rng = random.Random(seed)
        rounds = []
        for g in range(120):      # long enough that the starting dispersion and the pull to 1000 have faded
            rounds += _play(rng.sample(sorted(TRUE), 4), rng, f"g{g}", graded=graded)
        fit = ratings.fit(rounds)
        dispersion.append(fit.dispersion)
        for row in fit.ratings:
            if row.bot_id not in ratings.ANCHORS:
                off.append(row.rating - TRUE[row.bot_id])
                reported.append(row.se)
    ratio = statistics.mean(reported) / statistics.pstdev(off)
    covered = statistics.mean(abs(d) <= ratings.Z95 * se for d, se in zip(off, reported, strict=True))
    assert 0.8 < ratio < 1.3, ratio
    assert 0.90 < covered < 0.995, covered
    assert (statistics.mean(dispersion) < 0.15) == graded


def test_a_first_game_does_not_look_certain():
    """The fit bends to a bot's only game, so its own residuals say nothing."""
    rounds = _play(["b_a", "h_standard", "b_b", "h_r56"], random.Random(1), "g", graded=True)
    for row in ratings.fit(rounds).ratings:
        assert row.bot_id in ratings.ANCHORS or row.se > 25.0


def _fitted(store, rows: dict[str, tuple[float, float]]) -> None:
    store.save_fit(n_rounds=1, gauge='{"anchors": {}, "banker": {}}', keep=5, rows=[
        RatingRow(bot_id=b, rating=r, se=se, rounds=200, partners=3, provisional=False) for b, (r, se) in rows.items()])


def test_rank_follows_the_rating_however_uncertain(tmp_path):
    async def body(env: Env) -> None:
        for i, name in enumerate(("Lucky", "Steady")):
            await env.register(name, f"10.0.{i}.1")
        _all_house(env.store)
        _fitted(env.store, {env.ids["Lucky"]: (1090.0, 50.0), env.ids["Steady"]: (1020.0, 5.0),
                            "h_standard": (1000.0, 0.0), "h_r56": (1059.0, 0.0)})
        board = ratings.leaderboard(env.store, ["h_standard", "h_r56"])["bots"]
        assert [(b["rank"], b["name"]) for b in board] == [
            (1, "Lucky"), (2, "House R56"), (3, "Steady"), (4, "House Standard")]

    run(tmp_path, body)


def test_a_raised_minimum_takes_ranks_away_at_the_next_start_without_a_new_round(tmp_path, monkeypatch):
    async def body(env: Env) -> None:
        await env.register("Ours", "10.0.0.1")
        _all_house(env.store)
        ours = env.ids["Ours"]
        for g, partner in enumerate(("h_random", "h_heuristic")):
            other = {"h_random": "h_heuristic", "h_heuristic": "h_random"}[partner]
            _add_game(env.store, f"g{g}", [ours, other, partner, "h_standard"],
                      [RoundRow(f"g{g}", n, 0, True, "S", 40, 0, n % 2, 1) for n in range(1, 101)])
        with monkeypatch.context() as patch:
            patch.setattr(ratings, "PROVISIONAL_ROUNDS", 100)
            assert ratings.refit(env.store) is not None
            assert (await env.call("GET", f"/bots/{ours}")).json()["rank"] is not None

        reopened = LadderStore(tmp_path / "ladder.db")
        assert ratings.refit(reopened) is not None
        entry = next(b for b in ratings.leaderboard(reopened, ["h_standard"])["bots"] if b["id"] == ours)
        assert entry["rounds"] == 200 and entry["rank"] is None and entry["provisional"]
        profile = (await env.call("GET", f"/bots/{ours}")).json()
        assert profile["rank"] is None and profile["placement_needed"] == {"rounds": 300, "partners": 0}
        assert ratings.refit(reopened) is None      # once is enough

    run(tmp_path, body)


def test_retired_and_hidden_bots_leave_the_board_but_keep_their_pages_and_the_fit(tmp_path):
    async def body(env: Env) -> None:
        admin = {"authorization": f"Bearer {ADMIN}"}
        for i, name in enumerate(("Ours", "Theirs")):
            await env.register(name, f"10.0.{i}.1")
        _all_house(env.store)
        ours, theirs = env.ids["Ours"], env.ids["Theirs"]
        seats = [ours, "h_heuristic", theirs, "h_random"]
        _add_game(env.store, "g", seats, [RoundRow("g", n, 0, True, "S", 40, 0, n % 2, 1) for n in range(1, 121)])
        assert ratings.refit(env.store) is not None

        async def board() -> list[str]:
            return [b["id"] for b in (await env.call("GET", "/leaderboard")).json()["bots"]]

        # this server seats Random only, so Heuristic is retired here
        assert set(await board()) == {ours, theirs, "h_random"}
        retired = (await env.call("GET", "/bots/h_heuristic")).json()
        assert retired["rank"] is None and retired["rounds"] == 120 and retired["standing"]["rating"] is not None

        path = f"/admin/bots/{ours}/hidden"
        before = (await env.call("GET", f"/bots/{ours}")).json()["standing"]
        assert (await env.call("POST", path, bot="Ours", json={"hidden": True})).status_code == 401
        assert (await env.call("POST", path, headers=admin, json={"hidden": 1})).status_code == 400
        for wrong in ("h_random", "b_000000000000"):
            r = await env.call("POST", f"/admin/bots/{wrong}/hidden", headers=admin, json={"hidden": True})
            assert r.status_code == 404
        for _ in range(2):
            assert (await env.call("POST", path, headers=admin, json={"hidden": True})).json() == {"hidden": True}
        assert set(await board()) == {theirs, "h_random"}
        # no ban: its key works, its games and everyone's ratings stand, and it may still queue
        page = (await env.call("GET", f"/bots/{ours}")).json()
        assert page["standing"] == {**before, "rank": None} and page["rounds"] == 120 and len(page["games"]) == 1
        assert (await env.call("GET", f"/bots/{theirs}")).json()["rounds"] == 120
        assert (await env.call("POST", "/queue", bot="Ours")).status_code == 200
        assert (await env.call("POST", path, headers=admin, json={"hidden": False})).json() == {"hidden": False}
        assert set(await board()) == {ours, theirs, "h_random"}

    run(tmp_path, body)


# ------------------------------------------------------------ replays
class _Worker:
    """House R56's worker with the hand-written bot in its place."""

    def __init__(self, bot: type = SmartBot) -> None:
        self.bot = bot
        self.wanted = False
        self.offered = True
        self.spawns = 1
        self.asked: list[dict] = []
        self.breaks: Any = lambda _view: False

    def offers(self, policy: str) -> bool:
        return self.offered and policy == "r56"

    async def decide(self, policy, kind, view, *, seed):
        assert policy == "r56" and not self.wanted
        ask: dict[str, Any] = {"kind": kind, "view": view}
        self.asked.append(ask)
        if self.breaks(view):
            raise HouseUnavailable("no answer")
        # one seed for every ask, so an answer is a function of its view
        ask["cards"] = decide_on_view(self.bot(), kind, view, seed=0)
        return ask["cards"]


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


def test_a_replay_waits_for_games_and_rooms_and_rests_while_people_play(tmp_path):
    _store, rt, worker, replayer = _played(tmp_path)
    decide = worker.decide

    async def slow(*args, **kw):
        await rt.clock.sleep(2.0)
        return await decide(*args, **kw)

    worker.decide = slow
    people = True
    replayer.occupied = lambda: people

    async def go():
        nonlocal people
        worker.wanted = True
        task = asyncio.ensure_future(replayer.next_game())
        until = rt.clock.now() + 5
        await drive(rt.clock, lambda: rt.clock.now() >= until)
        assert not worker.asked
        worker.wanted, began = False, rt.clock.now()
        await drive(rt.clock, lambda: len(worker.asked) >= 10)
        assert rt.clock.now() - began >= 10 * 2.0 + 9 * 2.0
        people, asked = False, len(worker.asked)
        await drive(rt.clock, lambda: len(worker.asked) > asked)
        asked, began = len(worker.asked), rt.clock.now()
        await drive(rt.clock, lambda: len(worker.asked) >= asked + 10)
        assert rt.clock.now() - began == pytest.approx(10 * 2.0, abs=0.5)
        task.cancel()

    asyncio.run(go())


def test_the_site_tells_the_replays_whether_a_room_is_open(monkeypatch):
    from types import SimpleNamespace

    from shengji.api import server
    ladder = SimpleNamespace(replayer=Replayer(cast("Any", _Runtime()), cast("ModelWorker", _Worker())))

    async def startup():
        return ladder

    monkeypatch.setattr(routes, "startup", startup)
    monkeypatch.setattr(server, "rooms", {})

    async def go():
        async with server._lifespan(server.app):
            assert ladder.replayer.occupied() is False
            cast("Any", server.rooms)["AB12"] = object()
            assert ladder.replayer.occupied() is True
            server.rooms.clear()

    asyncio.run(go())


def test_a_round_that_fails_twice_is_left_and_the_rest_go_on(tmp_path):
    store, rt, worker, replayer = _played(tmp_path)
    game, = store.recent_games()
    worker.breaks = lambda view: view["match"]["round_no"] == 1
    assert [_run(rt, replayer.next_game()) for _ in range(4)] == [False, False, True, False]
    assert sorted(n for _, n in _saved(store)) == [r.round_no for r in store.rounds(game["id"])][1:]
    assert replayer.health()["failed"] == 2


class _Caller(SmartBot):
    """Passes while cards arrive, then shows its first option when its turn comes."""

    def decide_declare(self, rnd, seat, final=False):
        options = rnd.declare_options(seat)
        return options[0] if final and options else None


@pytest.mark.parametrize("bot", [SmartBot, _Caller])
def test_a_replay_asks_and_plays_as_a_live_table_of_the_same_bots(tmp_path, bot):
    live, again = _Worker(bot), _Worker(bot)
    house = {s: ModelBot("r56", cast("ModelWorker", live)) for s in range(4)}
    table, clock = _new(tmp_path, house=house)
    asyncio.run(_play_out(table, clock))
    store, rt = table._rt.store, table._rt
    row, rounds = store.game(table.game_id), store.rounds(table.game_id)
    assert row is not None and rounds
    replayer = Replayer(rt, cast("ModelWorker", again))

    def seen(worker, n):
        return [(a["kind"], a["view"]["you"], a["view"]["phase"], a["view"]["round"], a["cards"])
                for a in worker.asked if a["view"]["match"]["round_no"] == n]

    for r in rounds:
        replay = _run(rt, replayer.play(row, rounds, number=r.round_no))
        assert replay == Replay(r.game_id, r.round_no, r.banker, r.winner_team, r.level_change)
        assert seen(again, r.round_no) == seen(live, r.round_no)


def test_the_first_turn_to_declare_after_the_deal_is_seat_0s():
    """Seats 0 and 3 both hold a call; seat 3 got the last card."""
    from shengji.engine.game import Game
    from shengji.engine.round import Round
    game = Game()
    rnd = game.round = Round("2", None, random.Random(4))
    game.round_no = 1
    worker = _Worker(_Caller)
    replayer = Replayer(cast("Any", _Runtime()), cast("ModelWorker", worker))
    asyncio.run(replayer._declare(replays._Table("replay:t", game), rnd, random.Random(0)))
    rnd.finalize_declare()
    assert rnd.declaration is not None
    assert (rnd.banker, rnd.declaration["cards"]) == (0, ["S2"])


class _Runtime:
    store = None

    class clock:
        now = staticmethod(lambda: 0.0)

        @staticmethod
        async def sleep(_seconds: float) -> None: ...


class _Counting(SmartBot):
    """Its answers turn on how many it has given: a bot with a memory."""
    policy_name = "r56"

    def __init__(self, seed: int) -> None:
        super().__init__()
        self.rng = random.Random(seed)

    def decide_play(self, rnd, seat):
        from shengji.harvest.legal import enumerate_legal
        if self.rng.random() < 0.5:
            return super().decide_play(rnd, seat)
        return list(self.rng.choice(sorted(enumerate_legal(rnd, seat).actions)))


class _Cached(_Worker):
    """Decides through the worker child's own bot cache, with other games'
    seats asking for more bots than it holds in between."""

    def __init__(self, *, pressure: bool = True) -> None:
        super().__init__()
        self.bots = _Bots(lambda _policy, seed: _Counting(seed), {"r56": "r56"})
        self.pressure = pressure

    async def decide(self, policy, kind, view, *, seed):
        self.asked.append({"kind": kind, "view": view, "seed": seed})
        for n in range(20 if self.pressure else 0):
            self.bots.get(f"g_live{n}", 0, "r56", seed=n)
        if self.breaks(view):
            raise HouseUnavailable("no answer")
        _, status, cards = self.bots.answer((0, policy, view["game_id"], view["you"], kind, view, seed))
        assert status == "ok", cards
        return cast("Any", cards)


def test_a_round_replays_the_same_uninterrupted_resumed_or_retried(tmp_path):
    store, rt, *_ = _played(tmp_path)
    game, = store.recent_games()
    row, rounds = store.game(game["id"]), store.rounds(game["id"])
    assert row is not None

    def play(worker: _Cached, numbers) -> list[tuple[Replay, list]]:
        replayer = Replayer(rt, cast("ModelWorker", worker))
        out = []
        for n in numbers:
            worker.asked.clear()
            result = _run(rt, replayer.play(row, rounds, number=n))
            out.append((result, [(a["view"]["you"], a["view"]["round"], a["seed"]) for a in worker.asked]))
        return out

    numbers = [r.round_no for r in rounds][:3]
    straight = play(_Cached(), numbers)
    assert straight == play(_Cached(pressure=False), numbers)
    assert straight == [play(_Cached(), [n])[0] for n in numbers]
    # cut short part way, then retried in the same worker
    worker = _Cached()
    worker.breaks = lambda _view: len(worker.asked) > 30
    with pytest.raises(HouseUnavailable):
        play(worker, numbers[:1])
    worker.breaks = lambda _view: False
    assert play(worker, numbers) == straight
    # and it never held more than one replay's bots
    assert len(worker.bots.replay) == 4 and len(worker.bots.bots) <= 16


def test_a_round_whose_worker_was_replaced_starts_again(tmp_path):
    """A live request loses the child between two of the replay's answers."""
    store, rt, *_ = _played(tmp_path)
    _run(rt, Replayer(rt, cast("ModelWorker", _Cached(pressure=False))).next_game())
    want = _saved(store)
    with closing(sqlite3.connect(store.path)) as conn, conn:
        conn.execute("DELETE FROM ladder_replays")
    worker, calls = _Cached(pressure=False), 0

    def replaced(_view) -> bool:
        nonlocal calls
        calls += 1
        if calls == 31:
            worker.bots, worker.spawns = _Cached().bots, worker.spawns + 1
        return False

    worker.breaks = replaced
    replayer = Replayer(rt, cast("ModelWorker", worker))
    assert _run(rt, replayer.next_game()) is True and _saved(store) == {}
    assert _run(rt, replayer.next_game()) is True
    assert _saved(store) == want and replayer.health() == {"done": len(want), "failed": 0}


def test_shutdown_does_not_wait_for_a_blocked_replay(tmp_path, cheap_env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("OSJ_TEST_HANG", "r56")
    store, _rt, _w, _r = _played(tmp_path)
    monkeypatch.setattr(matchmaker, "ModelWorker", _worker)

    async def go() -> float:
        ladder = await routes.startup(replace(SETTINGS, replays=True), store=store)
        assert ladder is not None and ladder.replayer is not None
        worker = ladder.mm.worker
        await _until(lambda: worker.spawns == 1 and worker.wanted, 20)
        began = time.monotonic()
        await routes.shutdown()
        assert ladder.replayer._task is None and ladder.replayer.health()["failed"] == 0
        assert _saved(store) == {}
        return time.monotonic() - began

    assert asyncio.run(go()) < 10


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
    pool = {b: 1000.0 if b.startswith("h_") and b != "h_r56" else r for b, r in STRENGTHS.items() if b != "h_random"}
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
