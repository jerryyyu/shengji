"""The ops dashboard's in-container aggregate query, against a fixture database.

The fixture is built with the server's own schema (``accounts.Store`` runs every
migration), so a schema change that breaks a dashboard query fails here
instead of on production. The room logs and support files are tiny files in
``tmp_path``.
"""

import hashlib
import importlib.util
import json
import os
import sqlite3
import subprocess
from pathlib import Path

import pytest

from shengji.api import accounts

HERE = Path(__file__).resolve().parents[1] / "scripts" / "ops_dashboard"
DAY = 86400
NOW = 1_800_000_000.0
TODAY = NOW - 5 * 3600


def _load(name):
    spec = importlib.util.spec_from_file_location(f"ops_{name}", HERE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


query = _load("query")
collector = _load("collector")


def _rating(conn, game, rnd, user, at, partner_bot=1, opponents_bots=2, abandoned=0):
    conn.execute(
        """INSERT INTO rating_events(game_id, round_no, user_id, created_at, team, banker_team,
               won, levels, abandoned, expected, actual, k, rating_before, rating_after, delta,
               partner_bot, opponents_bots)
           VALUES (?, ?, ?, ?, 0, 0, 1, 1, ?, 0.5, 0.6, 32, 1000, 1003, 3, ?, ?)""",
        (game, rnd, user, at, abandoned, partner_bot, opponents_bots))


def _round_start(t, bots, rnd=1, **extra):
    players = [{"seat": i, "name": f"p{i}", "is_bot": b} for i, b in enumerate(bots)]
    return json.dumps({"t": t, "room": "ROOM", "round": rnd, "e": "round_start",
                       "deck": list(range(60)), "players": players, **extra})


def _store(data):
    store = accounts.Store(data / "accounts.sqlite3")
    store.schema_version()                      # runs every migration
    return sqlite3.connect(data / "accounts.sqlite3")


@pytest.fixture
def world(tmp_path):
    data = tmp_path / "data"
    rs = _round_start
    lines = [
        rs(NOW - 2 * DAY, [False, True, True, True]),           # G2 round 1
        rs(NOW - 3000, [False, False, True, True]),             # G3 round 1
        rs(NOW - 600, [False, False, False, True], rnd=2),      # G3 round 2, live: 3 humans
        rs(NOW - 400, [False, True, True, True], training_excluded=True),
        json.dumps({"t": NOW - 300, "room": "ROOM", "round": 1, "e": "play", "seat": 0}),
        "not json",
    ]
    offsets = {"G1": None, "G2": 0, "G3": len(lines[0]) + 1}
    conn = _store(data)
    users = [  # (google_sub, apple_sub, created_at)
        ("g1", None, NOW - 40 * DAY),
        ("g2", None, NOW - 10 * DAY),
        (None, "a1", NOW - 3 * DAY),
        ("g3", None, NOW - 3600),
        ("g4", None, NOW - 9 * DAY),            # signed up, never played
    ]
    for g, a, created in users:
        conn.execute("INSERT INTO users(google_sub, apple_sub, email, created_at, last_login_at)"
                     " VALUES (?, ?, 'x@example.com', ?, ?)", (g, a, created, created))
    for gid, started, last in (("G1", NOW - 20 * DAY, 3), ("G2", NOW - 2 * DAY, 2),
                               ("G3", NOW - 3600, 4)):
        conn.execute("INSERT INTO games(id, room_code, log_file, log_offset, started_at, last_round)"
                     " VALUES (?, 'ROOM', 'ROOM.jsonl', ?, ?, ?)", (gid, offsets[gid], started, last))
    for gid, uid, seat, frm, to in (("G1", 1, 0, 1, None), ("G2", 2, 0, 1, None),
                                    ("G2", 3, 2, 2, None), ("G3", 2, 0, 1, 2), ("G3", 4, 1, 1, None)):
        conn.execute("INSERT INTO game_players(game_id, user_id, seat, from_round, to_round)"
                     " VALUES (?, ?, ?, ?, ?)", (gid, uid, seat, frm, to))
    # G2 round 1: one human; G3 round 1: two accounts at one table; G3 round 2 abandoned.
    _rating(conn, "G2", 1, 2, NOW - 2 * DAY)
    _rating(conn, "G3", 1, 2, NOW - 3000, partner_bot=1, opponents_bots=1)
    _rating(conn, "G3", 1, 4, NOW - 3000, partner_bot=1, opponents_bots=1)
    _rating(conn, "G3", 2, 2, NOW - 2000, abandoned=1)
    conn.commit()
    conn.close()

    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "ROOM.jsonl").write_text("\n".join(lines) + "\n")
    os.utime(logs / "ROOM.jsonl", (NOW - 60, NOW - 60))
    (logs / "SMOKE.jsonl").write_text(rs(NOW - 500, [True, True, True, True]) + "\n")
    os.utime(logs / "SMOKE.jsonl", (NOW - 60, NOW - 60))
    (logs / "OLD.jsonl").write_text(rs(NOW - 3000, [False, True, True, True]) + "\n")
    os.utime(logs / "OLD.jsonl", (NOW - 40 * DAY, NOW - 40 * DAY))  # outside the scan
    (data / "support_messages.jsonl").write_text(
        json.dumps({"ts": NOW - DAY, "email": "a@b.c", "message": "hi"}) + "\n"
        + json.dumps({"ts": NOW - 9 * DAY, "message": "old"}) + "\n")
    return data, logs


def test_collect_counts_and_shape(world):
    data, logs = world
    out = query.collect(data / "accounts.sqlite3", logs, data, NOW, TODAY, [TODAY])

    a = out["accounts"]
    assert (a["total"], a["google"], a["apple"]) == (5, 4, 1)
    assert (a["new_24h"], a["new_7d"]) == (1, 2)
    assert (a["with_rated_round"], a["with_saved_game"]) == (2, 4)
    assert len(a["signups_per_day"]) == 30 and sum(a["signups_per_day"]) == 4
    assert a["signups_per_day"][-1] == 1

    today, week, month = (out["windows"][k] for k in ("today", "7d", "30d"))
    assert (today["rated_rounds"], today["rated_rounds_2plus_humans"], today["abandoned_rounds"]) == (2, 1, 1)
    assert week["rated_rounds"] == 3
    assert today["signed_in_players"] == 2 and week["signed_in_players"] == 3
    assert month["signed_in_players"] == 4
    assert (today["saved_games_created"], week["saved_games_created"]) == (1, 2)
    assert today["games_per_player"] == 1.0
    assert today["rated_rounds_per_player"] == 1.5

    assert today["log_rounds"] == 2 and today["bot_only_rounds"] == 1
    assert today["rounds_by_roster_seats"] == {"1": 0, "2": 1, "3": 1, "4": 0}
    # G3 round 1: seats 0 and 1 linked; round 2: seats 0, 1 linked, seat 2 a guest.
    assert today["roster_seat_rounds"] == 5
    assert today["signed_in_roster_seat_rounds"] == 4
    assert today["unknown_roster_seat_rounds"] == 0
    assert today["guest_roster_seat_rounds_est"] == 1
    # G2 round 1 adds seat 0, linked to account 2.
    assert (week["roster_seat_rounds"], week["signed_in_roster_seat_rounds"],
            week["unknown_roster_seat_rounds"], week["guest_roster_seat_rounds_est"]) == (6, 5, 0, 1)
    assert week["log_rounds"] == 3 and week["share_2plus_roster_seats"] == round(2 / 3, 3)

    logs_out = out["logs"]
    assert logs_out["live_tables_by_roster_seats"] == {"0": 1, "1": 0, "2": 0, "3": 1, "4": 0}
    assert logs_out["last_round_start"] == NOW - 500

    # d1: accounts 1-3 and 5 (account 4 is an hour old); 5 never played.
    assert out["returns"]["d1"] == {"cohort": 4, "returned": 3, "rate": 0.75}
    # d7: accounts 1, 2 and 5; 1 played 20 days and 2 eight days after sign-up.
    assert out["returns"]["d7"] == {"cohort": 3, "returned": 2, "rate": round(2 / 3, 3)}
    assert out["support_7d"] == 1 and out["reports_7d"] == 0


def test_output_carries_counts_only(world):
    data, logs = world
    out = query.collect(data / "accounts.sqlite3", logs, data, NOW, TODAY, [TODAY])
    collector.check_schema(out)
    text = json.dumps(out)
    for secret in ("example.com", "a@b.c", "ROOM", "p0", "g1", "a1", "hi"):
        assert f'"{secret}' not in text and secret + '"' not in text
    for bad in ({"accounts": {"alice@example.com": 1}}, {"alice@example.com": 1},
                {"accounts": {"total": "x@example.com"}}, {"support_7d": True},
                {"accounts": {"signups_per_day": [1, "x"]}}):
        with pytest.raises(collector.LeakError) as exc:
            collector.check_schema(bad)
        assert str(exc.value) == "schema_violation"


def test_query_leaves_the_database_file_unchanged(world):
    data, logs = world
    db = data / "accounts.sqlite3"
    digest = hashlib.sha256(db.read_bytes()).hexdigest()
    before = {p.name for p in data.iterdir()}
    query.collect(db, logs, data, NOW, TODAY, [TODAY])
    assert hashlib.sha256(db.read_bytes()).hexdigest() == digest
    # The server keeps these WAL side files itself; nothing else may appear.
    assert {p.name for p in data.iterdir()} - before <= {db.name + "-wal", db.name + "-shm"}


def test_query_reads_rows_committed_to_a_live_wal(world):
    data, logs = world
    db = data / "accounts.sqlite3"
    writer = sqlite3.connect(db, isolation_level=None)
    try:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("INSERT INTO users(google_sub, email, created_at, last_login_at)"
                       " VALUES ('g9', 'y@example.com', ?, ?)", (NOW - 60, NOW - 60))
        assert Path(f"{db}-wal").stat().st_size > 0      # committed, not checkpointed
        immutable = sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True)
        try:
            assert immutable.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 5
        finally:
            immutable.close()
        out = query.collect(db, logs, data, NOW, TODAY, [TODAY])
        assert out["accounts"]["total"] == 6
        assert out["accounts"]["new_24h"] == 2
    finally:
        writer.close()


def test_guest_estimate_attributes_each_round_by_its_own_time(tmp_path):
    """A signed-in game that starts before midnight and plays its only round
    after it: today has one human seat-round, and it is signed in."""
    data, logs = tmp_path / "data", tmp_path / "logs"
    logs.mkdir()
    conn = _store(data)
    conn.execute("INSERT INTO users(google_sub, email, created_at, last_login_at)"
                 " VALUES ('g1', 'x@example.com', ?, ?)", (NOW - 9 * DAY, NOW - 9 * DAY))
    conn.execute("INSERT INTO games(id, room_code, log_file, log_offset, started_at, last_round)"
                 " VALUES ('G1', 'ROOM', 'ROOM.jsonl', 0, ?, 1)", (TODAY - 60,))
    conn.execute("INSERT INTO game_players(game_id, user_id, seat, from_round, to_round)"
                 " VALUES ('G1', 1, 0, 1, NULL)")
    conn.commit()
    conn.close()
    (logs / "ROOM.jsonl").write_text(_round_start(TODAY + 60, [False, True, True, True]) + "\n")
    os.utime(logs / "ROOM.jsonl", (NOW - 60, NOW - 60))
    today = query.collect(data / "accounts.sqlite3", logs, data, NOW, TODAY, [TODAY])["windows"]["today"]
    assert today["roster_seat_rounds"] == 1
    assert today["signed_in_roster_seat_rounds"] == 1
    assert today["guest_roster_seat_rounds_est"] == 0


def _one_game_world(tmp_path, last_round, link_to, rounds):
    """One account at seat 0 of game G1; ``rounds`` is a list of
    ``(t, round, bots)`` round_start records in ROOM.jsonl."""
    data, logs = tmp_path / "data", tmp_path / "logs"
    logs.mkdir()
    conn = _store(data)
    conn.execute("INSERT INTO users(google_sub, email, created_at, last_login_at)"
                 " VALUES ('g1', 'x@example.com', ?, ?)", (NOW - 9 * DAY, NOW - 9 * DAY))
    conn.execute("INSERT INTO games(id, room_code, log_file, log_offset, started_at, last_round)"
                 " VALUES ('G1', 'ROOM', 'ROOM.jsonl', 0, ?, ?)", (rounds[0][0], last_round))
    conn.execute("INSERT INTO game_players(game_id, user_id, seat, from_round, to_round)"
                 " VALUES ('G1', 1, 0, 1, ?)", (link_to,))
    conn.commit()
    conn.close()
    (logs / "ROOM.jsonl").write_text("".join(_round_start(t, bots, rnd=r) + "\n"
                                             for t, r, bots in rounds))
    os.utime(logs / "ROOM.jsonl", (NOW - 60, NOW - 60))
    return query.collect(data / "accounts.sqlite3", logs, data, NOW, TODAY, [TODAY])["windows"]["today"]


def test_open_link_covers_rounds_the_database_has_not_recorded(tmp_path):
    """Round 2 is in the log but ``games.last_round`` is still 1: the open
    link covers seat 0 (signed in), and seat 1, with no link, is unknown
    rather than a guest because the database may not have caught up."""
    today = _one_game_world(tmp_path, last_round=1, link_to=None, rounds=[
        (NOW - 3000, 1, [False, False, True, True]),
        (NOW - 1500, 2, [False, False, True, True]),
    ])
    assert today["roster_seat_rounds"] == 4
    assert today["signed_in_roster_seat_rounds"] == 2
    # Round 1 seat 1: recorded game, no link, old enough -> guest. Round 2 seat 1: unknown.
    assert today["unknown_roster_seat_rounds"] == 1
    assert today["guest_roster_seat_rounds_est"] == 1


def test_recent_unlinked_round_is_unknown_and_a_closed_link_ends(tmp_path):
    """A closed link stops at its ``to_round``; an uncovered seat in a round
    newer than the attribution lag is unknown, not a guest."""
    today = _one_game_world(tmp_path, last_round=3, link_to=1, rounds=[
        (NOW - 3000, 1, [False, True, True, True]),
        (NOW - 2000, 2, [False, True, True, True]),
        (NOW - 30, 3, [False, True, True, True]),
    ])
    assert today["signed_in_roster_seat_rounds"] == 1
    assert today["unknown_roster_seat_rounds"] == 1
    assert today["guest_roster_seat_rounds_est"] == 1


SECRET = "alice@example.com"


@pytest.fixture
def collector_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(collector, "fetch_health",
                        lambda: {"ok": True, "rooms": 1, "bot": "mc", "fast": True, "activity": {}})
    return home


def _fake_fly(monkeypatch, stdout, stderr="", rc=0):
    def run(args, **kw):
        return subprocess.CompletedProcess(args, rc, stdout=stdout, stderr=stderr)
    monkeypatch.setattr(collector.subprocess, "run", run)


def _stored_text(home):
    return "\n".join(p.read_text() for p in home.rglob("*") if p.is_file())


def test_collector_stores_a_valid_query_output(world, collector_home, monkeypatch):
    data, logs = world
    out = query.collect(data / "accounts.sqlite3", logs, data, NOW, TODAY, [TODAY])
    _fake_fly(monkeypatch, "noise\nOPS_JSON " + json.dumps(out) + "\n")
    assert collector.collect(collector_home) == 0
    latest = json.loads((collector_home / "latest.json").read_text())
    assert latest["errors"] == [] and latest["db"] == out


@pytest.mark.parametrize("stdout,stderr,rc,code", [
    ("OPS_JSON " + json.dumps({"accounts": {"total": 3, SECRET: 1}}), "", 0, "schema_violation"),
    ("OPS_JSON " + json.dumps({SECRET: {"n": 1}}), "", 0, "schema_violation"),
    ("OPS_JSON " + json.dumps({SECRET: "secret"}), "", 0, "schema_violation"),
    ("OPS_JSON " + json.dumps({"accounts": {"total": SECRET}}), "", 0, "schema_violation"),
    ("OPS_JSON {" + SECRET, "", 0, "query_bad_json"),
    ("", f"Error: no route for {SECRET} token=s3cr3t", 1, "query_failed"),
    (f"traceback mentioning {SECRET}", "", 0, "query_failed"),
])
def test_collector_never_stores_rejected_keys_or_error_text(
        collector_home, monkeypatch, capsys, stdout, stderr, rc, code):
    _fake_fly(monkeypatch, stdout, stderr, rc)
    assert collector.collect(collector_home) == 1
    latest = json.loads((collector_home / "latest.json").read_text())
    assert latest["errors"] == [code] and "db" not in latest
    printed = capsys.readouterr()
    for text in (_stored_text(collector_home), printed.out, printed.err):
        assert SECRET not in text and "s3cr3t" not in text


def _report(age_h, room="AB12", reason="spam", reported="x", reporter="y", rnd=1):
    """One stored record as the server writes it (a guest target has no account)."""
    return {"ts": NOW - age_h * 3600, "room": room, "round": rnd, "reason": reason,
            "reported": {"seat": 1, "name": reported, "guest": True},
            "reporter": {"seat": 0, "name": reporter, "account_id": 7}}


def _reports(tmp_path, records):
    """``records`` through the real query, checked by the collector's schema."""
    path = tmp_path / "player_reports.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    rep = query.player_reports(path, NOW)
    collector.check_schema({"reports": rep})
    return rep


def _id_at(rep, room):
    return next(r["id"] for r in rep["latest"] if r["room"] == room)


def test_only_unhandled_reports_turn_the_state_amber_or_red(tmp_path):
    rep = _reports(tmp_path, [_report(30, "OLD1"), _report(14, "MID1"), _report(2, "NEW1")])
    assert collector.reports_state(rep, NOW)["state"] == "red"
    handled = {_id_at(rep, "OLD1"): NOW}
    st = collector.reports_state(rep, NOW, handled)
    assert st["state"] == "amber" and "1 handled" in st["reason"]
    handled[_id_at(rep, "MID1")] = NOW
    assert collector.reports_state(rep, NOW, handled)["state"] == "green"
    # an id from an older scheme or a mangled one matches nothing and is harmless
    handled.update({"0123456789abcdef": NOW, "not-an-id": NOW, 5: NOW})
    assert collector.reports_state(rep, NOW, handled)["state"] == "green"


def test_an_unhandled_report_beyond_the_newest_rows_keeps_the_state_red(tmp_path, collector_home):
    serve = _load("serve")
    records = [_report(30, "OLD1")] + [_report(i / 3600, f"NEW{i}") for i in range(20)]
    rep = _reports(tmp_path, records)
    assert len(rep["latest"]) == query.REPORT_LIMIT and rep["n_7d"] == 21
    assert "OLD1" not in {r["room"] for r in rep["latest"]}
    assert collector.reports_state(rep, NOW)["state"] == "red"
    # the dashboard lists it first, and marking it clears the state
    (collector_home / "latest.json").write_text(json.dumps({"collected_at": NOW,
                                                            "db": {"reports": rep}}))
    snap = json.loads(serve.with_handled((collector_home / "latest.json").read_bytes(),
                                         collector_home))
    assert snap["reports_state"]["state"] == "red"
    older = snap["db"]["reports"]["older"]
    assert [r["t"] for r in older] == [round(NOW - 30 * 3600, 1)] and "watch" not in snap["db"]["reports"]
    serve.mark_handled(collector_home, older[0]["id"], True)
    snap = json.loads(serve.with_handled((collector_home / "latest.json").read_bytes(),
                                         collector_home))
    assert snap["reports_state"]["state"] == "green" and snap["db"]["reports"]["older"] == []


def test_reports_left_out_of_the_watch_list_turn_the_state_red(tmp_path, monkeypatch):
    monkeypatch.setattr(query, "WATCH_MAX", 3)
    rep = _reports(tmp_path, [_report(i / 3600) for i in range(5)])
    assert len(rep["watch"]) == 3 and rep["watch_omitted"] == 2
    handled = {r["id"]: NOW for r in rep["watch"]}
    st = collector.reports_state(rep, NOW, handled)
    assert st["state"] == "red" and "2 older reports not checked" in st["reason"]


def test_near_simultaneous_reports_have_distinct_ids(tmp_path):
    first, second = _report(30), _report(30, reason="cheating")
    first["ts"] += 0.011
    second["ts"] += 0.022
    duplicate = dict(first)
    rep = _reports(tmp_path, [first, second, duplicate])
    ids = [r["id"] for r in rep["latest"]]
    assert len(set(ids)) == 3
    assert {r["t"] for r in rep["latest"]} == {round(first["ts"], 1)}
    st = collector.reports_state(rep, NOW, {ids[0]: NOW})
    assert st["state"] == "red" and st["reason"].startswith("2 unhandled")
    # ids are 16 hex digits, carry no name, and match the watch list
    assert all(collector.is_report_id(i) for i in ids)
    assert {r["id"] for r in rep["watch"]} == set(ids)


def test_report_ids_are_stable_across_runs(tmp_path):
    records = [_report(30), _report(2, "NEW1"), _report(2, "NEW1")]
    one = _reports(tmp_path, records)
    path = tmp_path / "player_reports.jsonl"
    with open(path, "a") as fh:                       # a new report arrives
        fh.write(json.dumps(_report(1, "NEW2")) + "\n")
    two = query.player_reports(path, NOW + 300)
    assert [r["id"] for r in two["latest"][:3]] == [r["id"] for r in one["latest"]]
    assert query.player_reports(path, NOW + 300) == two


@pytest.fixture
def dash(tmp_path):
    import threading
    from http.server import ThreadingHTTPServer
    serve = _load("serve")
    home = tmp_path / "home"
    home.mkdir()
    (home / "token").write_text("t" * 20)
    rep = _reports(tmp_path, [_report(30, "OLD1"), _report(2, "NEW1")])
    (home / "latest.json").write_text(json.dumps({"collected_at": NOW, "db": {"reports": rep}}))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), serve.make_handler(home, "t" * 20))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield serve, home, f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def _http(url, body=None, ctype="application/json"):
    import urllib.error
    import urllib.request
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": ctype}, method="GET" if body is None else "POST")
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, None


def test_mark_handled_writes_only_the_local_list_and_clears_the_state(dash):
    serve, home, base = dash
    code, snap = _http(f"{base}/api/latest?t={'t' * 20}")
    assert code == 200 and snap["reports_state"]["state"] == "red"
    old = snap["db"]["reports"]["latest"][0]
    assert old["handled"] is False
    latest_before = (home / "latest.json").read_bytes()
    assert _http(f"{base}/api/reports/handled?t=wrong", {"id": old["id"], "handled": True})[0] == 403
    assert _http(f"{base}/api/reports/handled?t={'t' * 20}", {"id": "../x", "handled": True})[0] == 400
    assert _http(f"{base}/api/reports/handled?t={'t' * 20}", {"id": old["id"], "handled": True},
                 ctype="text/plain")[0] == 415
    assert _http(f"{base}/api/reports/handled?t={'t' * 20}", {"id": old["id"], "handled": True})[0] == 200
    code, snap = _http(f"{base}/api/latest?t={'t' * 20}")
    assert snap["reports_state"]["state"] == "green"
    assert snap["db"]["reports"]["latest"][0]["handled"] is True
    assert (home / "latest.json").read_bytes() == latest_before
    assert list(json.loads((home / "state" / "reports_handled.json").read_text())["handled"]) == [old["id"]]
    assert _http(f"{base}/api/reports/handled?t={'t' * 20}", {"id": old["id"], "handled": False})[0] == 200
    assert json.loads((home / "state" / "reports_handled.json").read_text())["handled"] == {}


def test_mark_handled_refuses_a_non_loopback_listener(dash, monkeypatch):
    serve, home, base = dash
    monkeypatch.setattr(serve, "LOOPBACK", {"192.0.2.1"})
    rid = "0123456789abcdef"
    assert _http(f"{base}/api/reports/handled?t={'t' * 20}", {"id": rid, "handled": True})[0] == 403
    assert not (home / "state").exists()


def test_declare_split_through_room_log_and_collector(tmp_path):
    import asyncio
    import random

    from shengji.ai.heuristic import HeuristicBot
    from shengji.api import server
    from shengji.engine.game import Game

    class ValueBot(HeuristicBot):
        value_declare = True

        def decide_declare(self, rnd, seat, final=False):
            return None

    game = Game(random.Random(13))
    rnd = game.start_round()
    room = server.Room(code="HIDE", log_dir=tmp_path, game=game,
                       seats=[server.Seat(str(s), is_bot=True) for s in range(4)])
    room.bot = ValueBot()

    async def scenario():
        seat, _, _ = rnd.deal_next()
        await server._bot_declares(room, [seat])
        while rnd.phase == "deal":
            seat, _, _ = rnd.deal_next()
        # The last card already changed the round phase but still uses the deal gate.
        pending = {}
        await server._schedule_async_mid_deal_declare(room, rnd, seat, pending, set(), [False])
        await asyncio.gather(*pending.values())
        await server._bot_declares(room, [seat], final=True)

    asyncio.run(scenario())
    records = [json.loads(line) for line in (tmp_path / "HIDE.jsonl").read_text().splitlines()]
    done = [r for r in records if r.get("event") == "completed"]
    assert [r["final"] for r in done] == [False, False, True]
    assert [r["queue_seconds"] for r in done] == [
        r["elapsed_seconds"] for r in records if r.get("event") == "running"]
    speed = query.bot_speed(tmp_path, done[-1]["t"], [])
    collector.check_schema({"bot_speed": speed})
    assert "HIDE" not in json.dumps(speed)
    w = speed["windows"]["60m"]
    assert w["deal"]["n"] == 2 and w["final"]["n"] == 1
    assert w["declare"]["n"] == 3


def test_declare_tail_uses_paired_times_and_leaves_legacy_totals_intact(tmp_path):
    def row(total, wait, **extra):
        return json.dumps(dict({"e": "model_search", "event": "completed", "phase": "declare",
                                "t": NOW, "elapsed_seconds": total, "queue_seconds": wait, "final": False},
                               **extra))

    lines = [row(.15, .01)] * 98 + [row(.25, .20), row(.4, .02)]
    lines += [row(.3, .4), row(.3, None), row(.3, .05, final=0), row(.3, .05, event="running"),
              row(.7, .1, t=NOW - 4000, final=True)]
    path = tmp_path / "logs.jsonl"
    path.write_text("\n".join(lines))
    os.utime(path, (NOW, NOW))
    speed = query.bot_speed(tmp_path, NOW, [])
    collector.check_schema({"bot_speed": speed})
    w = speed["windows"]["60m"]
    assert w["declare"]["n"] == 103
    assert w["deal"] == {"n": 100, "p99_ms": 250, "queue_p99_ms": 20, "run_p99_ms": 140, "over_150ms": 2}
    assert w["final"]["n"] == 0 and speed["windows"]["24h"]["final"]["n"] == 1
    assert collector.speed_state(speed)["state"] == "green"


@pytest.mark.parametrize("overlap", [False, True])
def test_deal_cadence_through_trump_log_and_collector(tmp_path, monkeypatch, overlap):
    from shengji.api import server
    from tests.test_bot_scheduler import _paced_deal

    monkeypatch.setattr(server, "ASYNC_DEAL_DECLARES", overlap)
    gaps, _, _, room = _paced_deal(monkeypatch, {50: .3, 100: .7})
    trump, = [fields for kind, fields in room.records if kind == "trump"]
    assert trump["card_gap_seconds"] == pytest.approx(max(gaps.values()))
    assert trump["deal_seconds"] == pytest.approx(sum(gaps.values()))
    room.log_dir = tmp_path
    server.Room.log_event(room, "trump", **trump)
    now = (tmp_path / "DECL.jsonl").stat().st_mtime
    speed = query.bot_speed(tmp_path, now, [])
    collector.check_schema({"bot_speed": speed})
    assert "DECL" not in json.dumps(speed)
    assert speed["windows"]["60m"]["cadence"] == {
        "n": 1, "gap_p99_ms": 200 if overlap else 300, "span_p99_ms": 19800 if overlap else 19900}


def test_cadence_counts_one_maximum_per_complete_deal(tmp_path):
    def row(gap, **extra):
        return json.dumps({"e": "trump", "t": NOW, "card_gap_seconds": gap, "deal_seconds": 21, **extra})

    lines = [row(.2)] * 98 + [row(.4), row(1), row(2, t=NOW - 4000)]
    lines += [row(None), row(-1), row(True), row(22), row(.8, e="play"), row(.9, deal_seconds=None),
              json.dumps({"e": "trump", "t": NOW})]
    path = tmp_path / "logs.jsonl"
    path.write_text("\n".join(lines))
    os.utime(path, (NOW, NOW))
    windows = query.bot_speed(tmp_path, NOW, [])["windows"]
    assert windows["60m"]["cadence"] == {"n": 100, "gap_p99_ms": 400, "span_p99_ms": 21000}
    assert windows["24h"]["cadence"]["n"] == 101


def test_declare_coverage_through_served_bot(tmp_path):
    import asyncio
    import random

    from test_pv_value_declare import NT_CASE, NTEvaluator, RaisingEvaluator, served, state_at

    from shengji.api import server
    from shengji.engine.game import Game

    for evaluator, budget, final in [(NTEvaluator(), 60, False), (NTEvaluator(), 1e-9, False),
                                     (RaisingEvaluator(), 60, True)]:
        game = Game(random.Random(13))
        game.round, seat = state_at(*NT_CASE)
        room = server.Room(code="HIDE", log_dir=tmp_path, game=game,
                           seats=[server.Seat(str(s), is_bot=True) for s in range(4)])
        room.bot = served(evaluator, budget=budget, value_declare=True)
        asyncio.run(server._bot_declares(room, [seat], final=final))
    path = tmp_path / "HIDE.jsonl"
    speed = query.bot_speed(tmp_path, path.stat().st_mtime, [])
    collector.check_schema({"bot_speed": speed})
    assert "HIDE" not in json.dumps(speed) and "RuntimeError" not in json.dumps(speed)
    for window in speed["windows"].values():
        assert window["coverage"] == {
            "deal": {"n": 2, "complete": 1, "hard_budget": 1, "error": 0, "invalid": 0, "short": 1},
            "final": {"n": 1, "complete": 0, "hard_budget": 0, "error": 1, "invalid": 0, "short": 1},
        }


def test_declare_coverage_distinguishes_abandonment_from_short_worlds(tmp_path):
    def event(t, **fields):
        record = {"schema": "pv-value-declare-decision-v1", "final": False, "evaluated": False,
                  "fallback_reason": "hard_budget", "worlds": 8, "worlds_completed": 8}
        return json.dumps({"e": "declare_decision", "t": t, "bot": True, "record": record | fields})

    (tmp_path / "room.jsonl").write_text("\n".join([
        event(10000), event(10000, evaluated=True, fallback_reason=None, worlds_completed=7),
        event(10000, worlds_completed=True), event(10000, worlds_completed=9),
        event(10000, schema="old"), event(10000, final=1), event(10001), event(6000),
    ]))
    windows = query.bot_speed(tmp_path, 10000, [])["windows"]
    assert windows["60m"]["coverage"]["deal"] == {
        "n": 4, "complete": 0, "hard_budget": 1, "error": 0, "invalid": 3, "short": 1}
    assert windows["24h"]["coverage"]["deal"]["hard_budget"] == 2


@pytest.mark.parametrize("second_card", [False, True])
def test_rejected_async_call_keeps_timing_but_not_decision(tmp_path, monkeypatch, second_card):
    import asyncio
    import random

    from test_pv_value_declare import NT_CASE, NTEvaluator, served, state_at

    from shengji.api import server
    from shengji.engine.game import Game

    game = Game(random.Random(13))
    game.round, seat = state_at(*NT_CASE)
    room = server.Room(code="CALL", log_dir=tmp_path, game=game,
                       seats=[server.Seat(str(s), is_bot=True) for s in range(4)])
    room.bot = served(NTEvaluator(), budget=60, value_declare=True)
    decide = type(room.bot).decide_declare
    answers = []

    def answer(bot, rnd, seat, final=False):
        cards = decide(bot, rnd, seat, final=final)
        answers.append(cards)
        return ["BJ"] if len(answers) == 1 else cards

    async def scenario():
        pending, dirty, cancelling = {}, set(), [False]
        await server._schedule_async_mid_deal_declare(room, game.round, seat, pending, dirty, cancelling)
        if second_card:
            # Queue the next card before the worker gets its first turn.
            for _ in range(4):
                next_seat, _, _ = game.round.deal_next()
            assert next_seat == seat
            await server._schedule_async_mid_deal_declare(room, game.round, seat, pending, dirty, cancelling)
        await server._drain_async_declares(pending, dirty, cancelling, cancel=False)

    monkeypatch.setattr(type(room.bot), "decide_declare", answer)
    asyncio.run(scenario())
    path = tmp_path / "CALL.jsonl"
    speed = query.bot_speed(tmp_path, path.stat().st_mtime, [])
    collector.check_schema({"bot_speed": speed})
    window = speed["windows"]["60m"]
    assert window["deal"]["n"] == len(answers) == 1 + int(second_card)
    assert window["coverage"]["deal"]["n"] == int(second_card)
    if second_card:
        assert game.round.declaration["cards"] == answers[1]
        events = [json.loads(line) for line in path.read_text().splitlines()]
        decision, = [event["record"] for event in events if event["e"] == "declare_decision"]
        assert decision["cards_dealt"] == NT_CASE[1] + 4
