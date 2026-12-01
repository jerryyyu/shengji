import os

import pytest

from dev.s178 import reply_inventory as inventory


def test_fixture_has_one_reply_seat_and_a_complete_root_ballot():
    root = inventory.fixture()
    assert len(root.trick.plays) == 2 and sorted(map(len, root.hands)) == [7, 7, 8, 8]
    from shengji.harvest.legal import enumerate_legal

    legal = enumerate_legal(root, root.turn, cap=4000)
    assert legal.complete and len(legal.actions) == 5


def test_r55_fifth_reply_swap_reaches_the_live_consumer():
    from shengji.engine import fast

    if not fast.is_active():
        pytest.skip("R55 uses the compiled engine")
    paths = os.environ.get("S171_PACKAGE_DIRS")
    if not paths:
        if os.environ.get("SHENGJI_REQUIRE_PV_PACKAGE") == "1":
            pytest.fail("SHENGJI_REQUIRE_PV_PACKAGE=1 but S171_PACKAGE_DIRS is unset")
        pytest.skip("set S171_PACKAGE_DIRS to the R55 package directories")
    census = inventory.census
    side = census.Side(census.served_env(paths.split(os.pathsep), overrides=("teacher-unbudgeted",)))
    root = inventory.fixture()
    report = inventory.measure_root(side, root, census.seat_seed(inventory.FIXTURE_SEED, root.turn))
    replies = report["replies"]
    assert report["unified_package"] == "e2951d35"
    assert report["worlds"] == 64 and len(report["admitted"]) == 5
    assert replies["total"] == replies["nonforced"] == replies["rank_five_available"] == 320
    assert replies["unique_heuristic_additions"] == 16
    assert replies["distinct_replacements"] == 2
    assert replies["heuristic_additions_chosen"] == 3
    assert replies["replies_changed"] == 1
    assert replies["evaluated_per_arm"] == 1296
    assert report["root"]["changed"] is False
    assert report["root"]["dd"]["legal"] == report["root_legal"] == 5
    assert report["root"]["dd"]["served_regret"] == report["root"]["dd"]["swap_regret"] == 0
