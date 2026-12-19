"""Private point-card audit on games produced through the ladder API."""
import contextlib
import json
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from shengji.ladder import point_audit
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
