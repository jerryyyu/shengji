"""Private point-card audit on games produced through the ladder API."""
import contextlib
import json
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from shengji.ladder import point_audit
from shengji.ladder.pair_audit import PairAudit
from shengji.ladder.store import ActionRow
from shengji.ladder.table import AUTO_HOUSE, AUTO_ILLEGAL, AUTO_TIMEOUT
from shengji.ladder.timing_audit import PlayClock, TimingAudit
from tests.ladder_routes_helpers import ONE_TABLE, Env, answer_until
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
        assert report["banker_pins"]["rounds"] == len(env.store.rounds(gid))
        assert report["bots"] == 1 and report["house"]["games"] == 1
        assert report["compared"] == 0 and report["review_only"] == []
        assert not point_audit.report(path, day - timedelta(days=1))["games"]
        assert not point_audit.report(path, day + timedelta(days=1))["games"]
        house = report["house"]
        assert house["scoring"] + house["plain"] == 75 * len(env.store.rounds(gid))
        assert house["lost_scoring"] <= house["scoring"]
        assert house["lost_plain"] <= house["plain"]
        assert report["timing"]["measured_seats"] == 1
        assert report["timing"]["review_only"] == []
        output = json.dumps(report)
        assert all(secret not in output for secret in (gid, "Ann", env.keys["Ann"], env.ids["Ann"], "198.51.100"))
        with contextlib.closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE ladder_actions SET latency_ms = 28000 WHERE game_id = ? AND kind = 'play'", (gid,))
        delayed = point_audit.report(path, day)["timing"]
        assert delayed["review_only"] == [{"bot_id": env.ids["Ann"], "flagged_seats": 1, "measured_seats": 1}]
        with contextlib.closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE ladder_rounds SET attacker_points = attacker_points + 5 WHERE game_id = ? "
                       "AND round_no = ?", (gid, len(env.store.rounds(gid))))
        broken = point_audit.report(path, day)
        assert broken["timing"] == TimingAudit().report()
        assert broken["games"] == {"invalid": 1}
        assert broken["banker_pins"] == {"rounds": 0, "banker_calls": 0, "conflict_rounds": 0, "missing_copies": 0}
        assert broken["house"]["scoring"] == broken["bots"] == 0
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
            assert sample.clocks[seat].late == 1 and sample.clocks[seat].missing == 0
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

    run(tmp_path, body, ONE_TABLE)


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
            db.execute("UPDATE ladder_actions SET auto = ? WHERE game_id = ? AND kind = 'play'",
                       (AUTO_TIMEOUT, table.game_id))
        assert point_audit.report(path, day)["pairs"] == pairs
        with contextlib.closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE ladder_actions SET auto = 99 WHERE game_id = ?", (table.game_id,))
        assert point_audit.report(path, day)["pairs"] == PairAudit().report()

    run(tmp_path, body, ONE_TABLE)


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


def test_activity_joins_registration_and_request_tags_without_exporting_them(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        day = datetime.fromtimestamp(env.now(), UTC).date()
        path = env.store.path
        assert (await env.register("Ann", "198.51.100.1")).status_code == 201
        assert (await env.register("Bob", "203.0.113.2")).status_code == 201
        assert not point_audit.report(path, day)["activity"]["shared_groups"]
        env.clock.t += 6 * 86400
        for name in ("Bob", "Bob"):
            assert (await env.call("GET", "/bots/me", bot=name, ip="198.51.100.9")).status_code == 200
        assert not point_audit.report(path, day)["activity"]["shared_groups"]
        result = point_audit.report(path, day + timedelta(days=6))["activity"]
        assert result["registrations"] == 0 and result["shared_groups"] == 1
        assert result["network_review_only"] == [
            {"bots": 2, "seen_today": 1, "sample_ids": [env.ids["Bob"], env.ids["Ann"]]}]
        tags = env.store.owner_tag_days(env.ids["Bob"])[1]
        assert tags and all(tag not in json.dumps(result) for tag in tags)
        env.clock.t += 86400
        assert (await env.call("GET", "/bots/me", bot="Bob", ip="198.51.100.9")).status_code == 200
        assert not point_audit.report(path, day + timedelta(days=7))["activity"]["shared_groups"]

    run(tmp_path, body)


def test_activity_burst_crosses_midnight_and_excludes_exactly_one_minute_old(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        env.clock.t += 86400 - env.now() % 86400 - 60
        for i in range(11):
            if i == 1:
                env.clock.t += 1
            if i == 9:
                env.clock.t += 59
            assert (await env.register(f"Bot{i}", f"198.51.{i}.1")).status_code == 201
            day = datetime.fromtimestamp(env.now(), UTC).date()
            result = point_audit.report(env.store.path, day)["activity"]
            assert result["burst_review_only"] == (i == 10)
            if i >= 9:
                assert result["registrations"] == i - 8
                assert result["peak"] == i and result["peak_end_second_utc"] == 0

    run(tmp_path, body)


def test_activity_bounds_groups_and_members_even_for_a_shared_gateway(tmp_path: Path) -> None:
    async def body(env: Env) -> None:
        for i in range(11):
            name = f"Bot{i}"
            assert (await env.register(name, f"198.51.{i}.1")).status_code == 201
            for j in range(12):
                env.store.note_request(env.ids[name], f"{j:016x}")
        day = datetime.fromtimestamp(env.now(), UTC).date()
        result = point_audit.report(env.store.path, day)["activity"]
        assert result["shared_groups"] == 12
        assert len(result["network_review_only"]) == 10
        for group in result["network_review_only"]:
            assert group["bots"] == 11 and len(group["sample_ids"]) == 10

    run(tmp_path, body)


def test_play_clock_uses_the_table_deadline_and_skips_incomplete_seats() -> None:
    action = ActionRow("fixture", 0, 1, 0, 1, "play", ("C5",), latency_ms=900)
    clock = PlayClock()
    for _ in range(16):
        clock.record(action, 1000)
    for _ in range(4):
        clock.record(replace(action, latency_ms=899), 1000)
    clock.record(replace(action, kind="declare", latency_ms=None), 1000)
    clock.record(replace(action, auto=AUTO_ILLEGAL, latency_ms=None), 1000)
    assert clock == PlayClock(plays=20, late=16)
    audit = TimingAudit()
    audit.add("edge", clock)
    audit.add("edge", replace(clock, late=15))
    audit.add("short", replace(clock, plays=19))
    for latency in (None, -1, 1000):
        invalid = replace(clock)
        invalid.record(replace(action, latency_ms=latency), 1000)
        audit.add("incomplete", invalid)
    result = audit.report()
    assert result["short_seats"] == 1 and result["incomplete_seats"] == 3
    assert result["measured_seats"] == 2 and result["flagged_bots"] == 1
    assert result["review_only"] == [{"bot_id": "edge", "flagged_seats": 1, "measured_seats": 2}]


def test_banker_pins_follow_the_final_call_and_actual_plays() -> None:
    from tests.test_ladder_view import _shown_pair_buried

    rnd = _shown_pair_buried(25).game.round
    assert rnd is not None
    pair = {"e": "declare", "seat": 0, "cards": ["S2", "S2"]}
    plays = [{"e": "play", "seat": p.seat, "cards": p.cards} for trick in rnd.history for p in trick.plays]
    pins = point_audit.BankerPins()
    pins.record(0, [pair, *plays])
    assert pins.conflict_rounds == 1 and pins.missing_copies == 2

    single = {"e": "declare", "seat": 0, "cards": ["S2"]}
    own = {"e": "play", "seat": 0, "cards": ["S2"]}
    other = {"e": "play", "seat": 1, "cards": ["S2"]}
    pins.record(0, [single, {"e": "bury", "cards": ["S2"]}, own])
    pins.record(0, [single, dict(pair, seat=1)])
    pins.record(0, [other])
    assert pins.banker_calls == 2 and pins.conflict_rounds == 1
    pins.record(0, [single, other])
    pins.record(0, [single, pair, own])
    assert pins.rounds == 6 and pins.banker_calls == 4
    assert pins.conflict_rounds == 3 and pins.missing_copies == 4
