"""The ladder's team Bradley-Terry ratings (``shengji.ladder.ratings``):
recovery of a synthetic league, pinned anchors, the provisional rule, which
games count, determinism, the empty store, the periodic refit and the
public leaderboard."""
from __future__ import annotations

import asyncio
import math
import random
import sqlite3
from contextlib import closing
from dataclasses import replace

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from shengji.ladder import TABLES, matchmaker, ratings, routes
from shengji.ladder.house import NAMES
from shengji.ladder.store import ActionRow, LadderStore, RoundRow, StrikeRow
from tests.ladder_routes_helpers import ADMIN, Env, answer_until
from tests.ladder_table_helpers import _new, _play_out, seeded_policy, settle
from tests.test_ladder_matchmaker import _fail
from tests.test_ladder_routes import run

# true strengths; the two anchors sit at their pins
TRUE = {"h_random": 600.0, "b_low": 760.0, "b_mid": 900.0, "h_standard": 1000.0, "h_r56": 1059.0,
        "b_good": 1180.0, "b_top": 1320.0}
TRUE_BANKER = (80.0, 40.0)


@pytest.fixture(autouse=True)
def _no_ladder_left():
    yield
    assert routes.LADDER is None and not TABLES


def _round(game_id: str, round_no: int, seats: list[str], rng: random.Random) -> RoundRow:
    """A round drawn from the model with binary outcomes (three levels, so
    the winner scores 1 and the loser 0)."""
    banker = rng.randrange(4)
    declared = rng.random() < 0.5
    team = banker % 2
    gap = sum((0.5 if s % 2 == team else -0.5) * TRUE[b] for s, b in enumerate(seats))
    gap += TRUE_BANKER[0 if declared else 1]
    won = rng.random() < 1.0 / (1.0 + 10.0 ** (-gap / 400.0))
    return RoundRow(game_id=game_id, round_no=round_no, banker=banker, banker_declared=declared, trump="S",
                    attacker_points=40, kitty_points=0, winner_team=team if won else 1 - team, level_change=3)


def _add_game(store: LadderStore, game_id: str, seats: list[str], rounds: list[RoundRow], *,
              status: str = "finished", rated: bool = True) -> None:
    store.create_game(game_id=game_id, seed_secret=b"s" * 32, config={}, seats=seats, engine_digest="e")
    with closing(sqlite3.connect(store.path)) as conn, conn:
        conn.executemany("INSERT INTO ladder_rounds VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         [(r.game_id, r.round_no, r.banker, int(r.banker_declared), r.trump, r.attacker_points,
                           r.kitty_points, r.winner_team, r.level_change) for r in rounds])
    if status != "active":
        store.finish_game(game_id, status=status, result={"winner_team": 0}, rated=rated)


def _league(store: LadderStore, *, games: int = 150, per_game: int = 20, seed: int = 7,
            order: list[int] | None = None) -> None:
    rng = random.Random(seed)
    made = []
    for g in range(games):
        seats = rng.sample(sorted(TRUE), 4)
        game_id = f"g_{g:04d}"
        made.append((game_id, seats, [_round(game_id, n + 1, seats, rng) for n in range(per_game)]))
    for g in order if order is not None else range(games):
        _add_game(store, *made[g])


def _house(store: LadderStore) -> None:
    for policy in ("random", "standard", "r56"):
        store.ensure_house_bot(bot_id=f"h_{policy}", name=NAMES[policy], policy=policy)


# ------------------------------------------------------------- the fit
def test_fit_recovers_a_synthetic_league_and_holds_the_anchors(tmp_path):
    store = LadderStore(tmp_path / "ladder.db")
    _league(store)
    result = ratings.fit(store.rated_rounds())
    assert result.converged and result.n_rounds == 3000
    got = {r.bot_id: r for r in result.ratings}
    assert sorted(got, key=lambda b: got[b].rating) == sorted(TRUE, key=TRUE.__getitem__)
    assert (got["h_standard"].rating, got["h_standard"].se) == (1000.0, 0.0)
    assert (got["h_r56"].rating, got["h_r56"].se) == (1059.0, 0.0)
    for bot, true in TRUE.items():
        if bot not in ratings.ANCHORS:
            assert 5.0 < got[bot].se < 40.0, bot
            assert abs(got[bot].rating - true) < 3.5 * got[bot].se, (bot, got[bot].rating, true)
    assert all(abs(f - t) < 30.0 for f, t in zip(result.banker, TRUE_BANKER, strict=True))


def test_a_bot_that_wins_every_round_still_has_a_finite_rating():
    seats = ["b_win", "h_standard", "h_r56", "b_lose"]
    rounds = [(seats, RoundRow("g", n, 0, True, "S", 0, 0, 0, 3)) for n in range(1, 41)]
    got = {r.bot_id: r for r in ratings.fit(rounds).ratings}
    assert math.isfinite(got["b_win"].rating) and got["b_win"].rating > 1100
    assert math.isfinite(got["b_lose"].rating) and got["b_lose"].rating < 1000


def test_provisional_needs_enough_rounds_and_distinct_partners():
    def rounds_with(partners: list[str], n: int) -> list[tuple[list[str], RoundRow]]:
        return [(["b_new", "h_standard", partners[i % len(partners)], "h_r56"],
                 RoundRow("g", i, 0, True, "S", 0, 0, i % 2, 1)) for i in range(n)]

    def provisional(partners: list[str], n: int) -> bool:
        return {r.bot_id: r for r in ratings.fit(rounds_with(partners, n)).ratings}["b_new"].provisional

    enough = [f"p{i}" for i in range(ratings.PROVISIONAL_PARTNERS)]
    rounds = ratings.PROVISIONAL_ROUNDS
    assert provisional(enough, rounds - 1) and not provisional(enough, rounds)
    assert provisional(enough[:-1], 2 * rounds)
    assert provisional(["b_new"], 2 * rounds)  # a bot seated as its own partner has no partner
    anchors = {r.bot_id: r for r in ratings.fit(rounds_with(enough, 2)).ratings}
    assert not anchors["h_standard"].provisional and anchors["h_standard"].rounds == 2


def test_first_round_forfeit_has_no_rating_effect(tmp_path):
    table, clock = _new(tmp_path, remote=(2,))
    asyncio.run(_play_out(table, clock, lambda _seat, _view: None))
    store = table._rt.store
    assert table.forfeited == {2}
    card, = store.recent_games()
    assert not card["rated"] and card["rated_rounds"] == 0
    assert "house_fallbacks" not in card
    assert store.rated_rounds() == []
    assert store.rated_exposure("b_r2") == (0, 0)
    assert ratings.refit(store) is None


def test_live_rounds_stop_at_a_forfeit_and_do_not_dip_when_the_game_ends(tmp_path):
    table, clock = _new(tmp_path, remote=(2,))
    store = table._rt.store
    seen: list[tuple[int, int]] = []

    def probe() -> bool:
        seen.append((table.game.round_no, store.live_exposure().get("b_r2", (0, 0))[0]))
        return False

    asyncio.run(_play_out(table, clock, lambda s, v: seeded_policy(s, v) if v["match"]["round_no"] < 3 else None,
                          until=probe))
    assert table.status == "finished" and table.forfeited == {2} and table.game.round_no == 3
    counted = [n for _, n in seen]
    assert counted == sorted(counted) and counted[-1] == 2
    assert store.live_exposure()["b_r2"] == store.rated_exposure("b_r2") == (2, 1)


def test_record_counts_rated_games_with_a_winner_on_one_side(tmp_path):
    store = LadderStore(tmp_path / "ladder.db")
    sides = ["a", "b", "c", "d"], ["b", "a", "c", "d"], ["a", "a", "c", "d"], ["a", "b", "a", "d"]
    for i, seats in enumerate(sides):
        _add_game(store, f"g{i}", seats, [])                    # seats 0 and 2 win each
    _add_game(store, "unrated", sides[0], [], rated=False)
    _add_game(store, "running", sides[0], [], status="active")
    store.create_game(game_id="forfeit", seed_secret=b"s" * 32, config={}, seats=sides[0], engine_digest="e")
    store.finish_game("forfeit", status="finished", rated=True, result={"winner_team": None, "forfeited": [1]})
    assert store.record("a") == {"wins": 2, "losses": 1}
    assert store.record("c") == {"wins": 3, "losses": 0}
    assert store.record("d") == {"wins": 0, "losses": 4}
    assert store.record("nobody") == {"wins": 0, "losses": 0}


def test_forfeited_game_with_a_stored_winner_has_none(tmp_path):
    """Play once went on after a forfeit, so a stored result can name a winner too."""
    store = LadderStore(tmp_path / "ladder.db")
    seats = ["a", "b", "c", "d"]
    store.create_game(game_id="g", seed_secret=b"s" * 32, config={}, seats=seats, engine_digest="e")
    store.append_action(ActionRow("g", 0, 3, 2, 1, "pass", (), auto=1), StrikeRow("g", "c", 2, 1, "timeout"))
    for n in range(1, 5):
        store.record_round(RoundRow("g", n, 0, True, "S", 40, 0, 0, 1))
    store.finish_game("g", status="finished", rated=True, result={"forfeited": [2], "winner_team": 0, "rounds": 4})
    assert [store.record(b) for b in seats] == [{"wins": 0, "losses": 0}] * 4
    card, = store.recent_games()
    assert card["winner_team"] is None and card["rated"] and card["rated_rounds"] == 2
    assert [store.rated_exposure(b) for b in seats] == [(2, 1)] * 4


def test_first_forfeit_limits_all_seats_and_corrupt_game_is_skipped(tmp_path, caplog):
    store = LadderStore(tmp_path / "ladder.db")
    seats = ["a", "b", "c", "d"]
    store.create_game(game_id="g", seed_secret=b"s" * 32, config={}, seats=seats, engine_digest="e")
    for seq, (seat, n) in enumerate(((0, 1), (0, 2), (1, 2), (0, 2), (1, 3), (1, 3))):
        store.append_action(ActionRow("g", seq, n, seat, seq, "pass", (), auto=1),
                            StrikeRow("g", seats[seat], seat, seq, "timeout"))
    for n in range(1, 5):
        store.record_round(RoundRow("g", n, 0, True, "S", 40, 0, 0, 1))
    store.finish_game("g", status="finished", rated=True, result={"forfeited": [0, 1], "rounds": 4})
    card, = store.recent_games("b")
    assert card["rated"] and card["rated_rounds"] == 1 and card["rounds"] == 4
    observations = store.rated_rounds()
    assert [(bots, r.round_no) for bots, r in observations] == [(seats, 1)]
    assert [store.rated_exposure(b) for b in seats] == [(1, 1)] * 4
    assert ratings.fit(observations).converged
    store.create_game(game_id="bad", seed_secret=b"s" * 32, config={}, seats=seats, engine_digest="e")
    store.finish_game("bad", status="finished", rated=True, result={"forfeited": [3]})
    cards = {g["id"]: g for g in store.recent_games()}
    assert not cards["bad"]["rated"] and cards["bad"]["rated_rounds"] == 0
    assert cards["g"] == card
    assert store.rated_rounds() == observations
    assert store.rated_exposure("a") == (1, 1)
    assert "missing forfeit strike game=bad" in caplog.text
    assert ratings.refit(store) is not None


@pytest.mark.parametrize("payload", [
    "{", "[]", '{"forfeited":null}', '{"forfeited":[false]}', '{"forfeited":[[0]]}',
    '{"forfeited":[4]}', '{"forfeited":[0,0]}', '{"forfeited":"0"}',
])
def test_corrupt_result_is_local_to_one_game(tmp_path, payload):
    store = LadderStore(tmp_path / "ladder.db")
    for gid in ("bad", "good"):
        store.create_game(game_id=gid, seed_secret=b"s" * 32, config={}, seats=list("abcd"), engine_digest="e")
        for n in (1, 2):
            store.record_round(RoundRow(gid, n, 0, True, "S", 40, 0, 0, 1))
        store.append_action(ActionRow(gid, 0, 2, 0, 1, "pass", (), auto=1),
                            StrikeRow(gid, "a", 0, 1, "timeout"))
        store.finish_game(gid, status="finished", rated=True, result={"forfeited": [0]})
    with closing(store._open()) as conn, conn:
        conn.execute("UPDATE ladder_games SET result_json = ? WHERE id = 'bad'", (payload,))

    assert store.forfeits("a") == (1, None)
    assert ratings.refit(store) is not None
    assert [r.game_id for _, r in store.rated_rounds()] == ["good"]
    assert store.rated_exposure("a") == (1, 1)
    assert [game["id"] for game in store.recent_games("a")] == ["good"]


def test_only_finished_rated_games_count(tmp_path):
    store = LadderStore(tmp_path / "ladder.db")
    _league(store, games=40)
    before = ratings.fit(store.rated_rounds())
    assert ratings.refit(store) is not None
    # lopsided rounds where the weakest bot beats R56, in games the table did not rate
    seats = ["h_random", "b_low", "h_r56", "b_mid"]
    upset = [RoundRow("", n, 1, True, "S", 200, 0, 0, 3) for n in range(1, 30)]
    for game_id, status, rated in (("g_fallback", "finished", False), ("g_void", "void", False),
                                   ("g_failed", "failed", True), ("g_live", "active", True)):
        _add_game(store, game_id, seats, [replace(r, game_id=game_id) for r in upset], status=status, rated=rated)
    assert ratings.fit(store.rated_rounds()) == before
    for entry in before.ratings:
        assert store.rated_exposure(entry.bot_id) == (entry.rounds, entry.partners)
    assert ratings.refit(store) is None


def test_the_same_rounds_give_the_same_ratings_in_any_insertion_order(tmp_path):
    a, b = LadderStore(tmp_path / "a.db"), LadderStore(tmp_path / "b.db")
    order = list(range(60))
    random.Random(3).shuffle(order)
    _league(a, games=60)
    _league(b, games=60, order=order)
    _house(a)
    _house(b)
    ratings.refit(a)
    ratings.refit(b)
    fa, fb = a.latest_fit(), b.latest_fit()
    assert fa is not None and fb is not None and fa.gauge == fb.gauge
    assert [r for r, _ in a.fit_ratings(fa.id)] == [r for r, _ in b.fit_ratings(fb.id)]
    assert ratings.fit(a.rated_rounds()) == ratings.fit(a.rated_rounds())


def test_an_empty_store_has_no_fit_and_an_empty_board(tmp_path):
    store = LadderStore(tmp_path / "ladder.db")
    assert ratings.refit(store) is None
    assert store.latest_fit() is None
    assert ratings.leaderboard(store) == {"bots": [], "fit": None}
    empty = ratings.fit([], include=["h_standard", "h_r56"])
    assert empty.converged and [(r.bot_id, r.rating, r.rounds) for r in empty.ratings] == [
        ("h_r56", 1059.0, 0), ("h_standard", 1000.0, 0)]


HOUSE = ["h_random", "h_heuristic", "h_standard", "h_r56"]


def _all_house(store: LadderStore) -> None:
    _house(store)
    store.ensure_house_bot(bot_id="h_heuristic", name=NAMES["heuristic"], policy="heuristic")


def test_before_any_fit_the_board_lists_the_anchors_ranked_and_other_house_bots_new(tmp_path):
    store = LadderStore(tmp_path / "ladder.db")
    _all_house(store)
    store.create_bot(bot_id="b_x", name="X", description="", reg_tag=f"{1:016x}", key_hash=f"{1:064x}")
    board = ratings.leaderboard(store, [*HOUSE, "b_x", "h_absent"])
    assert board["fit"] is None
    assert [(b["rank"], b["id"], b["rating"], b["provisional"], b["pinned"]) for b in board["bots"]] == [
        (1, "h_r56", 1059.0, False, True), (2, "h_standard", 1000.0, False, True),
        (None, "h_heuristic", None, True, False), (None, "h_random", None, True, False)]
    assert all(b["house"] and b["rounds"] == 0 for b in board["bots"])
    assert board["bots"][0]["ci95"] == [1059.0, 1059.0] and board["bots"][2]["ci95"] is None
    # only the bots the server seats: none listed, none shown
    assert ratings.leaderboard(store) == {"bots": [], "fit": None}
    assert [b["id"] for b in ratings.leaderboard(store, ["h_random"])["bots"]] == ["h_random"]


def test_the_board_lists_a_new_bot_after_its_first_round_and_counts_rounds_as_they_end(tmp_path):
    store = LadderStore(tmp_path / "ladder.db")
    _all_house(store)
    store.create_bot(bot_id="b_x", name="X", description="", reg_tag=f"{1:016x}", key_hash=f"{1:064x}")
    seats = ["b_x", "h_standard", "h_random", "h_standard"]
    store.create_game(game_id="g_1", seed_secret=b"s" * 32, config={}, seats=seats, engine_digest="e")

    def row(bot_id: str) -> tuple | None:
        found = [b for b in ratings.leaderboard(store, HOUSE)["bots"] if b["id"] == bot_id]
        return (found[0]["rank"], found[0]["rating"], found[0]["rounds"], found[0]["partners"],
                found[0]["provisional"], found[0]["house"]) if found else None

    assert row("b_x") is None
    for n in (1, 2, 3):
        store.record_round(RoundRow("g_1", n, 0, True, "S", 40, 0, 0, 1))
        assert row("b_x") == (None, None, n, 1, True, False)
        # seated twice, and its own partner: each round counts once
        assert row("h_standard") == (2, 1000.0, n, 0, False, True)
    assert store.rated_exposure("b_x") == (0, 0)      # placement waits for the game to finish
    store.finish_game("g_1", status="finished", rated=True, result={"winner_team": 0})
    assert row("b_x") == (None, None, 3, 1, True, False)
    assert ratings.refit(store) is not None
    rated = row("b_x")
    assert rated is not None and rated[1] is not None and rated[2:] == (3, 1, True, False)

    # after a fit: rounds of a running game, then of one that ended since
    store.create_game(game_id="g_2", seed_secret=b"s" * 32, config={}, seats=seats, engine_digest="e")
    store.record_round(RoundRow("g_2", 1, 0, True, "S", 40, 0, 0, 1))
    assert row("b_x") == (None, rated[1], 4, 1, True, False)
    store.finish_game("g_2", status="finished", rated=True, result={"winner_team": 0})
    assert row("b_x") == (None, rated[1], 4, 1, True, False)
    # a game that is thrown out takes its rounds back
    with closing(store._open()) as conn, conn:
        conn.execute("UPDATE ladder_games SET rated = 0 WHERE id = 'g_2'")
    assert row("b_x") == (None, rated[1], 3, 1, True, False)


def test_the_board_counts_a_game_that_ends_in_the_second_of_a_fit_and_unites_partners_across_it(tmp_path):
    clock = [100.1]
    store = LadderStore(tmp_path / "ladder.db", clock=lambda: clock[0])
    _all_house(store)
    store.create_bot(bot_id="b_x", name="X", description="", reg_tag=f"{1:016x}", key_hash=f"{1:064x}")

    def play(game_id: str, partner: str) -> None:
        store.create_game(game_id=game_id, seed_secret=b"s" * 32, config={},
                          seats=["b_x", "h_standard", partner, "h_standard"], engine_digest="e")
        store.record_round(RoundRow(game_id, 1, 0, True, "S", 40, 0, 0, 1))
        seen.append(board())
        store.finish_game(game_id, status="finished", rated=True, result={"winner_team": 0})
        seen.append(board())

    def board() -> tuple[int, int]:
        entry = next(b for b in ratings.leaderboard(store, HOUSE)["bots"] if b["id"] == "b_x")
        return entry["rounds"], entry["partners"]

    seen: list[tuple[int, int]] = []
    play("g_1", "h_random")
    assert ratings.refit(store) is not None
    clock[0] = 100.6      # the same whole second as the fit
    play("g_2", "h_heuristic")
    clock[0] = 102.6
    play("g_3", "h_random")
    assert seen == [(1, 1), (1, 1), (2, 2), (2, 2), (3, 2), (3, 2)]
    assert store.rated_exposure("b_x") == (3, 2)
    for bot_id, exposure in store.live_exposure().items():
        assert exposure == store.rated_exposure(bot_id)


def test_an_unseated_anchor_is_listed_only_once_it_has_played(tmp_path):
    store = LadderStore(tmp_path / "ladder.db")
    _all_house(store)

    def play(game_id: str, seats: list[str]) -> list[str]:
        store.create_game(game_id=game_id, seed_secret=b"s" * 32, config={}, seats=seats, engine_digest="e")
        store.record_round(RoundRow(game_id, 1, 0, True, "S", 40, 0, 0, 1))
        store.finish_game(game_id, status="finished", rated=True, result={"winner_team": 0})
        assert ratings.refit(store) is not None      # a fit rates every registered anchor
        return [b["id"] for b in ratings.leaderboard(store, ["h_r56"])["bots"]]

    assert play("g_1", ["h_r56", "h_random"] * 2) == ["h_r56"]
    assert play("g_2", ["h_r56", "h_standard"] * 2) == ["h_r56", "h_standard"]


def test_a_banned_or_unseated_bot_stays_off_the_board_while_its_game_runs(tmp_path):
    store = LadderStore(tmp_path / "ladder.db")
    _all_house(store)
    store.create_bot(bot_id="b_x", name="X", description="", reg_tag=f"{1:016x}", key_hash=f"{1:064x}")
    store.create_game(game_id="g_1", seed_secret=b"s" * 32, config={},
                      seats=["b_x", "h_standard", "h_random", "h_standard"], engine_digest="e")
    store.record_round(RoundRow("g_1", 1, 0, True, "S", 40, 0, 0, 1))
    # an unseated anchor stays, since its rating sets the scale; an unseated Random does not
    assert [(b["id"], b["rating"]) for b in ratings.leaderboard(store)["bots"]] == [("h_standard", 1000.0), ("b_x", None)]
    with closing(store._open()) as conn, conn:
        conn.execute("UPDATE ladder_bots SET status = 'banned' WHERE id = 'b_x'")
    assert [b["id"] for b in ratings.leaderboard(store)["bots"]] == ["h_standard"]


def test_a_fit_that_left_out_a_seated_house_bot_lists_it_new_after_the_fitted_rows(tmp_path):
    store = LadderStore(tmp_path / "ladder.db")
    _all_house(store)
    _league(store, games=60)
    ratings.refit(store)
    fitted = ratings.leaderboard(store, ["h_random", "h_standard", "h_r56"])
    board = ratings.leaderboard(store, HOUSE)
    assert board["fit"] == fitted["fit"] and board["bots"][:-1] == fitted["bots"]
    assert "h_heuristic" not in {b["id"] for b in fitted["bots"]}
    assert board["bots"][-1] == {"rank": None, "id": "h_heuristic", "name": "House Heuristic", "rating": None,
                                 "se": None, "ci95": None, "rounds": 0, "partners": 0, "provisional": True,
                                 "house": True, "pinned": False, "wins": 0, "losses": 0, "rounds_won": 0,
                                 "rounds_lost": 0, "last_played": None}


def test_the_ladder_board_and_house_pages_show_every_seated_house_bot_before_any_game(tmp_path, monkeypatch):
    from shengji.ladder.model_worker import ModelWorker
    from tests.ladder_routes_helpers import SETTINGS
    monkeypatch.setattr(ModelWorker, "offers", lambda self, policy: True)

    async def main() -> None:
        env = Env(tmp_path, settings=replace(SETTINGS, house=("heuristic", "standard", "r56")))
        await env.start()
        try:
            board = (await env.call("GET", "/leaderboard")).json()
            assert board["fit"] is None
            assert [(b["rank"], b["name"]) for b in board["bots"]] == [
                (1, "House R56"), (2, "House Standard"), (None, "House Heuristic")]
            for entry in board["bots"]:
                page = (await env.call("GET", f"/bots/{entry['id']}")).json()
                assert page["bot"] == {"id": entry["id"], "name": entry["name"], "house": True}
                assert page["standing"] == entry and page["rank"] == entry["rank"]
                assert page["games"] == [] and page["playing_now"] is False
                assert page["record"] == {"wins": 0, "losses": 0}
            assert (await env.call("GET", "/bots/h_smart")).status_code == 404
            info = (await env.call("GET", "/info")).json()
            assert info["house"] == ["heuristic", "standard", "r56"]
        finally:
            await env.close()

    asyncio.run(main())


def test_a_fit_is_written_whole_and_only_the_newest_are_kept(tmp_path):
    store = LadderStore(tmp_path / "ladder.db")
    _house(store)
    rows = ratings.fit([], include=["h_standard"]).ratings
    ids = [store.save_fit(n_rounds=n, gauge="{}", rows=rows, keep=2) for n in range(4)]
    latest = store.latest_fit()
    assert latest is not None and (latest.id, latest.n_rounds) == (ids[-1], 3)
    with closing(sqlite3.connect(store.path)) as conn:
        assert [r[0] for r in conn.execute("SELECT id FROM ladder_fits ORDER BY id")] == ids[2:]
        assert {r[0] for r in conn.execute("SELECT fit_id FROM ladder_ratings")} == set(ids[2:])


def test_an_unconverged_fit_is_never_saved_and_the_rounds_stay_eligible(tmp_path, monkeypatch):
    store = LadderStore(tmp_path / "ladder.db")
    _house(store)
    _league(store, games=60)
    good = ratings.refit(store)
    assert good is not None
    _league(store, games=62, order=[60, 61])
    monkeypatch.setattr(ratings, "MAX_ITERATIONS", 1)
    assert ratings.refit(store) is None
    latest = store.latest_fit()
    assert latest is not None and latest.id == good and latest.n_rounds == 1200
    monkeypatch.undo()
    again = ratings.refit(store)
    latest = store.latest_fit()
    assert again is not None and latest is not None and latest.id == again and latest.n_rounds == 1240


def test_an_exhausted_line_search_is_not_convergence():
    class Refuses:
        """Every step away from zero raises the loss."""

        def loss(self, theta: np.ndarray) -> float:
            return 0.0 if not theta.any() else 1.0

        def derivatives(self, theta: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            return np.ones_like(theta), np.eye(len(theta))

    theta, _hess, _it, converged = ratings._newton(Refuses(), np.zeros(2))  # type: ignore[arg-type]
    assert not converged and not theta.any()


# ------------------------------------------------------- the leaderboard
def test_leaderboard_answers_503_when_the_ladder_is_off():
    app = FastAPI()
    routes.register_ladder(app)
    with TestClient(app) as c:
        r = c.get("/api/ladder/leaderboard")
    assert (r.status_code, r.json()["error"]["code"]) == (503, "ladder_disabled")


def test_placement_updates_between_fits_without_publishing_a_rank_early(tmp_path):
    async def main() -> None:
        env = Env(tmp_path)
        await env.start()
        try:
            await env.register("Builder", "198.51.100.1")
            bot = env.ids["Builder"]
            _house(env.store)
            # The first three games stay one partner short; the fourth adds the last one.
            houses = ("h_standard", "h_random", "h_r56")
            short = houses[:ratings.PROVISIONAL_PARTNERS - 1]
            partners = [short[i % len(short)] for i in range(3)] + [houses[len(short)]]
            each = ratings.PROVISIONAL_ROUNDS // 3 + 1      # enough rounds by the third game
            for i, partner in enumerate(partners):
                gid = f"g_{i}"
                left, right = sorted(set(houses) - {partner})
                seats = [bot, left, partner, right]
                rounds = [RoundRow(gid, n, 0, True, "S", 40, 0, 0, 1) for n in range(1, each + 1)]
                _add_game(env.store, gid, seats, rounds)
                if i == 2:
                    ratings.refit(env.store)
                    mine = (await env.call("GET", "/bots/me", bot="Builder")).json()
                    assert mine["placement_needed"] == {"rounds": 0, "partners": 1}
            profile = (await env.call("GET", f"/bots/{bot}")).json()
            assert profile["standing"]["rounds"] == profile["rounds"] == 4 * each
            assert profile["standing"]["provisional"]
            assert profile["placement_needed"] == {"rounds": 0, "partners": 0}
            assert profile["rank"] is None
            assert profile["history"] == [{"at": int(env.now()), "rating": profile["standing"]["rating"],
                                           "rounds": 3 * each, "provisional": True}]
            ratings.refit(env.store)
            updated = (await env.call("GET", f"/bots/{bot}")).json()
            assert updated["history"] == [{"at": int(env.now()), "rating": updated["standing"]["rating"],
                                           "rounds": 4 * each, "provisional": False}]
            assert (await env.call("GET", "/bots/me", bot="Builder")).json()["rank"] is not None
        finally:
            await env.close()

    asyncio.run(main())


def test_leaderboard_lists_ranked_then_provisional_bots_with_no_tags(tmp_path, monkeypatch):
    from shengji.ladder.model_worker import ModelWorker
    from tests.ladder_routes_helpers import SETTINGS
    monkeypatch.setattr(ModelWorker, "offers", lambda self, policy: True)

    async def main() -> None:
        env = Env(tmp_path, settings=replace(SETTINGS, house=("random", "standard", "r56")))
        await env.start()
        try:
            for name in ("Low", "Mid", "Good", "Top", "Fresh"):
                assert (await env.register(name, f"198.51.{len(env.ids)}.7")).status_code == 201
            ids = {"b_low": env.ids["Low"], "b_mid": env.ids["Mid"], "b_good": env.ids["Good"],
                   "b_top": env.ids["Top"]}
            _house(env.store)
            _league(env.store, games=60)
            with closing(sqlite3.connect(env.store.path)) as conn, conn:
                for old, new in ids.items():
                    conn.execute("UPDATE ladder_games SET seats_json = replace(seats_json, ?, ?)",
                                 (f'"{old}"', f'"{new}"'))
            _add_game(env.store, "g_fresh", [env.ids["Fresh"], "h_random", "h_standard", "h_r56"],
                      [RoundRow("g_fresh", 1, 0, True, "S", 40, 0, 0, 1)])
            ratings.refit(env.store)
            r = await env.call("GET", "/leaderboard")
            assert r.status_code == 200
            body = r.json()
            assert set(body["fit"]) == {"at", "rounds", "anchors", "banker"} and body["fit"]["rounds"] == 1201
            bots = body["bots"]
            assert {tuple(sorted(b)) for b in bots} == {("ci95", "house", "id", "last_played", "losses", "name",
                                                        "partners", "pinned", "provisional", "rank", "rating",
                                                        "rounds", "rounds_lost", "rounds_won", "se", "wins")}
            ranked = [b for b in bots if b["rank"] is not None]
            assert [b["rank"] for b in ranked] == list(range(1, len(ranked) + 1))
            low = [b["rating"] - 2 * b["se"] for b in ranked]
            assert low == sorted(low, reverse=True)
            assert [b["name"] for b in ranked][:2] == ["Top", "Good"]
            for entry in (ranked[0], bots[-1]):
                profile = await env.call("GET", f"/bots/{entry['id']}")
                assert profile.json()["standing"] == entry
            for entry in bots:
                assert env.store.rated_exposure(entry["id"]) == (entry["rounds"], entry["partners"])
            top = (await env.call("GET", "/bots/me", bot="Top")).json()
            assert top["rank"] == 1 and top["placement_needed"] == {"rounds": 0, "partners": 0}
            fresh = bots[-1]
            assert (fresh["name"], fresh["rank"], fresh["provisional"], fresh["rounds"]) == ("Fresh", None, True, 1)
            by_name = {b["name"]: b for b in bots}
            assert by_name["House R56"]["house"] and by_name["House R56"]["pinned"] and by_name["House R56"]["rating"] == 1059.0
            assert by_name["House Random"]["house"] and not by_name["House Random"]["pinned"]
            assert not by_name["Top"]["house"]
            lo, hi = by_name["Top"]["ci95"]
            assert lo < by_name["Top"]["rating"] < hi
            tags = [b.reg_tag for b in map(env.store.bot, env.ids.values()) if b is not None]
            assert tags and not any(t in r.text for t in tags if t)
            assert "198.51" not in r.text and "tag" not in r.text and "key" not in r.text
        finally:
            await env.close()

    asyncio.run(main())


def test_the_matchmaker_refits_on_its_first_tick_and_then_hourly(tmp_path):
    async def main() -> None:
        env = Env(tmp_path)
        _house(env.store)
        _league(env.store, games=10)
        await env.start()
        try:
            await env.drive(lambda: env.store.latest_fit() is not None)
            first = env.store.latest_fit()
            assert first is not None and first.n_rounds == 200
            _league(env.store, games=12, order=[10, 11])
            await env.drive(lambda: env.clock.t > ratings.FIT_EVERY_S - 10)
            assert env.store.latest_fit() == first
            await env.drive(lambda: env.store.latest_fit() != first)
            latest = env.store.latest_fit()
            assert latest is not None and latest.n_rounds == 240 and env.clock.t >= ratings.FIT_EVERY_S
        finally:
            await env.close()

    asyncio.run(main())


def test_forfeit_pause_survives_restart_and_ages_from_third_event(tmp_path):
    async def main() -> None:
        env = await Env(tmp_path).start()
        try:
            await env.queued("Silent", "192.0.2.7")
            bot = env.ids["Silent"]
            for i in range(3):
                env.clock.t += 60
                gid = f"game{i}"
                env.store.create_game(game_id=gid, seed_secret=b"s" * 32, config={},
                                      seats=[bot, "b", "c", "d"], engine_digest="e")
                for seq in range(3):
                    env.store.append_action(ActionRow(gid, seq, 1, 0, seq, "pass", (), auto=1),
                                            StrikeRow(gid, bot, 0, seq, "timeout"))
                env.store.finish_game(gid, status="finished", rated=False, result={"forfeited": [0]})
                if i < 2:
                    assert (await env.call("POST", "/queue", bot="Silent")).status_code == 200
            until = int(env.now()) + 86400
            me = (await env.call("GET", "/bots/me", bot="Silent")).json()
            assert me["forfeits_24h"] == 3 and me["forfeit_cooldown_until"] == until
            assert me["queue"]["paused"]
            assert await env.ladder.mm.tick() == []
            await env.stop()
            await env.start()
            env.clock.t += 86399
            r = await env.call("POST", "/queue", bot="Silent")
            assert r.status_code == 409 and r.headers["retry-after"] == "1"
            assert r.json()["error"]["reason"] == "forfeit_cooldown"
            assert env.store.forfeits(bot) == (1, until)
            assert await env.ladder.mm.tick() == []
            env.clock.t += 1
            assert env.store.forfeits(bot) == (0, None)
            assert (await env.call("POST", "/queue", bot="Silent")).status_code == 200
            assert len(await env.ladder.mm.tick()) == 1
        finally:
            await env.close()

    asyncio.run(main())


@pytest.mark.parametrize("after", [False, True])
def test_ban_reconciles_uncertain_commit_before_resuming(tmp_path, monkeypatch, after):
    async def main() -> None:
        env = await Env(tmp_path).start()
        try:
            await env.queued("Ann", "198.51.100.1")
            mm = env.ladder.mm
            [table] = await mm.tick()
            bot_id = env.ids["Ann"]
            _fail(monkeypatch, env.store, "ban", after=after)
            if after:
                assert await mm.ban(bot_id, "farming") == 1
                assert not TABLES and bot_id not in mm.queue
                assert env.store.ban_count(bot_id) == 1
            else:
                with pytest.raises(sqlite3.OperationalError):
                    await mm.ban(bot_id, "farming")
                assert TABLES[table.game_id] is not table and bot_id in mm.queue
                assert env.store.ban_count(bot_id) is None
        finally:
            await env.close()

    asyncio.run(main())


def test_ban_voids_games_and_rebuilds_public_ratings(tmp_path):
    async def body(env: Env) -> None:
        admin = {"authorization": f"Bearer {ADMIN}"}
        for i, name in enumerate(("Ann", "Bob", "Cat", "Dan", "Eve")):
            assert (await env.register(name, f"10.0.{i}.1")).status_code == 201
        target = env.ids["Ann"]
        peer = env.ids["Bob"]
        path = f"/admin/bots/{target}/ban"
        reason = {"reason": "collusion"}
        for gid, first in [("dirty", target), ("clean", env.ids["Eve"])]:
            seats = [first, peer, env.ids["Cat"], env.ids["Dan"]]
            env.store.create_game(game_id=gid, seed_secret=b"x" * 32, config={}, seats=seats, engine_digest="e")
            env.store.record_round(RoundRow(gid, 1, 0, True, "S", 40, 0, 0, 1))
            env.store.finish_game(gid, status="finished", rated=True, result={"winner_team": 0})
        assert ratings.refit(env.store) is not None
        assert env.store.rating_history(peer)[0]["rounds"] == 2
        await env.queued("Ann", "10.0.0.1")
        [live] = await env.ladder.mm.tick()
        await env.queued("Bob", "10.0.1.1")
        env.ladder.mm.queue[peer].cooldown_until = int(env.now()) + 60
        assert (await env.call("POST", path, bot="Ann", json=reason)).status_code == 401
        assert (await env.call("POST", path, headers=admin, json={})).status_code == 400
        assert (await env.call("POST", "/admin/bots/h_random/ban", headers=admin, json=reason)).status_code == 404
        assert live.status == "active"
        stale = env.store.bot(target)
        assert stale is not None
        for _ in range(2):
            result = await env.call("POST", path, headers=admin, json=reason)
            assert result.json() == {"banned": True, "voided": 2}
        assert env.store.moderation_generation() == 1 and not TABLES
        assert set(env.ladder.mm.queue) == {peer} and env.ladder.mm.queue[peer].cooldown_until == 0
        assert [b.id for b in env.store.queued_bots()] == [peer]
        with pytest.raises(KeyError):
            await env.ladder.mm.join(stale)
        assert (await env.call("GET", "/bots/me", bot="Ann")).status_code == 401
        assert (await env.call("GET", f"/bots/{target}")).status_code == 404
        assert (await env.call("GET", "/games/dirty/replay")).status_code == 404
        assert {g.id for g in env.store.games_with_status("void")} == {"dirty", live.game_id}
        board = (await env.call("GET", "/leaderboard")).json()
        assert board["fit"]["rounds"] == 1 and target not in {b["id"] for b in board["bots"]}
        assert env.store.rating_history(peer)[0]["rounds"] == 1
        await env.stop()
        await env.start()
        assert not TABLES and target not in env.ladder.mm.queue
        assert env.store.rated_exposure(peer) == (1, 1)

    run(tmp_path, body)


def test_ban_during_fit_cannot_republish_a_void_round(tmp_path, monkeypatch):
    async def body(env: Env) -> None:
        await env.register("Ann", "198.51.100.1")
        target = env.ids["Ann"]
        env.store.create_game(game_id="g", seed_secret=b"x" * 32, config={}, engine_digest="e",
                              seats=[target, "b_a", "b_b", "b_c"])
        env.store.record_round(RoundRow("g", 1, 0, True, "S", 40, 0, 0, 1))
        env.store.finish_game("g", status="finished", rated=True, result={"winner_team": 0})
        assert ratings.refit(env.store) is not None
        assert env.store.rating_history(target)
        real = env.store.save_fit

        def interrupted(**kwargs):
            assert env.store.ban(target, "abuse") == 2
            return real(**kwargs)

        monkeypatch.setattr(env.store, "save_fit", interrupted)
        env.store.create_game(game_id="g2", seed_secret=b"y" * 32, config={}, engine_digest="e",
                              seats=[target, "b_a", "b_b", "b_c"])
        env.store.record_round(RoundRow("g2", 1, 0, True, "S", 40, 0, 0, 1))
        env.store.finish_game("g2", status="finished", rated=True, result={"winner_team": 0})
        assert ratings.refit(env.store) is None
        assert env.store.latest_fit() is None and not env.store.rating_history("b_a")
        assert ratings.leaderboard(env.store) == {"bots": [], "fit": None}

    run(tmp_path, body)


def test_fifth_finish_publishes_completed_placement_before_the_hour(tmp_path, monkeypatch):
    # Keep five real games within the hourly window on the virtual clock.
    config = matchmaker.table_config
    monkeypatch.setattr(matchmaker, "table_config", lambda s: replace(config(s), start_level="A", deal_card_s=0.01))

    async def body(env: Env) -> None:
        await env.register("Builder", "198.51.100.1")
        bot = env.ids["Builder"]
        _house(env.store)
        # Existing partners from previous sessions stay one short. The live
        # games add Random as the last one, without needing a model worker.
        prior = ("h_standard", "h_r56")[:ratings.PROVISIONAL_PARTNERS - 1]
        for i in range(2):
            gid, partner = f"prior_{i}", prior[i % len(prior)]
            seats = [bot, "h_random", partner, "h_random"]
            _add_game(env.store, gid, seats, [RoundRow(gid, n, 0, True, "S", 40, 0, 0, 1)
                                             for n in range(1, ratings.PROVISIONAL_ROUNDS // 2 + 1)])
        await env.drive(lambda: env.store.latest_fit() is not None)
        expected = ratings.PROVISIONAL_ROUNDS
        # A different bot finishes the fifth game. The counter is global.
        for i in range(5):
            name = "Builder" if i < 4 else "Other"
            await env.queued(name, "198.51.100.1" if i < 4 else "203.0.113.1")
            [table] = await env.ladder.mm.tick()
            await env.call("DELETE", "/queue", bot=name)
            await answer_until(env, table, lambda table=table: table.status != "active")
            await settle()
            assert table.status == "finished"
            if name == "Builder":
                expected += len(env.store.rounds(table.game_id))
            end = env.clock.t
            await env.drive(lambda end=end: env.clock.t >= end + 2 * env.settings.tick_s)
            await settle()
            mine = (await env.call("GET", "/bots/me", bot="Builder")).json()
            assert mine["page_url"].endswith(f"/ladder/bots/{bot}")
            assert mine["placement_needed"] == {"rounds": 0, "partners": 0}
            assert mine["partners"] == ratings.PROVISIONAL_PARTNERS and mine["rounds"] == expected
            assert (mine["rank"] is not None) == (i == 4)
        assert env.clock.t < 3600
        profile = (await env.call("GET", f"/bots/{bot}")).json()
        assert profile["standing"]["rank"] == mine["rank"]
        assert profile["standing"]["rounds"] == mine["rounds"]

    run(tmp_path, body)
