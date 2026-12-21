"""House bot Heuristic (``ladder.house.HeuristicHouseBot``): ``SmartBot``
deciding on a round rebuilt from the seat view, in a thread of the server.

Witnesses: heuristic seats finish full games with every move their own and
the worker never spawned; every view it gets holds only cards its seat may
know and the round it decides on redeals the other hands; its answer is a
function of the view and the table's generator; a stop while it thinks
commits nothing; it is no model seat and fills tables past the model cap."""
from __future__ import annotations

import asyncio
import json
import random
import threading

import pytest

from shengji.ladder.config import MODEL_POLICIES
from shengji.ladder.house import house_bot
from shengji.ladder.matchmaker import Entry
from shengji.ladder.table import AUTO_NONE
from tests.test_ladder_house import _mm, _run, _table, _until, _worker, cheap_env, sf_package

__all__ = ["cheap_env", "sf_package"]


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
