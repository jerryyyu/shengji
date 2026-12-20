"""The leaderboard's "new" label (``provisional``): fewer than
``ratings.PROVISIONAL_ROUNDS`` online rounds played, ranked and casual alike."""
from __future__ import annotations

import time
from contextlib import closing

from tests.test_accounts import accounts_on, keypair  # noqa: F401
from tests.test_ratings import _seed, env  # noqa: F401
from tests.test_server_ws import client  # noqa: F401


def _casual(store, uid, rounds, gid):
    """``rounds`` unrated rounds ``uid`` sat in: a saved-game link of a casual
    game, as a room writes it."""
    with closing(store._open()) as conn:
        conn.execute("""INSERT INTO games(id, room_code, log_file, started_at, last_round)
                        VALUES (?, 'X', 'X.jsonl', 0, ?)""", (gid, rounds))
        conn.execute("INSERT INTO game_players VALUES (?, ?, 0, 1, NULL, 0)", (gid, uid))


def test_the_new_label_counts_ranked_and_casual_rounds_alike(request):
    """``provisional`` (the "new" label) is fewer than ``PROVISIONAL_ROUNDS``
    online rounds, ranked plus casual, on every row and the viewer's own;
    rating and rank order ignore the casual rounds."""
    from shengji.api import ratings

    _, store, _ = request.getfixturevalue("env")
    now = time.time()
    ids = _seed(store, now, [("regular", "Regular", 1300, 1, 1, 3600, True),
                             ("fresh", "Fresh", 1200, 3, 1, 3600, True),
                             ("viewer", "Viewer", 1100, 1, 1, 3600, True)])
    _casual(store, ids["regular"], 25, "c-regular")    # 1 ranked + 25 casual
    _casual(store, ids["fresh"], 2, "c-fresh")         # 3 ranked + 2 casual = 5
    _casual(store, ids["viewer"], 25, "c-viewer")
    for viewer in (ids["viewer"], ids["fresh"]):
        board = ratings.leaderboard(store, "all", viewer, now=now)
        rows = {r["name"]: r for r in board["players"]}
        assert [r["name"] for r in board["players"]] == ["Regular", "Fresh", "Viewer"]
        assert rows["Regular"]["provisional"] is False and rows["Regular"]["rounds"] == 1
        assert rows["Fresh"]["provisional"] is True and rows["Fresh"]["rounds"] == 3
        assert rows["Viewer"]["provisional"] is False
    me = ratings.leaderboard(store, "all", ids["viewer"], now=now)["me"]
    assert me["provisional"] is False and me["rank"] == 3 and me["rating"] == 1100
    assert ratings.leaderboard(store, "all", ids["fresh"], now=now)["me"]["provisional"] is True
    assert ratings.stats(store, ids["regular"], now=now)["provisional"] is False
    assert ratings.stats(store, ids["fresh"], now=now)["provisional"] is True
    # an opted-out viewer, whose row only they see, follows the same rule
    ratings.set_visible(store, ids["viewer"], False)
    board = ratings.leaderboard(store, "all", ids["viewer"], now=now)
    assert "Viewer" not in [r["name"] for r in board["players"]]
    assert board["me"]["provisional"] is False and board["me"]["visible"] is False
