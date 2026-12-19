"""Private point-card audit on games produced through the ladder API."""
import contextlib
import json
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from shengji.ladder import point_audit
from shengji.ladder.pair_audit import PairAudit
from tests.ladder_routes_helpers import Env, answer_until
from tests.test_ladder_routes import run


def test_point_audit_counts_played_cards_and_excludes_automatic_games(tmp_path: Path) -> None:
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
        assert point_audit.report(path, day)["games"] == {"automatic": 1}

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


def test_pair_review_uses_only_complete_remote_matchups(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        await env.queued("Ann", "198.51.100.1")
        await env.queued("Bob", "203.0.113.2")
        [table] = await env.ladder.mm.tick()
        for bot in ("Ann", "Bob"):
            await env.call("DELETE", "/queue", bot=bot)
        await answer_until(env, table, lambda: table.status != "active")
        assert table.status == "finished"
        day = datetime.fromtimestamp(env.now(), UTC).date()
        path = env.store.path
        pairs = point_audit.report(path, day)["pairs"]
        assert (pairs["opponent_directions"], pairs["partnerships"]) in ((2, 0), (0, 1))
        assert not pairs["farming_review_only"] and not pairs["partners_review_only"]
        assert all(bot not in json.dumps(pairs) for bot in env.ids.values())
        with contextlib.closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE ladder_actions SET auto = 1 WHERE game_id = ?", (table.game_id,))
        assert point_audit.report(path, day)["pairs"] == PairAudit().report()

    run(tmp_path, body)


def test_concentrated_losses_are_directional_and_count_house_losses_once() -> None:
    kinds = {"a": "remote", "b": "remote", "h": "house"}
    audit = PairAudit()
    for _ in range(4):
        audit.add(["a", "b", "h", "h"], kinds, [1, 1, 1, 0])
    audit.add(["a", "a", "h", "b"], kinds, [1] * 20)
    assert audit.report()["ambiguous_games"] == 1
    assert not audit.report()["farming_review_only"]
    audit.add(["b", "h", "h", "a"], kinds, [0, 0, 0, 1])
    audit.add(["h", "a", "h", "h"], kinds, [0] * 10)
    assert audit.report()["farming_review_only"] == [
        {"bot": "a", "opponent": "b", "games": 5, "rounds": 20, "losses": 15, "all_losses": 25}]
    audit.add(["h", "a", "h", "h"], kinds, [0])
    assert not audit.report()["farming_review_only"]


def test_joint_lift_requires_both_players_apart_with_enough_games() -> None:
    kinds = {"a": "remote", "b": "remote", "h": "house"}
    audit = PairAudit()
    for _ in range(5):
        audit.add(["h", "b", "h", "a"], kinds, [1, 1, 1, 0])
        audit.add(["a", "h", "h", "h"], kinds, [0, 0, 1, 1])
    assert not audit.report()["partners_review_only"]
    for i in range(5):
        audit.add(["b", "h", "h", "h"], kinds, [0, 0, int(i > 0), 1])
    [flag] = audit.report()["partners_review_only"]
    assert flag["bots"] == ["a", "b"]
    assert flag["joint"] == {"games": 5, "rounds": 20, "wins": 15}
    assert [r["wins"] for r in flag["apart"]] == [10, 11]
    audit.add(["b", "h", "h", "h"], kinds, [0])
    assert not audit.report()["partners_review_only"]
