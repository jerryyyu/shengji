import os

import pytest

from dev.s178 import reply_inventory as inventory


def test_fixture_has_one_reply_seat_and_a_complete_root_ballot():
    root = inventory.fixture()
    assert len(root.trick.plays) == 2 and sorted(map(len, root.hands)) == [7, 7, 8, 8]
    from shengji.harvest.legal import enumerate_legal

    legal = enumerate_legal(root, root.turn, cap=4000)
    assert legal.complete and len(legal.actions) == 5


def _r55_package_paths():
    from shengji.engine import fast

    if not fast.is_active():
        pytest.skip("R55 uses the compiled engine")
    paths = os.environ.get("S171_PACKAGE_DIRS")
    if not paths:
        if os.environ.get("SHENGJI_REQUIRE_PV_PACKAGE") == "1":
            pytest.fail("SHENGJI_REQUIRE_PV_PACKAGE=1 but S171_PACKAGE_DIRS is unset")
        pytest.skip("set S171_PACKAGE_DIRS to the R55 package directories")
    return paths.split(os.pathsep)


def test_r55_fifth_reply_swap_reaches_the_live_consumer():
    census = inventory.census
    side = census.Side(census.served_env(_r55_package_paths(), overrides=("teacher-unbudgeted",)))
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


def test_r55_recipe_only_requests_a_current_trick_finish():
    from shengji import releases
    from shengji.train.pv_search_policy import pv_env_recipe

    recipe = pv_env_recipe(releases.load(55)["env"])
    assert recipe["leaf_greedy_finish"] is True
    assert recipe.get("tree") is None


def test_r55_current_trick_finish_leaves_next_trick_unled(monkeypatch):
    from shengji.eval import served_config
    from shengji.train import pv_tree_search as search

    census = inventory.census
    side = census.Side(census.served_env(_r55_package_paths()))
    root = inventory.fixture()
    target = len(root.history) + 1
    bot = side.make(census.seat_seed(inventory.FIXTURE_SEED, root.turn))
    assert bot.config.tree is None and not isinstance(bot, search.PVTreeMixin)
    finish = search.greedy_finish_current_trick
    counts = []

    def finish_trace(bot, clones, requested_target, *args, **kwargs):
        assert requested_target == target
        assert all(len(c.history) == target - 1 and len(c.trick.plays) == 3 for c in clones)
        stats = finish(bot, clones, requested_target, *args, **kwargs)
        assert all(c.phase == "play" and len(c.history) == target and not c.trick.plays for c in clones)
        counts.append(len(clones))
        return stats

    monkeypatch.setattr(search, "greedy_finish_current_trick", finish_trace)
    with served_config.process_env(side.env):
        cards = bot.decide_play(root, root.turn)
    record = bot.last_decision_record
    assert record["work_complete"] is True and record["leaf_greedy_finish_applied"]
    assert record["leaf_greedy_reply_plays"] == sum(counts) == 320
    assert not any(key.startswith("tree_") for key in record)
    root.play(root.turn, cards)
    assert len(root.trick.plays) == 3
