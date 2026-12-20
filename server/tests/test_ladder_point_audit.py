"""Private point-card audit on games produced through the ladder API."""
import contextlib
import json
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from shengji.ladder import point_audit
from shengji.ladder.table import AUTO_HOUSE, AUTO_ILLEGAL, AUTO_TIMEOUT
from tests.ladder_routes_helpers import Env, answer_until
from tests.test_ladder_routes import run


def test_point_audit_counts_played_cards_and_rejects_corrupt_games(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        await env.queued("Ann", "198.51.100.1")
        [table] = await env.ladder.mm.tick()
        gid = table.game_id
        day = datetime.fromtimestamp(env.now(), UTC).date()
        path = env.store.path
        assert not point_audit.report(path, day)["games"]
        await env.call("DELETE", "/queue", bot="Ann")
        await answer_until(env, table, lambda: table.status != "active")
        assert table.status == "finished"
        day = datetime.fromtimestamp(env.now(), UTC).date()
        report = point_audit.report(path, day)
        assert report["games"] == {"included": 1}
        assert report["bots"] == 1 and report["house"]["games"] == 1
        assert report["compared"] == 0 and report["review_only"] == []
        assert not point_audit.report(path, day - timedelta(days=1))["games"]
        assert not point_audit.report(path, day + timedelta(days=1))["games"]
        house = report["house"]
        assert house["scoring"] + house["plain"] == 75 * len(env.store.rounds(gid))
        assert house["lost_scoring"] <= house["scoring"]
        assert house["lost_plain"] <= house["plain"]
        output = json.dumps(report)
        assert all(secret not in output for secret in (gid, "Ann", env.keys["Ann"], env.ids["Ann"], "198.51.100"))
        with contextlib.closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE ladder_rounds SET attacker_points = attacker_points + 5 WHERE game_id = ? "
                       "AND round_no = ?", (gid, len(env.store.rounds(gid))))
        broken = point_audit.report(path, day)
        assert broken["games"] == {"invalid": 1}
        assert broken["house"]["scoring"] == broken["bots"] == 0
        with contextlib.closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE ladder_actions SET auto = 1 WHERE game_id = ? AND seq = 0", (gid,))
        assert point_audit.report(path, day)["games"] == {"invalid": 1}

    run(tmp_path, body)


def test_point_review_compares_scoring_and_plain_losses_with_a_house_floor() -> None:
    baseline = point_audit.Sample(games=5, scoring=100, lost_scoring=45, plain=400, lost_plain=200)
    suspect = point_audit.Sample(games=5, scoring=100, lost_scoring=70, plain=400, lost_plain=200)
    weak = point_audit.Sample(games=5, scoring=100, lost_scoring=70, plain=400, lost_plain=280)
    edge = replace(suspect, lost_scoring=65)
    assert point_audit.review(baseline, {"edge": edge})["review_only"][0]["above_house"] == 0.20
    assert not point_audit.review(baseline, {"below": replace(edge, lost_scoring=64)})["review_only"]
    pool = {"suspect": suspect, "weak": weak, "short": replace(suspect, games=4)}
    result = point_audit.review(baseline, pool)
    assert result["compared"] == 2
    assert [(f["bot_id"], f["above_house"]) for f in result["review_only"]] == [("suspect", 0.25)]
    assert point_audit.review(replace(baseline, scoring=49), pool)["compared"] == 0


def test_one_timeout_excludes_only_the_automatic_play(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        await env.queued("Ann", "198.51.100.1")
        await env.queued("Bob", "203.0.113.2")
        [table] = await env.ladder.mm.tick()
        for bot in ("Ann", "Bob"):
            await env.call("DELETE", "/queue", bot=bot)
        _, seat = env.table_of("Ann")
        await answer_until(env, table, lambda: table.status != "active",
                           hold=lambda who, v: who == seat and v["decision"]["type"] == "play"
                           and table.strikes(who).match == 0)
        assert table.status == "finished" and table.strikes(seat).match == 1
        day = datetime.fromtimestamp(env.now(), UTC).date()
        path = env.store.path
        report = point_audit.report(path, day)
        assert report["games"] == {"included": 1}
        assert report["automatic_games"] == {env.ids["Ann"]: {"timeout": 1}}
        gid = table.game_id
        plays = [a for a in env.store.actions(gid) if a.kind == "play"]
        [missed] = [a for a in plays if a.auto == AUTO_TIMEOUT]
        assert missed.seat == seat
        game = env.store.game(gid)
        assert game is not None
        with contextlib.closing(sqlite3.connect(path)) as db, db:
            db.row_factory = sqlite3.Row
            sample = point_audit._sample(db, game)
            assert sample is not None
            manual = sample.seats[seat]
            assert manual.scoring + manual.plain == 25 * len(sample.winners) - len(missed.played or missed.cards)
            extra = [a for a in plays if a.seat == seat and not a.auto]
            house = next(a for a in plays if game.seats[a.seat] not in env.ids.values())
            for kind, action in [(AUTO_TIMEOUT, extra[0]), (AUTO_ILLEGAL, extra[1]), (AUTO_HOUSE, house)]:
                db.execute("UPDATE ladder_actions SET auto = ?, latency_ms = NULL WHERE game_id = ? AND seq = ?",
                           (kind, gid, action.seq))
        changed = point_audit.report(path, day)
        assert changed["automatic_games"] == {env.ids["Ann"]: {"timeout": 1, "illegal_cap": 1},
                                              game.seats[house.seat]: {"house": 1}}
        assert changed["house"]["scoring"] + changed["house"]["plain"] == (
            50 * len(sample.winners) - len(house.played or house.cards))

    run(tmp_path, body)


def test_random_reference_is_independent_of_other_house_policies() -> None:
    random = point_audit.Sample(scoring=100, lost_scoring=50, plain=100, lost_plain=50)
    strong = replace(random, lost_scoring=5)
    remote = replace(random, lost_scoring=60)
    sample = point_audit.GameSample(["r", "s", "s", "bot"], [random, strong, strong, remote], [1])
    houses: dict[str, point_audit.Sample] = {}
    players: dict[str, point_audit.Sample] = {}
    for _ in range(5):
        point_audit._aggregate({"r": "random", "s": "r56"}, sample, houses=houses, players=players)
    assert houses["r56"].games == houses["random"].games == 5
    assert point_audit.review(houses["r56"], players)["review_only"]
    assert not point_audit.review(houses["random"], players)["review_only"]
