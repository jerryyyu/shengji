"""The ladder database (``shengji.ladder.store``) and its keys
(``shengji.ladder.keys``): the schema migrates to what a fresh file holds,
only a key's hash and an address's tag are ever written, rotation revokes at
once, and no key reaches a log line or an exception."""
from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from shengji.ladder import keys, versus
from shengji.ladder.store import (DAY_SECONDS, REQ_META_DAYS, SCHEMA, ActionRow, LadderStore, NameTaken,
                                  RatingRow, RecordConflict, RoundRow, StrikeRow)

SECRET = b"s" * 32
T0 = 1_800_000_000


def _tag(ip: str) -> str:
    return keys.ip_tag(ip, SECRET)


class Clock:
    def __init__(self, t: float = T0):
        self.t = t

    def __call__(self) -> float:
        return self.t


def _store(tmp_path: Path, clock: Clock | None = None) -> LadderStore:
    return LadderStore(tmp_path / "ladder.db", clock=clock or Clock())


def _shape(path: Path) -> dict[str, object]:
    """Everything a migration decides: each object's SQL, and each table's
    columns, indexes and foreign keys."""
    conn = sqlite3.connect(path)
    try:
        objects = sorted(conn.execute("SELECT type, name, tbl_name, sql FROM sqlite_master "
                                      "WHERE name NOT LIKE 'sqlite_%'").fetchall(), key=str)
        tables = [r[1] for r in objects if r[0] == "table"]
        shape: dict[str, object] = {"objects": objects}
        for t in tables:
            shape[t] = (conn.execute(f"PRAGMA table_info({t})").fetchall(),
                        sorted(conn.execute(f"PRAGMA index_list({t})").fetchall()),
                        conn.execute(f"PRAGMA foreign_key_list({t})").fetchall())
        return shape
    finally:
        conn.close()


def _at_version(path: Path, version: int) -> None:
    """A database left at ``version`` by an older build."""
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        for step in SCHEMA[:version]:
            if callable(step):
                step(conn)
                continue
            for statement in filter(None, (s.strip() for s in step.split(";"))):
                conn.execute(statement)
        if version:
            conn.execute("INSERT INTO schema_version(version) VALUES (?)", (version,))
    finally:
        conn.close()


def _file_bytes(path: Path) -> bytes:
    return b"".join(p.read_bytes() for p in (path, Path(f"{path}-wal"), Path(f"{path}-shm")) if p.exists())


# -------------------------------------------------------------- schema
@pytest.mark.parametrize("version", range(len(SCHEMA) + 1))
def test_a_fresh_database_matches_a_migrated_one(tmp_path, version):
    fresh = tmp_path / "f" / "ladder.db"
    assert LadderStore(fresh).schema_version() == len(SCHEMA)
    migrated = tmp_path / "m" / "ladder.db"
    migrated.parent.mkdir()
    _at_version(migrated, version)
    assert LadderStore(migrated).schema_version() == len(SCHEMA)
    assert _shape(migrated) == _shape(fresh)


def test_daily_ratings_backfill_survive_pruning_and_skip_missing_days(tmp_path):
    path = tmp_path / "ladder.db"
    _at_version(path, 3)
    midnight = T0 - T0 % DAY_SECONDS
    with closing(sqlite3.connect(path)) as conn, conn:
        for i, at in enumerate((midnight - 1, midnight, midnight), start=1):
            conn.execute("INSERT INTO ladder_fits VALUES (?, ?, ?, '{}')", (i, at, i))
            conn.execute("INSERT INTO ladder_ratings VALUES (?, 'a', ?, 10, ?, 1, 1)", (i, 1000 + i, i))
    now = midnight + 2 * DAY_SECONDS
    store = LadderStore(path, clock=lambda: now)
    old = [{"at": midnight - 1, "rating": 1001.0, "rounds": 1, "provisional": True},
           {"at": midnight, "rating": 1003.0, "rounds": 3, "provisional": True}]
    assert store.rating_history("a") == old
    store.save_fit(n_rounds=42, gauge="{}", keep=1, rows=iter([
        RatingRow("a", 1042.16, 8, 42, 5, False), RatingRow("b", 990, 12, 4, 1, True)]))
    reopened = LadderStore(path)
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT id FROM ladder_fits").fetchall() == [(4,)]
    assert reopened.rating_history("a") == [*old,
        {"at": now, "rating": 1042.2, "rounds": 42, "provisional": False}]
    assert reopened.rating_history("b") == [{"at": now, "rating": 990.0, "rounds": 4, "provisional": True}]


def test_a_failed_snapshot_does_not_publish_a_partial_fit(tmp_path):
    store = _store(tmp_path)
    rows = [RatingRow("a", 1010, 8, 42, 5, False)]
    store.save_fit(n_rounds=42, gauge="{}", keep=1, rows=rows)
    before = store.latest_fit()
    points = store.rating_history("a")
    with closing(sqlite3.connect(store.path)) as conn:
        conn.execute("""CREATE TRIGGER refuse_snapshot BEFORE UPDATE ON ladder_daily
                        BEGIN SELECT RAISE(ABORT, 'snapshot refused'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="snapshot refused"):
        store.save_fit(n_rounds=43, gauge="{}", keep=1, rows=[replace(rows[0], rounds=43)])
    assert store.latest_fit() == before
    assert store.rating_history("a") == points


def test_a_lost_version_row_reruns_without_changing_anything(tmp_path):
    store = _store(tmp_path)
    bot, key = keys.register(store, name="kept", description="", reg_tag=_tag("10.0.0.1"))
    before = _shape(store.path)
    conn = sqlite3.connect(store.path, isolation_level=None)
    conn.execute("DELETE FROM schema_version")
    conn.close()
    again = LadderStore(store.path)
    assert again.schema_version() == len(SCHEMA)
    assert _shape(again.path) == before
    assert keys.lookup(again, key) == bot


# ---------------------------------------------------------------- keys
def test_a_key_has_the_prefix_and_256_random_bits():
    made = {keys.new_key() for _ in range(64)}
    assert len(made) == 64
    for key in made:
        assert key.startswith("osj_")
        assert len(key) == len("osj_") + 43


def test_only_the_hash_of_a_key_is_stored(tmp_path):
    store = _store(tmp_path)
    _, first = keys.register(store, name="hashed", description="d", reg_tag=_tag("10.0.0.1"))
    bot, second = keys.register(store, name="other", description="d", reg_tag=_tag("10.0.0.2"))
    third = keys.rotate(store, bot.id)
    raw = _file_bytes(store.path)
    for key in (first, second, third):
        secret_part = key[len(keys.KEY_PREFIX):]
        assert secret_part[:12].encode() not in raw
        assert keys.key_hash(key).encode() in raw
    assert b"osj_" not in raw
    conn = sqlite3.connect(store.path)
    stored = {r[0] for r in conn.execute("SELECT key_hash FROM ladder_keys")}
    conn.close()
    assert stored == {keys.key_hash(k) for k in (first, second, third)}


def test_rotation_revokes_the_old_key_at_once(tmp_path):
    store = _store(tmp_path)
    bot, old = keys.register(store, name="rotor", description="", reg_tag=_tag("10.0.0.1"))
    assert keys.lookup(store, old) == bot
    new = keys.rotate(store, bot.id)
    assert keys.lookup(store, old) is None
    assert keys.lookup(store, new) == bot
    newer = keys.rotate(store, bot.id)
    assert keys.lookup(store, new) is None
    assert keys.lookup(store, newer) == bot
    store.revoke_keys(bot.id)
    assert keys.lookup(store, newer) is None
    with pytest.raises(KeyError):
        keys.rotate(store, "b_000000000000")


def test_a_key_that_is_not_one_is_not_found(tmp_path):
    store = _store(tmp_path)
    keys.register(store, name="real", description="", reg_tag=_tag("10.0.0.1"))
    for junk in (None, "", "osj_", "osj_" + "A" * 43, "Bearer osj_x", "osj_\ud800", "osj_" + "é" * 5000):
        assert keys.lookup(store, junk) is None


def test_bearer_reads_only_a_bearer_ladder_key():
    key = keys.new_key()
    assert keys.bearer(f"Bearer {key}") == key
    assert keys.bearer(f"bearer  {key} ") == key
    for header in (None, "", key, f"Basic {key}", "Bearer abc", "Bearer"):
        assert keys.bearer(header) is None


def test_no_key_reaches_a_log_line_or_an_exception(tmp_path, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    store = _store(tmp_path)
    errors: list[str] = []
    bot, key = keys.register(store, name="quiet", description="", reg_tag=_tag("10.0.0.1"))
    assert keys.lookup(store, key) == bot
    rotated = keys.rotate(store, bot.id)
    for junk in (key, rotated + "x", "osj_\ud800", None):
        keys.lookup(store, junk)
    for attempt in (
        lambda: keys.register(store, name="QUIET", description="", reg_tag=_tag("10.0.0.9")),
        lambda: store.create_bot(bot_id="b_x", name="n", description="", reg_tag=rotated, key_hash="0" * 64),
        lambda: store.create_bot(bot_id="b_y", name="m", description="", reg_tag=_tag("1.1.1.1"),
                                 key_hash=rotated),
        lambda: store.rotate_key(bot.id, rotated),
        lambda: keys.rotate(store, rotated),
    ):
        with pytest.raises((ValueError, KeyError)) as info:
            attempt()
        errors.append(repr(info.value) + str(info.value))
    out = capsys.readouterr()
    text = "\n".join([caplog.text, out.out, out.err, *errors])
    assert "osj_" not in text
    assert any("registered" in r.getMessage() for r in caplog.records)


def test_a_name_is_unique_whatever_its_case(tmp_path):
    store = _store(tmp_path)
    keys.register(store, name="Alpha", description="", reg_tag=_tag("10.0.0.1"))
    with pytest.raises(NameTaken):
        keys.register(store, name="ALPHA", description="", reg_tag=_tag("10.0.0.2"))
    conn = sqlite3.connect(store.path)
    assert conn.execute("SELECT COUNT(*) FROM ladder_keys").fetchone() == (1,)
    conn.close()


# ------------------------------------------------------------- ip tags
def test_an_ip_tag_names_the_network_not_the_address():
    assert _tag("203.0.113.7") == _tag("203.0.113.200")
    assert _tag("203.0.113.7") != _tag("203.0.114.7")
    assert _tag("203.0.113.7") == _tag("::ffff:203.0.113.9")
    assert _tag("2001:db8:1:2::1") == _tag("2001:db8:1:ffff::9")
    assert _tag("2001:db8:1:2::1") != _tag("2001:db8:2:2::1")
    assert keys.ip_tag("203.0.113.7", b"other") != _tag("203.0.113.7")
    assert _tag("not an ip") == _tag("") != _tag("203.0.113.7")
    assert len(_tag("203.0.113.7")) == keys.TAG_HEX


def test_a_raw_address_is_never_stored(tmp_path):
    store = _store(tmp_path)
    ip = "198.51.100.23"
    with pytest.raises(ValueError) as info:
        store.create_bot(bot_id="b_raw", name="raw", description="", reg_tag=ip, key_hash="0" * 64)
    assert ip not in str(info.value)
    bot, _ = keys.register(store, name="tagged", description="", reg_tag=_tag(ip))
    with pytest.raises(ValueError) as info:
        store.note_request(bot.id, ip)
    assert ip not in str(info.value)
    store.note_request(bot.id, _tag(ip))
    raw = _file_bytes(store.path)
    assert ip.encode() not in raw
    assert b"198.51.100" not in raw


def test_owner_tags_are_the_registration_and_recent_requests(tmp_path):
    clock = Clock()
    store = _store(tmp_path, clock)
    bot, _ = keys.register(store, name="owner", description="", reg_tag=_tag("10.0.0.1"))
    old = T0 - (REQ_META_DAYS + 2) * DAY_SECONDS
    clock.t = old
    store.note_request(bot.id, _tag("10.0.1.1"))
    clock.t = T0
    store.note_request(bot.id, _tag("10.0.2.1"))
    store.note_request(bot.id, _tag("10.0.2.9"))
    assert store.owner_tags(bot.id) == {_tag("10.0.0.1"), _tag("10.0.2.1")}
    conn = sqlite3.connect(store.path)
    assert conn.execute("SELECT n FROM ladder_req_meta WHERE ip_tag = ?", (_tag("10.0.2.1"),)).fetchone() == (2,)
    conn.close()
    assert store.prune_req_meta() == 1
    clock.t = old
    assert store.owner_tags(bot.id) == {_tag("10.0.0.1"), _tag("10.0.2.1")}
    seen = store.bot(bot.id)
    assert seen is not None and seen.last_seen_at == T0


# ----------------------------------------------------- games and the log
def _game(store: LadderStore) -> str:
    store.ensure_house_bot(bot_id="h_random", name="Random", policy="random")
    store.create_game(game_id="g_1", seed_secret=b"\x00" * 32, config={"games_to_win": 1},
                      seats=["h_random"] * 4, engine_digest="e1")
    return "g_1"


def _row(seq: int, *, played: tuple[str, ...] | None = None, auto: int = 0) -> ActionRow:
    return ActionRow(game_id="g_1", seq=seq, round_no=1, seat=seq % 4, rev=10 + seq, kind="play",
                     cards=("S2",), played=played, auto=auto)


def test_the_action_log_takes_only_the_next_seq(tmp_path):
    store = _store(tmp_path)
    gid = _game(store)
    store.append_action(_row(0))
    store.append_action(_row(1, played=("S3",), auto=1),
                        StrikeRow(game_id=gid, bot_id="h_random", seat=1, rev=11, kind="timeout"))
    for bad in (_row(0), _row(3)):
        with pytest.raises(ValueError, match="not the next"):
            store.append_action(bad, StrikeRow(game_id=gid, bot_id="h_random", seat=bad.seat, rev=bad.rev,
                                               kind="timeout"))
    rows = store.actions(gid)
    assert [(r.seq, r.cards, r.played, r.auto) for r in rows] == [(0, ("S2",), None, 0), (1, ("S2",), ("S3",), 1)]
    assert [(s.seat, s.rev, s.kind) for s in store.strikes(gid)] == [(1, 11, "timeout")]


def test_games_rounds_and_results_round_trip(tmp_path):
    clock = Clock()
    store = _store(tmp_path, clock)
    gid = _game(store)
    assert [g.id for g in store.games_with_status("active")] == [gid]
    game = store.game(gid)
    assert game is not None and game.seats == ["h_random"] * 4 and game.config == {"games_to_win": 1}
    row = RoundRow(game_id=gid, round_no=1, banker=0, banker_declared=True, trump="H", attacker_points=40,
                   kitty_points=0, winner_team=0, level_change=1)
    store.record_round(row)
    store.record_round(row)
    assert store.rounds(gid) == [row]
    clock.t = T0 + 60
    store.finish_game(gid, status="finished", result={"winner_team": 0}, rated=True)
    done = store.game(gid)
    assert done is not None and done.status == "finished" and done.rated and done.result == {"winner_team": 0}
    assert done.ended_at == T0 + 60
    assert store.games_with_status("active") == []


def test_a_house_bot_is_created_once_with_no_key_or_tag(tmp_path):
    clock = Clock()
    store = _store(tmp_path, clock)
    a = store.ensure_house_bot(bot_id="h_random", name="Random", policy="random")
    clock.t = T0 + 5
    b = store.ensure_house_bot(bot_id="h_random", name="Random", policy="random")
    assert a == b and a.kind == "house" and a.reg_tag is None
    store.set_want_games("h_random", 3)
    store.set_status("h_random", "disabled")
    got = store.bot("h_random")
    assert got is not None and got.want_games == 3 and got.status == "disabled"


def _two_games(store: LadderStore) -> None:
    store.ensure_house_bot(bot_id="h_a", name="A", policy="random")
    store.ensure_house_bot(bot_id="h_b", name="B", policy="random")
    for gid, bots in (("g_a", ["h_a", "h_b", "h_a", "h_b"]), ("g_b", ["h_b", "h_a", "h_b", "h_a"])):
        store.create_game(game_id=gid, seed_secret=b"\x01" * 32, config={}, seats=bots, engine_digest="e1")


def _logs(store: LadderStore) -> tuple[object, ...]:
    return tuple((store.actions(g), store.strikes(g)) for g in ("g_a", "g_b"))


def test_a_strike_must_belong_to_its_action(tmp_path):
    store = _store(tmp_path)
    _two_games(store)
    act = ActionRow(game_id="g_a", seq=0, round_no=1, seat=0, rev=7, kind="pass", cards=(), auto=1)
    before = _logs(store)
    for wrong in (StrikeRow(game_id="g_b", bot_id="h_b", seat=1, rev=9, kind="timeout"),
                  StrikeRow(game_id="g_b", bot_id="h_a", seat=0, rev=7, kind="timeout"),
                  StrikeRow(game_id="g_a", bot_id="h_a", seat=2, rev=7, kind="timeout"),
                  StrikeRow(game_id="g_a", bot_id="h_a", seat=0, rev=8, kind="timeout"),
                  StrikeRow(game_id="g_a", bot_id="h_b", seat=0, rev=7, kind="timeout")):
        with pytest.raises(ValueError, match="strike does not belong"):
            store.append_action(act, wrong)
        assert _logs(store) == before
    with pytest.raises(ValueError, match="seat"):
        store.append_action(replace(act, seat=4))
    store.append_action(act, StrikeRow(game_id="g_a", bot_id="h_a", seat=0, rev=7, kind="timeout"))
    assert [(s.game_id, s.seat, s.rev) for s in store.strikes("g_a")] == [("g_a", 0, 7)]
    assert store.actions("g_b") == [] and store.strikes("g_b") == []


def test_an_ended_game_takes_no_action_and_keeps_its_facts(tmp_path):
    clock = Clock()
    store = _store(tmp_path, clock)
    _two_games(store)
    store.append_action(ActionRow(game_id="g_a", seq=0, round_no=1, seat=0, rev=1, kind="pass", cards=()))
    store.finish_game("g_a", status="finished", result={"winner_team": 0}, rated=True)
    ended = store.game("g_a")
    late = ActionRow(game_id="g_a", seq=1, round_no=1, seat=1, rev=2, kind="pass", cards=())
    with pytest.raises(RecordConflict):
        store.append_action(late)
    assert len(store.actions("g_a")) == 1
    clock.t = T0 + 99
    store.finish_game("g_a", status="finished", result={"winner_team": 0}, rated=True)
    assert store.game("g_a") == ended
    for status, result, rated in (("finished", {"winner_team": 1}, True), ("finished", {"winner_team": 0}, False),
                                  ("void", {"winner_team": 0}, True)):
        with pytest.raises(RecordConflict):
            store.finish_game("g_a", status=status, result=result, rated=rated)
        assert store.game("g_a") == ended
    with pytest.raises(ValueError):
        store.finish_game("g_b", status="active", result=None, rated=False)


def test_a_round_retry_must_match_and_an_ended_game_takes_no_new_round(tmp_path):
    store = _store(tmp_path)
    _two_games(store)
    row = RoundRow(game_id="g_a", round_no=1, banker=0, banker_declared=True, trump="H", attacker_points=40,
                   kitty_points=0, winner_team=0, level_change=1)
    store.record_round(row)
    store.record_round(row)
    with pytest.raises(RecordConflict):
        store.record_round(replace(row, winner_team=1))
    assert store.rounds("g_a") == [row]
    store.finish_game("g_a", status="finished", result=None, rated=True)
    store.record_round(row)
    with pytest.raises(RecordConflict):
        store.record_round(replace(row, round_no=2))
    assert store.rounds("g_a") == [row]


def _play(store: LadderStore, n: int, seats: list[str], winners: list[int], *, rated: bool = True,
          result: dict[str, object] | None = None) -> None:
    gid = f"g_{n:016x}"
    store.create_game(game_id=gid, seed_secret=b"x" * 32, config={}, engine_digest="e", seats=seats)
    for i, team in enumerate(winners, 1):
        store.record_round(RoundRow(game_id=gid, round_no=i, banker=0, banker_declared=True, trump="H", attacker_points=40,
                                    kitty_points=0, winner_team=team, level_change=1))
    store.finish_game(gid, status="finished", rated=rated, result=result or {"winner_team": winners[-1]})


@pytest.fixture
def met_store(tmp_path) -> LadderStore:
    store = LadderStore(tmp_path / "ladder.db", clock=lambda: 1_800_000_000.0)
    for name in ("me", "a", "b", "house"):
        store.ensure_house_bot(bot_id=name, name=name.upper(), policy="random")
    return store


def _lines(store: LadderStore, side: str) -> dict[str, tuple[int, ...]]:
    return {m["id"]: (m["games"], m["wins"], m["losses"], m["rounds"], m["rounds_won"]) for m in store.met("me", {})[side]}


def test_each_side_counts_its_own_games(met_store):
    _play(met_store, 1, ["me", "a", "b", "house"], [0, 1, 0])
    _play(met_store, 2, ["a", "me", "house", "b"], [0, 0])
    # one house bot in both opposing seats is one opponent
    _play(met_store, 3, ["me", "house", "a", "house"], [1, 0])
    assert _lines(met_store, "opponents") == {"house": (3, 2, 1, 7, 3), "a": (2, 1, 1, 5, 2)}
    assert _lines(met_store, "partners_met") == {"b": (2, 1, 1, 5, 2), "a": (1, 1, 0, 2, 1)}
    first = met_store.met("me", {"a": 1010.5})["opponents"][0]
    assert first["name"] == "HOUSE" and first["rating"] is None
    assert met_store.met("me", {"a": 1010.5})["opponents"][1]["rating"] == 1010.5


def test_games_that_say_nothing_are_left_out(met_store):
    _play(met_store, 1, ["me", "a", "b", "house"], [0], rated=False)
    _play(met_store, 2, ["me", "me", "a", "b"], [0])
    assert met_store.met("me", {"a": 1010.5}) == {
        "form": [], "opponents": [], "partners_met": [], "thinking": None}
    _play(met_store, 3, ["me", "a", "me", "b"], [0])
    assert _lines(met_store, "partners_met") == {}
    assert _lines(met_store, "opponents") == {"a": (1, 1, 0, 1, 1), "b": (1, 1, 0, 1, 1)}


def test_a_forfeited_game_adds_the_rounds_before_it_and_no_result(met_store):
    gid = "g_0000000000000001"
    met_store.create_game(game_id=gid, seed_secret=b"x" * 32, config={}, engine_digest="e", seats=["me", "a", "b", "house"])
    met_store.append_action(ActionRow(gid, 0, 3, 1, 1, "pass", (), auto=1), StrikeRow(gid, "a", 1, 1, "timeout"))
    for n in range(1, 5):
        met_store.record_round(RoundRow(gid, n, 0, True, "S", 40, 0, 0, 1))
    met_store.finish_game(gid, status="finished", rated=True, result={"forfeited": [1], "winner_team": 0, "rounds": 4})
    assert _lines(met_store, "opponents") == {"a": (1, 0, 0, 2, 2), "house": (1, 0, 0, 2, 2)}
    assert _lines(met_store, "partners_met") == {"b": (1, 0, 0, 2, 2)}


def test_the_form_lists_decided_games_with_how_strong_the_opponents_were(met_store):
    _play(met_store, 1, ["me", "a", "b", "house"], [0])
    _play(met_store, 2, ["a", "me", "a", "b"], [0])
    rated = {"a": 1000.0, "house": 1100.0}
    assert met_store.met("me", rated)["form"] == [
        {"id": "g_0000000000000001", "at": 1_800_000_000, "won": True, "opponents_rating": 1050.0},
        {"id": "g_0000000000000002", "at": 1_800_000_000, "won": False, "opponents_rating": 1000.0}]


def test_meetings_are_the_pairs_newest_games_on_either_side_however_long_ago(met_store):
    for n, seats in enumerate([["me", "a", "b", "house"], ["me", "b", "a", "house"], ["me", "a", "me", "house"]], 1):
        _play(met_store, n, seats, [0])
    for n in range(4, 5 + versus.FORM_GAMES):
        _play(met_store, n, ["me", "house", "house", "house"], [0])

    def meetings(other):
        return [(int(game["id"][2:], 16), game["partner"]) for game in met_store.met("me", {}, other)["meetings"]]

    assert meetings("a") == [(3, "ME"), (2, "A"), (1, "B")]
    assert meetings("b") == [(2, "A"), (1, "B")]
    assert len(meetings("house")) == versus.MEETINGS
    assert meetings("nobody") == []


def test_time_per_move_averages_only_the_bots_own_timed_plays(met_store):
    def played(n, seats, timed):
        gid = f"g_{n:016x}"
        met_store.create_game(game_id=gid, seed_secret=b"x" * 32, config={}, engine_digest="e", seats=seats)
        for seq, (seat, kind, ms) in enumerate(timed):
            met_store.append_action(ActionRow(gid, seq, 1, seat, seq + 1, kind, ("S3",), latency_ms=ms))
        met_store.record_round(RoundRow(gid, 1, 0, True, "S", 40, 0, 0, 1))
        met_store.finish_game(gid, status="finished", rated=True, result={"winner_team": 0, "rounds": 1})

    played(1, ["me", "a", "b", "house"], [(0, "play", 100), (0, "play", None), (0, "bury", 9000), (1, "play", 5000)])
    assert met_store.met("me", {})["thinking"] == {"mean_ms": 100, "plays": 1}
    played(2, ["a", "b", "me", "house"], [(2, "play", 300), (0, "play", 7000)])
    assert met_store.met("me", {})["thinking"] == {"mean_ms": 200, "plays": 2}
    assert met_store.met("house", {})["thinking"] is None
    for n in range(3, 3 + versus.TIMED_GAMES):
        played(n, ["me", "a", "b", "house"], [(0, "play", 40)])
    assert met_store.met("me", {})["thinking"] == {"mean_ms": 40, "plays": versus.TIMED_GAMES}


def test_the_board_counts_wins_and_the_last_finished_game(met_store):
    assert met_store.results() == {}
    _play(met_store, 1, ["me", "a", "b", "house"], [0])
    assert met_store.results()["me"] == {"wins": 1, "losses": 0, "rounds_won": 1, "rounds_lost": 0,
                                         "last_played": 1_800_000_000}
    # a game that does not count is still the last one played, and a finished game is seen at once
    _play(met_store, 2, ["me", "a", "b", "house"], [1], rated=False)
    _play(met_store, 3, ["a", "me", "b", "a"], [0])
    results = met_store.results()
    assert (results["me"]["wins"], results["me"]["losses"]) == (1, 1)
    # "a" sat on both sides of the last game, so only the first one's round is its own
    assert (results["a"]["rounds_won"], results["a"]["rounds_lost"]) == (0, 1)
    assert {bot: (line["wins"], line["losses"]) for bot, line in results.items()} == {
        bot: (met_store.record(bot)["wins"], met_store.record(bot)["losses"]) for bot in results}


def test_a_boards_reader_returns_what_it_matched_or_counted(met_store):
    """Another request may replace the kept counts between any two steps."""
    _play(met_store, 1, ["me", "a", "b", "house"], [0])
    fresh = met_store.results()

    class Raced(versus.Board):
        seen = iter(())

        @property
        def _read(self):
            return next(self.seen)

        @_read.setter
        def _read(self, _value):
            pass

    with closing(sqlite3.connect(met_store.path)) as conn:
        conn.row_factory = sqlite3.Row
        key = (1, versus.moderation.generation(conn))
        for kept, expected in ((None, fresh), ((key, {"mine": {}}), {"mine": {}})):
            board = Raced()
            board.seen = iter([kept, ((9, 9), {"theirs": {}}), ((9, 9), {"theirs": {}})])
            assert board.read(conn) == expected
            conn.rollback()
