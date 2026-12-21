"""House bots Standard and R56 (``ladder.house.ModelBot``) and the child
process they decide in (``ladder.model_worker``).

Witnesses: model house seats play legal moves through full games, built by
the server's own path (the served bot, and Standard over it); a killed
worker leaves its seat autoplayed with no strike and a new worker answers
after the backoff; a worker past its time is killed and its decision
autoplayed; the model-table cap holds; shutdown kills the worker and leaves
the game resumable, with no move autoplayed for it; with the ladder off, or
with only Random seated, no worker spawns; the brake holds a decision while
a human model search runs; registration refuses house names."""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import random
import signal
import stat
import threading
import time
from multiprocessing.process import BaseProcess
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from shengji.api import model_serving
from shengji.ladder import dump, routes
from shengji.ladder.config import MODEL_POLICIES, LadderSettings
from shengji.ladder.house import NAMES, ModelBot, RandomBot, house_bot
from shengji.ladder.matchmaker import Entry, Matchmaker, house_id
from shengji.ladder.model_worker import HouseUnavailable, ModelWorker
from shengji.ladder.store import LadderStore
from shengji.ladder.table import (AUTO_HOUSE, AUTO_NONE, LadderError, HOUSE_FALLBACK, LadderTable, LoopClock, Runtime,
                                  TableConfig, round_seed)
from shengji.ladder.view import LadderSeat
from tests.ladder_house_helpers import BUILDER
from tests.ladder_table_helpers import SECRET, Remote, VirtualClock, inline_db, seeded_policy
from tests.test_relaxed_bots import synthetic_package
from shengji.train import relaxed_play as rp

QUICK = TableConfig(deal_card_s=0.0005, round_pause_s=0.0, start_level="K")
GAME_ID = "g_0011223344556677"


@pytest.fixture(scope="module")
def sf_package(tmp_path_factory: pytest.TempPathFactory) -> tuple[str, str]:
    return synthetic_package(tmp_path_factory.mktemp("sf"))


@pytest.fixture
def cheap_env(sf_package: tuple[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    """The worker's child builds the smart bot as the served one and
    Standard over it from the synthetic package."""
    monkeypatch.setenv("SHENGJI_BOT", "smart")
    monkeypatch.setenv("OSJ_TEST_SF_PACKAGE", sf_package[0])
    monkeypatch.setenv("OSJ_TEST_SF_SHA256", sf_package[1])


def _test_identities() -> dict[str, str]:
    """The cheap bots' names: smart as the served bot, Standard over it with
    the synthetic package (``cheap_env``)."""
    return {"r56": "smart", "standard": f"smart-{rp.casual_suffix(os.environ.get('OSJ_TEST_SF_SHA256', ''))}"}


def _worker(**kw: object) -> ModelWorker:
    return ModelWorker(builder=BUILDER, identities=_test_identities(), **kw)  # type: ignore[arg-type]


def _table(tmp: Path, policies: dict[int, str], worker: ModelWorker, *, secret: bytes = bytes(32),
           config: TableConfig = QUICK) -> LadderTable:
    """A table whose seats are the house ``policies`` by seat, the rest remote."""
    store = LadderStore(tmp / "ladder.db")
    seats = []
    for s in range(4):
        policy = policies.get(s)
        if policy is None:
            store.create_bot(bot_id=f"b_r{s}", name=f"seat{s}", description="", reg_tag=f"{s:016x}",
                             key_hash=f"{s:064x}")
            seats.append(LadderSeat(bot_id=f"b_r{s}", name=f"seat{s}", house=False))
        else:
            store.ensure_house_bot(bot_id=house_id(policy), name=NAMES[policy], policy=policy)
            seats.append(LadderSeat(bot_id=house_id(policy), name=NAMES[policy], house=True))
    row = store.create_game(game_id=GAME_ID, seed_secret=secret, config=config.__dict__,
                            seats=[s.bot_id for s in seats], engine_digest="test")
    house = {s: house_bot(p, worker) for s, p in policies.items()}
    return LadderTable(row, seats, house=house, runtime=Runtime(store, LoopClock(), inline_db))


async def _until(done: Callable[[], bool], timeout: float) -> None:
    end = time.monotonic() + timeout
    while not done():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        await asyncio.sleep(0.01)


async def _run(table: LadderTable, done: Callable[[], bool] | None = None, timeout: float = 240.0) -> None:
    """Play ``table`` with a remote driver until it ends (or ``done``)."""
    remote = Remote(table)
    driver = asyncio.ensure_future(remote.run())
    task = table.start()
    try:
        await _until(lambda: task.done() or (done is not None and done()), timeout)
        if task.done():
            task.result()
    finally:
        if not task.done():
            await table.stop()
        driver.cancel()
        await asyncio.gather(driver, return_exceptions=True)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # a killed child not yet reaped is a zombie: gone for every purpose here
    try:
        waited, _ = os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:
        return False
    return waited == 0


# ------------------------------------------------------------ full games
@pytest.mark.parametrize("seed", [0, 1])
def test_model_house_seats_play_legal_moves_through_full_games(tmp_path, cheap_env, seed):
    worker = _worker()
    table = _table(tmp_path, {0: "r56", 2: "standard", 3: "random"}, worker, secret=bytes([seed]) * 32)

    async def main() -> None:
        try:
            await _run(table)
        finally:
            await worker.close()

    asyncio.run(main())
    store = table._rt.store
    game = store.game(table.game_id)
    assert game is not None and game.status == "finished" and table.game.game_over
    log = store.actions(table.game_id)
    # every model seat's decision was the worker's own, accepted as legal
    model = [r for r in log if r.seat in (0, 2)]
    assert {r.kind for r in model} >= {"play", "pass"}
    assert model and all(r.auto == AUTO_NONE for r in model)
    assert [r.round_no for r in store.rounds(table.game_id)] == list(range(1, table.game.round_no + 1))
    assert not store.strikes(table.game_id)
    assert (worker.spawns, worker.failures) == (1, 0)


def test_the_model_bots_are_the_ones_a_room_builds(cheap_env, sf_package, monkeypatch):
    from shengji.api import server
    from tests.ladder_house_helpers import build
    monkeypatch.setattr(server, "RELAXED_SF_PACKAGE", server.RELAXED_SF_PACKAGE)
    monkeypatch.setattr(server, "RELAXED_SF_SHA256", server.RELAXED_SF_SHA256)
    r56, standard = build("r56", 5), build("standard", 5)
    served = server.make_bot("smart", seed=5)
    assert type(r56) is type(served) and r56.policy_name == "smart"
    relaxed = server.make_relaxed_bot(served, 5)
    assert relaxed is not served and type(standard) is type(relaxed)
    assert standard.policy_name == relaxed.policy_name


def test_a_missing_standard_package_never_plays_the_served_bot_as_standard(monkeypatch, tmp_path):
    from shengji.api import server
    from shengji.ladder.model_worker import build_house_bot
    monkeypatch.setenv("SHENGJI_BOT", "smart")
    monkeypatch.setattr(server, "RELAXED_SF_PACKAGE", str(tmp_path / "absent.npz"))
    with pytest.raises(RuntimeError, match="Standard package"):
        build_house_bot("standard", 1)


# ------------------------------------------------------------ failures
def test_a_killed_worker_autoplays_the_seat_without_a_strike_and_restarts(tmp_path, cheap_env):
    worker = _worker(backoff_s=0.3)
    table = _table(tmp_path, {0: "r56", 1: "r56", 2: "standard"}, worker, config=replace(QUICK, start_level="2"))
    store = table._rt.store
    killed: list[int] = []

    def answered(after: int = 0) -> int:
        return sum(1 for r in store.actions(table.game_id)[after:] if r.seat in (0, 1, 2) and r.auto == AUTO_NONE)

    async def main() -> None:
        remote = Remote(table)
        driver = asyncio.ensure_future(remote.run())
        task = table.start()
        try:
            await _until(lambda: answered() >= 20, 60)
            pid = worker.pid
            assert pid is not None
            killed.append(pid)
            os.kill(pid, signal.SIGKILL)
            await _until(lambda: any(r.auto == AUTO_HOUSE for r in store.actions(table.game_id)), 30)
            mark = len(store.actions(table.game_id))
            await _until(lambda: worker.spawns == 2 and answered(mark) >= 5, 60)
            assert not task.done()
        finally:
            await table.stop()
            await worker.close()
            driver.cancel()
            await asyncio.gather(driver, return_exceptions=True)

    asyncio.run(main())
    log = store.actions(table.game_id)
    autoplayed = [r for r in log if r.auto == AUTO_HOUSE]
    assert autoplayed and all(r.seat in (0, 1, 2) for r in autoplayed)
    assert not store.strikes(table.game_id)
    assert worker.failures >= 1 and not _alive(killed[0])
    assert table.status == "paused" and store.game(table.game_id).status == "active"


def test_a_worker_past_its_time_is_killed_and_the_decision_fails(cheap_env, monkeypatch, tmp_path):
    loop_thread = threading.get_ident()
    joins: list[int] = []
    original_join = BaseProcess.join

    def record_join(proc: BaseProcess, timeout: float | None = None) -> None:
        joins.append(threading.get_ident())
        original_join(proc, timeout)

    monkeypatch.setattr(BaseProcess, "join", record_join)
    monkeypatch.setenv("OSJ_TEST_HANG", "r56")
    worker = _worker(timeout_s=1.0, backoff_s=30.0)
    table = _table(tmp_path, {0: "r56"}, worker)

    async def main() -> None:
        table.game.rng.seed(1)
        table.game.start_round()
        while table.game.round is not None and table.game.round.phase == "deal":
            table.game.round.deal_next()
        view = table.view(0)
        started = time.monotonic()
        with pytest.raises(HouseUnavailable):
            await ModelBot("r56", worker).play(view, random.Random(0))
        assert time.monotonic() - started < 10
        pid = worker.pid
        assert pid is None and worker.failures == 1
        assert len(joins) == 1 and loop_thread not in joins
        # inside the backoff a decision fails at once, with no new child
        with pytest.raises(HouseUnavailable, match="restarting"):
            await worker.decide("r56", "play", view, seed=1)
        assert worker.spawns == 1
        await worker.close()

    asyncio.run(main())


# ------------------------------------------------------------ the cap
def _mm(tmp: Path, *, house: tuple[str, ...], max_model_tables: int, seed: int = 0) -> Matchmaker:
    s = LadderSettings(enabled=True, max_tables=6, max_model_tables=max_model_tables, house=house)
    mm = Matchmaker(s, Runtime(LadderStore(tmp / "ladder.db"), LoopClock(), inline_db), engine="test",
                    now=lambda: 1000.0, rng=random.Random(seed))
    mm.worker = _worker()
    return mm


@pytest.mark.parametrize(("cap", "seed"), [(1, 0), (1, 1), (2, 2), (0, 3)])
def test_no_more_tables_than_the_cap_hold_a_model_seat(tmp_path, cheap_env, cap, seed):
    mm = _mm(tmp_path, house=("standard", "r56"), max_model_tables=cap, seed=seed)
    # six bots of one network: each opens its own table
    for n in range(6):
        mm.queue[f"b_{n}"] = Entry(f"b_{n}", f"b_{n}", seen=1000.0, reg_tag="one-network")
    plans = mm.plan()
    model = [p for p in plans if any(policy in MODEL_POLICIES for _, policy in p.house)]
    assert len(plans) == 6 and len(model) == cap
    assert all(policy == "random" for p in plans if p not in model for _, policy in p.house)
    assert mm.worker.pid is None


def test_a_running_model_table_takes_the_only_model_slot(tmp_path, cheap_env):
    mm = _mm(tmp_path, house=("r56",), max_model_tables=1)
    running = _table(tmp_path, {1: "r56", 2: "random", 3: "random"}, mm.worker)
    mm.tables[running.game_id] = running
    try:
        mm.queue["b_x"] = Entry("b_x", "b_x", seen=1000.0, reg_tag="x")
        (plan,) = mm.plan()
        assert {policy for _, policy in plan.house} == {"random"}
    finally:
        mm.tables.clear()


# ------------------------------------------------------------ lifecycle
def test_shutdown_kills_the_worker_and_leaves_the_game_resumable(tmp_path, cheap_env, monkeypatch):
    monkeypatch.setenv("OSJ_TEST_SLOW_S", "0.3")
    mm = _mm(tmp_path, house=("r56",), max_model_tables=1)
    table = _table(tmp_path, {0: "r56", 1: "r56", 3: "r56"}, mm.worker, config=replace(QUICK, start_level="2"))
    store = table._rt.store

    async def main() -> None:
        remote = Remote(table)
        driver = asyncio.ensure_future(remote.run())
        mm._launch(table)
        try:
            # stop while a model play is in flight in the worker
            await _until(lambda: table.game.round is not None and table.game.round.phase == "play"
                         and table._rnd.turn in (0, 1, 3) and mm.worker._lock.locked(), 60)
            await asyncio.sleep(0.1)
            pid = mm.worker.pid
            assert pid is not None
            await mm.stop()
            assert not _alive(pid) and mm.worker.pid is None and mm.worker.closed
        finally:
            driver.cancel()
            await asyncio.gather(driver, return_exceptions=True)

    asyncio.run(main())
    assert table.status == "paused" and store.game(table.game_id).status == "active"
    assert not any(r.auto == AUTO_HOUSE for r in store.actions(table.game_id))
    # the next process resumes it from its log
    resumed = LadderTable.resume(Runtime(store, LoopClock(), inline_db), table.game_id,
                                 lambda policy: RandomBot())
    assert resumed.replaying


def test_with_the_ladder_off_or_only_random_seated_no_worker_spawns(tmp_path, monkeypatch):
    spawned: list[object] = []

    def spawn(self: ModelWorker) -> None:
        spawned.append(self)
    monkeypatch.setattr(ModelWorker, "_spawn", spawn)
    built: list[object] = []
    real_init = ModelWorker.__init__

    def counting(self: ModelWorker, **kw: object) -> None:
        built.append(self)
        real_init(self, **kw)  # type: ignore[arg-type]
    monkeypatch.setattr(ModelWorker, "__init__", counting)

    async def main() -> None:
        assert await routes.startup(LadderSettings(enabled=False)) is None
        assert routes.health() == {"enabled": False}
        await routes.shutdown()

    asyncio.run(main())
    assert not built and not spawned

    worker = _worker()
    table = _table(tmp_path, {0: "random", 1: "random", 2: "random"}, worker)
    asyncio.run(_run(table))
    assert table.status == "finished" and not spawned and worker.pid is None


# ------------------------------------------------------------ the brake
def test_the_brake_holds_a_decision_while_a_human_model_search_runs(tmp_path, cheap_env):
    worker = _worker()
    table = _table(tmp_path, {0: "r56"}, worker)

    async def main() -> None:
        release = asyncio.Event()
        human = asyncio.ensure_future(model_serving.run_model_search(release.wait, lambda *a, **k: None))
        await asyncio.sleep(0.05)
        assert model_serving.search_busy()
        table.game.rng.seed(1)
        table.game.start_round()
        while table.game.round is not None and table.game.round.phase == "deal":
            table.game.round.deal_next()
        decision = asyncio.ensure_future(worker.decide("r56", "declare", table.view(0), seed=3))
        await asyncio.sleep(0.5)
        assert not decision.done() and worker.pid is None
        release.set()
        await human
        assert not model_serving.search_busy()
        await asyncio.wait_for(decision, 60)
        assert worker.pid is not None
        await worker.close()

    asyncio.run(main())


def test_shutdown_during_the_search_brake_releases_the_idle_worker(tmp_path, cheap_env, monkeypatch):
    worker = _worker()
    table = _table(tmp_path, {0: "r56"}, worker)

    async def main() -> None:
        table.game.start_round()
        view = table.view(0)
        await worker.decide("r56", "declare", view, seed=3)
        pid = worker.pid
        assert pid is not None
        waiting = asyncio.Event()

        def busy() -> bool:
            waiting.set()
            return True

        monkeypatch.setattr(model_serving, "search_busy", busy)
        pending = asyncio.create_task(worker.decide("r56", "declare", view, seed=4))
        await waiting.wait()
        await worker.close()
        with pytest.raises(HouseUnavailable, match="closed"):
            await pending
        assert worker.pid is None and not _alive(pid)
        assert worker.failures == 0 and worker.spawns == 1

    asyncio.run(main())


def test_registration_refuses_house_names():
    from shengji.ladder.routes import ApiError, _name
    for name in ("House R56", "house standard", "Housebot", "random", "Heuristic", "House Heuristic"):
        with pytest.raises(ApiError):
            _name({"name": name})
    assert _name({"name": "My Bot"}) == "My Bot"


# ------------------------------------------------------------ identity
def test_the_reference_identities_are_the_served_release_and_its_standard_level():
    import json
    from shengji.api import server
    from shengji.ladder.config import IDENTITIES, R56_BOT, STANDARD_SUFFIX
    # release 57: release 56's replayed decisions (observed parity) under the name without the unconsulted packages
    manifest = json.loads((Path(__file__).resolve().parents[1] / "releases" / "r57.json").read_text())
    assert R56_BOT == manifest["bot_name"] == manifest["env"]["SHENGJI_BOT"]
    assert STANDARD_SUFFIX == server.RELAXED_BOT == rp.casual_suffix(server.RELAXED_SF_SHA256)
    assert {"r56": R56_BOT, "standard": f"{R56_BOT}-{STANDARD_SUFFIX}"} == IDENTITIES


def test_a_served_bot_that_is_not_the_reference_is_never_offered_or_played(tmp_path, cheap_env):
    # the server builds smart, not release 56: no model seat is offered
    mm = _mm(tmp_path, house=("standard", "r56"), max_model_tables=6)
    mm.worker = ModelWorker(builder=BUILDER)
    assert not mm.worker.offers("r56") and not mm.worker.offers("standard")
    mm.queue["b_x"] = Entry("b_x", "b_x", seen=1000.0, reg_tag="x")
    (plan,) = mm.plan()
    assert {policy for _, policy in plan.house} == {"random"}

    # a child that builds a bot under another name is refused for good
    worker = ModelWorker(builder=BUILDER, identities={**_test_identities(), "r56": "pv-search-elsewhere"})
    table = _table(tmp_path / "t", {0: "r56"}, worker)

    async def main() -> None:
        table.game.rng.seed(1)
        table.game.start_round()
        while table.game.round is not None and table.game.round.phase == "deal":
            table.game.round.deal_next()
        # a resumed game reaches the child whatever is offered
        with pytest.raises(HouseUnavailable, match="reference"):
            await worker.decide("r56", "declare", table.view(0), seed=1)
        assert worker.refused == {"r56"} and not worker.offers("r56")
        await worker.close()

    asyncio.run(main())


# ------------------------------------------------------------ the brake, two permits
def test_search_busy_counts_a_running_search_with_a_spare_permit(monkeypatch):
    monkeypatch.setattr(model_serving, "_CONCURRENCY", 2)

    async def main() -> None:
        release, running = asyncio.Event(), asyncio.Event()

        async def search() -> None:
            running.set()
            await release.wait()
        assert not model_serving.search_busy()
        human = asyncio.ensure_future(model_serving.run_model_search(search, lambda *a, **k: None))
        await running.wait()
        assert not model_serving._semaphore().locked()  # a permit is spare
        assert model_serving.search_busy()
        release.set()
        await human
        assert not model_serving.search_busy()

    asyncio.run(main())


# ------------------------------------------------------------ fallbacks are durable and unrated
class _Flaky(RandomBot):
    """A house bot that cannot answer any mid-deal declaration it is asked
    for, nor every fifth play."""

    async def declare(self, view, rng):
        raise HouseUnavailable("down")

    async def play(self, view, rng):
        if view["rev"] % 5 == 0:
            raise HouseUnavailable("down")
        return await super().play(view, rng)


def test_logged_fallbacks_and_failed_mid_deal_declarations_survive_a_restart_and_unrate_the_game(tmp_path):
    from tests.ladder_table_helpers import _new, _play_out, _resume
    table, clock = _new(tmp_path, remote=(1,), house={0: _Flaky(), 2: RandomBot(), 3: _Flaky()},
                        config=TableConfig(start_level="K"))
    store = table._rt.store

    def marks() -> list:
        return [r for r in store.actions(table.game_id) if r.auto == AUTO_HOUSE]

    async def first() -> None:
        await _play_out(table, clock, until=lambda: any(r.kind == HOUSE_FALLBACK for r in marks())
                        and any(r.kind == "play" for r in marks()))

    asyncio.run(first())
    logged = marks()
    deal = [r for r in logged if r.kind == HOUSE_FALLBACK]
    assert deal and all(r.seat in (0, 3) and not r.cards for r in deal)
    assert table.house_fallbacks == len(logged) and table.status == "paused"

    resumed, clock2 = _resume(table)

    async def second() -> None:
        await _play_out(resumed, clock2)

    asyncio.run(second())
    game = store.game(table.game_id)
    assert game is not None and game.status == "finished"
    # the replay counted every logged fallback before going on
    assert resumed.house_fallbacks >= len(logged)
    assert game.rated is False and game.result["house_fallbacks"] == resumed.house_fallbacks
    assert not store.strikes(table.game_id)


class _Unrebuildable(RandomBot):
    """A house bot whose worker cannot rebuild a round from two plays'
    views, and is down for a third."""

    def __init__(self) -> None:
        self.misses = 0

    async def play(self, view, rng):
        if self.misses < 3 and view["round"]["tricks"]:
            self.misses += 1
            raise HouseUnavailable("x", error="Unreconstructable" if self.misses < 3 else None)
        return await super().play(view, rng)


def test_a_view_the_worker_could_not_rebuild_is_dumped_with_the_true_round(tmp_path, monkeypatch):
    from tests.ladder_table_helpers import _new, _play_out
    folder = tmp_path / "dumps"
    monkeypatch.setenv(dump.DUMP_DIR_ENV, str(folder))
    monkeypatch.setattr(dump, "MAX_DUMPS", 1)
    bot = _Unrebuildable()
    table, clock = _new(tmp_path, remote=(1,), house={0: RandomBot(), 2: RandomBot(), 3: bot},
                        config=TableConfig(start_level="K"))
    asyncio.run(_play_out(table, clock, until=lambda: bot.misses >= 3))
    # two misses were Unreconstructable, the bound kept one; the down worker wrote none
    files = list(folder.glob(f"{dump.PREFIX}*.json"))
    assert len(files) == 1 and table.house_fallbacks == 3
    record = json.loads(files[0].read_text())
    view, truth = record["view"], record["truth"]
    assert record["game_id"] == table.game_id and record["seat"] == view["you"] == 3
    assert int(record["round_seed"]) == round_seed(SECRET, table.game_id, record["round_no"])
    assert {s["name"] for s in view["seats"]} == {f"seat{s}" for s in range(4)}
    assert not {"b_r1", "h_random"} & {s["bot_id"] for s in view["seats"]}
    assert sorted(truth["hands"][3]) == sorted(view["round"]["hand"])
    assert [len(h) for h in truth["hands"]] == view["round"]["hand_counts"]


def test_a_view_the_worker_cannot_rebuild_is_dumped_readable_only_by_the_server(tmp_path, cheap_env, monkeypatch):
    """The real worker path under a permissive umask: the child raises
    ``Unreconstructable``, the table autoplays (a fallback that unrates the
    game) and dumps the view into a 0700 directory as a 0600 file."""
    monkeypatch.setenv("OSJ_TEST_UNREBUILDABLE", "r56")
    folder = tmp_path / "dumps"
    monkeypatch.setenv(dump.DUMP_DIR_ENV, str(folder))
    worker = _worker()
    table = _table(tmp_path, {3: "r56"}, worker)

    async def main() -> None:
        try:
            await _run(table, done=lambda: table.house_fallbacks >= 2, timeout=120)
        finally:
            await worker.close()

    old = os.umask(0o022)
    try:
        asyncio.run(main())
    finally:
        os.umask(old)
    files = sorted(folder.iterdir())
    assert files and all(f.suffix == ".json" for f in files)
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert all(stat.S_IMODE(f.stat().st_mode) == 0o600 for f in files)
    record = json.loads(files[0].read_text())
    assert record["seat"] == 3 and len(record["truth"]["hands"]) == 4
    fallbacks = [r for r in table._rt.store.actions(table.game_id) if r.auto == AUTO_HOUSE]
    assert fallbacks and all(r.seat == 3 for r in fallbacks) and worker.unavailable >= 2


def test_no_dump_is_written_without_the_directory(tmp_path, monkeypatch):
    from tests.ladder_table_helpers import _new
    monkeypatch.delenv(dump.DUMP_DIR_ENV, raising=False)
    table, _ = _new(tmp_path)
    rnd = table.game.start_round()
    assert dump.dump_unreconstructable(table.view(0), rnd, round_no=1, round_seed=0) is None
    assert dump.dump_unreconstructable(table.view(0), rnd, round_no=1, round_seed=0,
                                       env={dump.DUMP_DIR_ENV: str(tmp_path / "d")}) is not None


def test_a_game_with_no_fallback_stays_rated(tmp_path):
    from tests.ladder_table_helpers import _new, _play_out
    table, clock = _new(tmp_path, remote=(1,), config=TableConfig(start_level="K"))
    asyncio.run(_play_out(table, clock))
    game = table._rt.store.game(table.game_id)
    assert game is not None and game.rated is True and game.result["house_fallbacks"] == 0


class _Absent(RandomBot):
    """A house bot that answers every play with a card it does not hold."""

    async def play(self, view, rng):
        hand = set(view["round"]["hand"])
        return [next(c for c in ("BJ", "LJ", "SA", "HA") if c not in hand)]


class _OffMenu(RandomBot):
    """A house bot whose every mid-deal declaration is one it was not
    offered."""

    async def declare(self, view, rng):
        return None if view["round"]["deal"]["final"] else ["SA", "SA", "SA"]


class _Slowpoke(RandomBot):
    """A house bot that answers mid-deal with the weakest declaration it was
    offered; while it thinks, the remote seat 1 declares the strongest one
    it holds, if any, so the offered answer can be overtaken."""

    def __init__(self) -> None:
        self.table: LadderTable | None = None

    async def declare(self, view, rng):
        if view["round"]["deal"]["final"] or not view["decision"]["options"]:
            return None
        table = self.table
        assert table is not None
        other = table.view(1)
        if other["decision"] is not None and other["decision"]["options"]:
            with contextlib.suppress(LadderError):
                await table.submit(1, other["rev"], {"type": "declare", "cards": other["decision"]["options"][-1]})
        return view["decision"]["options"][0]


def _declares_only_when_asked(seat, view):
    """Seat 1 declares mid-deal only through ``_Slowpoke``."""
    if view["decision"]["type"] == "declare" and not view["round"]["deal"]["final"]:
        return None
    return seeded_policy(seat, view)


def test_a_refused_house_answer_is_a_fallback_through_replay_and_unrates_the_game(tmp_path):
    from tests.ladder_table_helpers import _new, _play_out, _resume
    table, clock = _new(tmp_path, remote=(1,), house={0: _Absent(), 2: RandomBot(), 3: RandomBot()},
                        config=TableConfig(start_level="K"))
    store = table._rt.store
    asyncio.run(_play_out(table, clock, until=lambda: table.house_fallbacks >= 5))
    substituted = [r for r in store.actions(table.game_id) if r.seat == 0 and r.auto != AUTO_NONE]
    assert len(substituted) == table.house_fallbacks >= 5 and {r.auto for r in substituted} == {AUTO_HOUSE}

    resumed, clock2 = _resume(table)
    asyncio.run(_play_out(resumed, clock2))
    game = store.game(table.game_id)
    assert game is not None and game.status == "finished" and game.rated is False
    every = [r for r in store.actions(table.game_id) if r.seat == 0 and r.auto != AUTO_NONE]
    assert resumed.house_fallbacks == len(every) == game.result["house_fallbacks"]
    # replaying the whole log again counts the same substitutions and writes
    # the same result: a differing rating would raise ``RecordConflict``
    clock3 = VirtualClock()
    again = LadderTable(game, resumed.seats, house={0: _Absent(), 2: RandomBot(), 3: RandomBot()},
                        runtime=Runtime(store, clock3, inline_db), replay=store.actions(table.game_id))
    asyncio.run(_play_out(again, clock3))
    assert again.house_fallbacks == resumed.house_fallbacks and store.game(table.game_id).rated is False


def test_an_off_menu_mid_deal_declaration_is_a_fallback_through_replay_and_unrates_the_game(tmp_path):
    from tests.ladder_table_helpers import _new, _play_out, _resume
    table, clock = _new(tmp_path, remote=(1,), house={0: _OffMenu(), 2: RandomBot(), 3: _OffMenu()},
                        config=TableConfig(start_level="K"))
    store = table._rt.store
    asyncio.run(_play_out(table, clock, until=lambda: table.house_fallbacks >= 3))
    marks = [r for r in store.actions(table.game_id) if r.kind == HOUSE_FALLBACK]
    assert len(marks) == table.house_fallbacks >= 3 and {r.seat for r in marks} <= {0, 3}
    resumed, clock2 = _resume(table)
    asyncio.run(_play_out(resumed, clock2))
    game = store.game(table.game_id)
    assert game is not None and game.status == "finished" and game.rated is False
    assert resumed.house_fallbacks == len([r for r in store.actions(table.game_id) if r.kind == HOUSE_FALLBACK])
    assert game.result["house_fallbacks"] == resumed.house_fallbacks and resumed.declare_races == 0


@pytest.mark.parametrize("seed", [0, 2, 3])
def test_an_offered_declaration_overtaken_while_the_bot_thinks_is_a_race_and_the_game_stays_rated(tmp_path, seed):
    from tests.ladder_table_helpers import _new, _play_out
    bots = {0: _Slowpoke(), 2: _Slowpoke(), 3: _Slowpoke()}
    table, clock = _new(tmp_path, remote=(1,), house=bots, config=TableConfig(start_level="K"),
                        secret=seed.to_bytes(2, "big") * 16)
    for bot in bots.values():
        bot.table = table
    asyncio.run(_play_out(table, clock, _declares_only_when_asked))
    game = table._rt.store.game(table.game_id)
    assert table.declare_races >= 1, "no race happened"
    assert game is not None and game.status == "finished" and game.rated is True and table.house_fallbacks == 0
    assert not [r for r in table._rt.store.actions(table.game_id) if r.kind == HOUSE_FALLBACK]


def test_the_fallback_count_in_health_never_falls(tmp_path):
    from types import SimpleNamespace

    from shengji.ladder.matchmaker import RECENT_TABLES
    mm = _mm(tmp_path, house=("random",), max_model_tables=1)
    seen = []
    for n in range(RECENT_TABLES + 5):
        t = SimpleNamespace(game_id=f"g_{n}", house_fallbacks=1 if n == 0 else 0, seats=(), status="finished")
        mm.tables[t.game_id] = t  # type: ignore[assignment]
        seen.append(mm.health()["house_fallbacks"])
        mm._ended(t)  # type: ignore[arg-type]
        seen.append(mm.health()["house_fallbacks"])
    assert seen == [1] * len(seen)



def test_a_view_that_misses_on_one_seed_is_rebuilt_from_the_next(monkeypatch):
    from shengji.ladder import model_worker
    from shengji.ladder.view import Unreconstructable
    tried: list[float] = []

    def flaky(view, rng):
        tried.append(rng.random())
        if len(tried) < 3:
            raise Unreconstructable("no world")
        return "round"
    monkeypatch.setattr(model_worker, "view_to_round", flaky)
    assert model_worker.rebuild({}, 7) == "round" and len(tried) == 3
    # each try draws from its own seed
    assert len(set(tried)) == 3

    def never(view, rng):
        raise Unreconstructable("never")
    monkeypatch.setattr(model_worker, "view_to_round", never)
    with pytest.raises(Unreconstructable):
        model_worker.rebuild({}, 7)


# ------------------------------------------------------------ the heuristic
@pytest.mark.parametrize("seed", [0, 1])
def test_heuristic_house_seats_play_legal_moves_through_full_games_without_the_worker(tmp_path, seed):
    worker = _worker()
    table = _table(tmp_path, {0: "heuristic", 2: "heuristic", 3: "random"}, worker, secret=bytes([seed]) * 32)
    asyncio.run(_run(table))
    store = table._rt.store
    game = store.game(table.game_id)
    assert game is not None and game.status == "finished" and table.game.game_over
    assert game.rated is True and table.house_fallbacks == 0
    rows = [r for r in store.actions(table.game_id) if r.seat in (0, 2)]
    assert {r.kind for r in rows} >= {"play", "pass"}
    assert rows and all(r.auto == AUTO_NONE for r in rows)
    assert not store.strikes(table.game_id)
    assert worker.pid is None and worker.spawns == 0


def test_the_heuristic_decides_on_the_seat_view_alone(tmp_path, monkeypatch):
    """Every view the heuristic gets holds only cards its seat may know, and
    the round it decides on keeps the seat's own hand while every other
    hand is redealt: the true hands never reach it."""
    from shengji.ladder import house, model_worker
    from tests.test_ladder_view import _codes_in, _visible
    worker = _worker()
    table = _table(tmp_path, {0: "heuristic", 1: "heuristic", 2: "heuristic"}, worker)
    seen: list[tuple[int, list[str], bool]] = []
    real_rebuild = model_worker.rebuild

    def spy(bot, kind, view, *, seed):
        seat = int(view["you"])
        leaked = set(_codes_in(view)) - _visible(table.game, seat)
        assert not leaked, (seat, sorted(leaked))
        truth = [sorted(h) for h in table.game.round.hands]
        rnd = real_rebuild(view, seed)
        assert sorted(rnd.hands[seat]) == truth[seat]
        seen.append((seat, sorted(view["round"]["hand"]),
                     any(sorted(rnd.hands[s]) != truth[s] for s in range(4) if s != seat)))
        return model_worker.decide_on_view(bot, kind, view, seed=seed)

    monkeypatch.setattr(house, "decide_on_view", spy)
    asyncio.run(_run(table))
    assert table.status == "finished" and table.house_fallbacks == 0
    assert {s for s, _, _ in seen} == {0, 1, 2}
    assert sum(redealt for _, _, redealt in seen) > len(seen) // 2


def test_the_heuristic_answer_is_a_function_of_the_view_and_the_table_generator(tmp_path):
    from shengji.ladder.house import HeuristicHouseBot
    views: list[dict[str, object]] = []

    class Recording(HeuristicHouseBot):
        async def play(self, view, rng):
            views.append(json.loads(json.dumps(view)))
            return await super().play(view, rng)

    table = _table(tmp_path, {0: "heuristic"}, _worker())
    table._house[0] = Recording()

    async def main() -> None:
        await _run(table, done=lambda: len(views) >= 6)
        bot = HeuristicHouseBot()
        for view in views:
            legal = [sorted(cards) for cards in view["decision"]["legal"]["actions"]]
            for k in range(3):
                answer = await bot.play(view, random.Random(k))
                assert answer == await HeuristicHouseBot().play(view, random.Random(k))
                assert sorted(answer) in legal or not view["decision"]["legal"]["complete"]

    asyncio.run(main())
    assert len(views) >= 6


def test_a_stop_while_the_heuristic_thinks_commits_nothing(tmp_path, monkeypatch):
    from shengji.ai.smart import SmartBot
    thinking, release = threading.Event(), threading.Event()
    real = SmartBot.decide_bury

    def slow(self, rnd, seat):
        thinking.set()
        release.wait(30)
        return real(self, rnd, seat)

    monkeypatch.setattr(SmartBot, "decide_bury", slow)
    worker = _worker()
    table = _table(tmp_path, dict.fromkeys(range(4), "heuristic"), worker)

    async def main() -> None:
        table.start()
        await _until(thinking.is_set, 120)
        store = table._rt.store
        before, rev = store.actions(table.game_id), table.rev
        await table.stop()
        release.set()
        await asyncio.sleep(0.2)
        assert store.actions(table.game_id) == before and table.rev == rev
        assert table.game.round is not None and table.game.round.phase == "bury"

    asyncio.run(main())


def test_the_heuristic_is_no_model_seat_and_fills_tables_past_the_model_cap(tmp_path, cheap_env):
    from shengji.ladder.house import HeuristicHouseBot
    assert "heuristic" not in MODEL_POLICIES and isinstance(house_bot("heuristic"), HeuristicHouseBot)
    mm = _mm(tmp_path, house=("heuristic", "r56"), max_model_tables=1)
    assert mm.seated_policies() == ["heuristic", "r56", "random"]
    for n in range(6):
        mm.queue[f"b_{n}"] = Entry(f"b_{n}", f"b_{n}", seen=1000.0, reg_tag="one-network")
    plans = mm.plan()
    model = [p for p in plans if any(policy in MODEL_POLICIES for _, policy in p.house)]
    assert len(plans) == 6 and len(model) <= 1
    assert all(policy == "heuristic" for p in plans if p not in model for _, policy in p.house)
    assert mm.worker.pid is None
