"""What the board claims about a bot: an error that covers the truth, a rank
that luck does not buy, and which bots it leaves off."""
from __future__ import annotations

import random
import statistics

import pytest

from shengji.api.ratings import round_score
from shengji.ladder import ratings
from shengji.ladder.store import RatingRow, RoundRow
from tests.ladder_routes_helpers import ADMIN, Env
from tests.test_ladder_ratings import _add_game, _all_house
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
    for seed in range(60 if graded else 30):
        rng = random.Random(seed)
        rounds = []
        for g in range(30 if graded else 120):      # a won-or-lost field needs time to move the starting dispersion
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


def test_rank_follows_the_lower_bound(tmp_path):
    async def body(env: Env) -> None:
        for i, name in enumerate(("Lucky", "Steady")):
            await env.register(name, f"10.0.{i}.1")
        _all_house(env.store)
        _fitted(env.store, {env.ids["Lucky"]: (1090.0, 50.0), env.ids["Steady"]: (1020.0, 5.0),
                            "h_standard": (1000.0, 0.0), "h_r56": (1059.0, 0.0)})
        board = ratings.leaderboard(env.store, ["h_standard", "h_r56"])["bots"]
        assert [(b["rank"], b["name"]) for b in board] == [
            (1, "House R56"), (2, "Steady"), (3, "House Standard"), (4, "Lucky")]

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
