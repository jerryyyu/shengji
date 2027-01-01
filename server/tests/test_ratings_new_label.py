"""The leaderboard's "new" label (``provisional``): fewer than
``ratings.PROVISIONAL_ROUNDS`` finished online rounds, ranked and casual alike,
counted once per round in ``users.online_rounds`` (``accounts.write_round_finish``)."""
from __future__ import annotations

import time
from contextlib import closing
from types import SimpleNamespace

from tests.test_accounts import _claims, _game, accounts_on, keypair  # noqa: F401
from tests.test_ratings import Table, env  # noqa: F401
from tests.test_server_ws import client  # noqa: F401


def _casual_room(code, uid):
    """A casual table's round ends as ``accounts.round_finish`` reads them."""
    seat = SimpleNamespace(user_id=uid, is_bot=False, away=False, connected=True)
    return SimpleNamespace(code=code, preview_id="c0ffee", game=SimpleNamespace(round_no=0), seats=[seat])


def _finish_casual(store, room, n):
    from shengji.api import accounts

    for _ in range(n):
        room.game.round_no += 1
        store.record_round_finish(accounts.round_finish(room))


def _new(store, uid, other):
    """The "new" label of ``uid`` on its own leaderboard row, its ``me`` row,
    its row as ``other`` sees it, and Me (``stats``); all four must agree."""
    from shengji.api import ratings

    own = ratings.leaderboard(store, "all", uid)
    seen = ratings.leaderboard(store, "all", other)
    labels = {next(r["provisional"] for r in own["players"] if r["you"]), own["me"]["provisional"],
              next(r["provisional"] for r in seen["players"] if r["name"] == "Mixed"),
              ratings.stats(store, uid)["provisional"]}
    assert len(labels) == 1, labels
    return labels.pop()


def _players(request):
    srv, store, _ = request.getfixturevalue("env")
    uid = store.upsert_user(_claims(sub="mixed", email="m@example.com", name="Mixed"))["id"]
    other = store.upsert_user(_claims(sub="other", email="o@example.com", name="Other"))["id"]
    return srv, store, uid, other


def _ranked(srv, uid, other, rounds):
    """``rounds`` ranked rounds ``uid`` and ``other`` play out together."""
    table = Table(srv, [uid, "bot", other, "bot"])
    for _ in range(rounds):
        table.play_round(banker=0)
    return table


def test_mixed_rounds_graduate_at_twenty_and_ratings_are_untouched(request):
    from shengji.api import ratings

    srv, store, uid, other = _players(request)
    _ranked(srv, uid, other, 4)
    rating = store.user(uid)["rating"]
    _finish_casual(store, _casual_room("CAS1", uid), 15)
    assert store.user(uid)["online_rounds"] == 19 and _new(store, uid, other) is True
    _finish_casual(store, _casual_room("CAS2", uid), 1)
    assert store.user(uid)["online_rounds"] == 20 and _new(store, uid, other) is False
    row = next(r for r in ratings.leaderboard(store, "all", uid)["players"] if r["you"])
    assert (store.user(uid)["rating"], store.user(uid)["rated_rounds"], row["rounds"]) == (rating, 4, 4)


def test_a_round_finished_twice_counts_once(request, monkeypatch):
    from shengji.api import accounts

    srv, store, uid, other = _players(request)
    seen = []
    real = accounts.round_finish
    monkeypatch.setattr(accounts, "round_finish", lambda room, now=None: seen.append(real(room, now)) or seen[-1])
    _ranked(srv, uid, other, 1)
    assert store.user(uid)["online_rounds"] == 1
    store.record_round_finish(seen[-1])            # the saved-game writer's copy of the same finish
    room = _casual_room("CAS1", uid)
    _finish_casual(store, room, 1)
    store.record_round_finish(accounts.round_finish(room))
    assert store.user(uid)["online_rounds"] == 2


def test_an_unfinished_twentieth_round_does_not_graduate(request):
    srv, store, uid, other = _players(request)
    _finish_casual(store, _casual_room("CAS1", uid), 15)
    table = _ranked(srv, uid, other, 4)
    # the twentieth round starts: the saved-game link already counts it
    store.link_seat(_game("g20"), uid, 0, 1)
    store.record_round_start("g20", 20)
    assert store.look_progress(uid)["rounds"] == 20
    table.start_round(banker=0)
    assert store.user(uid)["online_rounds"] == 19 and _new(store, uid, other) is True
    table.finish()
    assert store.user(uid)["online_rounds"] == 20 and _new(store, uid, other) is False


def test_purging_old_saved_games_keeps_the_count(request):
    from shengji.api import accounts

    srv, store, uid, other = _players(request)
    _ranked(srv, uid, other, 1)
    old = int(time.time()) - accounts.GAMES_RETENTION_SECONDS - 86400
    store.link_seat(_game("old", started_at=old), uid, 0, 1)
    store.record_round_start("old", 19)
    _finish_casual(store, _casual_room("OLD", uid), 19)
    assert _new(store, uid, other) is False and store.look_progress(uid)["rounds"] == 19
    assert store.purge_games() == 1 and store.look_progress(uid)["rounds"] == 1
    assert store.user(uid)["online_rounds"] == 20 and _new(store, uid, other) is False


def _to_v14(store):
    """Take ``store`` back to schema 14 (no counter yet) and reopen it."""
    with closing(store._open()) as conn:
        conn.execute("UPDATE users SET online_rounds = 0")
        conn.execute("DROP TABLE round_credits")
        conn.execute("ALTER TABLE users DROP COLUMN board")
        conn.execute("UPDATE schema_version SET version = 14")
    for p in store.path.parent.glob("*.bak"):
        p.unlink()
    return type(store)(store.path)


def test_the_migration_counts_only_proven_finishes(request):
    """19 rated rounds played out, then a twentieth left mid-round whose seat
    link already reached round 20: the account migrates at 19 and stays new.
    A play day with no rated round played out counts one round."""
    accounts = request.getfixturevalue("accounts_on")
    srv, store, uid, other = _players(request)
    table = _ranked(srv, uid, other, 19)
    table.start_round(banker=0)
    store.link_seat(_game("g20"), uid, 0, 1)
    store.record_round_start("g20", 20)
    with closing(store._open()) as conn:
        conn.execute("""INSERT INTO rating_events(game_id, round_no, user_id, created_at, team, banker_team, won,
                            levels, abandoned, expected, actual, k, rating_before, rating_after, delta)
                        VALUES ('left', 20, ?, ?, 0, 0, 0, -1, 1, 0.5, 0, 40, 1000, 985, -15)""",
                     (uid, int(time.time())))
        conn.execute("UPDATE users SET rated_rounds = 20 WHERE id = ?", (uid,))
        today = accounts.et_day(time.time())
        conn.executemany("INSERT INTO play_days(user_id, day) VALUES (?, ?)",
                         [(other, today - 3), (other, today - 5)])
    assert store.rounds_played(uid) == 20
    migrated = _to_v14(store)
    for opened in (migrated, type(store)(store.path)):     # a second open changes nothing
        assert opened.schema_version() == len(accounts.SCHEMA)
        assert (opened.user(uid)["online_rounds"], opened.user(other)["online_rounds"]) == (19, 21)
    assert _new(migrated, uid, other) is True


def test_a_merge_counts_a_round_both_accounts_were_credited_for_once(request):
    accounts = request.getfixturevalue("accounts_on")
    _, store, uid, other = _players(request)
    _finish_casual(store, _casual_room("DEV", uid), 9)
    _finish_casual(store, _casual_room("TGT", other), 9)
    shared = _casual_room("BOTH", uid)
    shared.seats.append(SimpleNamespace(user_id=other, is_bot=False, away=False, connected=True))
    _finish_casual(store, shared, 1)
    assert (store.user(uid)["online_rounds"], store.user(other)["online_rounds"]) == (10, 10)
    with closing(store._open()) as conn:
        conn.execute("BEGIN IMMEDIATE")
        accounts.Store._merge_device(conn, uid, other)
        conn.execute("COMMIT")
    assert store.user(other)["online_rounds"] == 19
    shared.seats = [shared.seats[1]]
    store.record_round_finish(accounts.round_finish(shared))
    assert store.user(other)["online_rounds"] == 19   # the shared credit still blocks a repeat
    from shengji.api import ratings

    assert ratings.stats(store, other)["provisional"] is True
