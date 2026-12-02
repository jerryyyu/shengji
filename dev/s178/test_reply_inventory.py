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


def test_deal_inventory_keeps_zero_change_and_accounts_for_every_root(monkeypatch, tmp_path, capsys):
    import json
    import random
    import sys
    from collections import Counter

    from shengji.ai.heuristic import HeuristicBot

    class Bot(HeuristicBot):
        def __init__(self, seed):
            super().__init__()
            self.random = random.Random(seed)
            self.observed = 0
            self._leaf_greedy_deadline_at = 1.0

        def observe_public(self, rnd):
            self.observed += 1

        def decide_play(self, rnd, seat):
            # Consume the live stream. Each comparison must receive an isolated
            # pre-decision snapshot with the previous public notices.
            self.random.random()
            assert self.observed == sum(len(t.plays) for t in rnd.history) + len(rnd.trick.plays)
            cards = super().decide_play(rnd, seat)
            self.last_decision_record = dict(schema="pv-search-decision-v1", work_complete=True, admitted=[cards],
                                             worlds=64, unified={"reply_left": 0, "value_left": 0},
                                             leaf_greedy_finish_applied=True, leaf_greedy_uncached_leaves=0)
            flags = {1: {"leaf_greedy_finish_exact_skipped": True},
                     2: {"single_candidate_fast": True}, 3: {"work_complete": False}}
            self.last_decision_record.update(flags.get(len(rnd.history), {}))
            return cards

    class Side:
        env = {}

        def make(self, seed):
            return Bot(seed)

    monkeypatch.setattr(inventory, "_capture_source", lambda env: {"git_head": "a" * 40})
    baseline = inventory.census.play_deal(8, 8, Side(), instrument=False)
    compared = []

    def measure(side, root, make_bot, control):
        assert len(root.trick.plays) == 2
        bot = make_bot()
        assert bot is not make_bot()
        assert bot.random.getstate() == make_bot().random.getstate()
        assert bot.serving_budget_seconds is None and bot.leaf_greedy_deadline_ms == 0
        assert bot._leaf_greedy_deadline_at is None
        assert tuple(bot.decide_play(root, root.turn)) == control[0]
        compared.append(len(root.history))
        if len(root.history) == 4:
            raise ValueError("trace mismatch")
        return dict(root=dict(changed=False), replies=dict(distinct_replacements=0))

    monkeypatch.setattr(inventory.census, "served_env", lambda inputs: {})
    monkeypatch.setattr(inventory.census, "Side", lambda env: Side())
    monkeypatch.setattr(inventory, "_measure_root", measure)
    monkeypatch.setattr(sys, "argv", ["reply_inventory", "--inputs", str(tmp_path), "--deal-seed", "8", "--seed0", "8"])
    inventory.main()
    deck = json.loads(capsys.readouterr().out)
    assert deck["schema"] == inventory.DEAL_SCHEMA
    assert deck["moves"] == baseline["moves"]
    assert (deck["winner_team"], deck["level_change"]) == (baseline["winner_team"], baseline["level_change"])
    rows = deck["roots"]
    assert len(rows) == 4 * len({row["trick"] for row in rows})
    assert [row["ply"] for row in rows] == list(range(len(rows)))
    assert deck["coverage"] == Counter(row["status"] for row in rows)
    assert [row["status"] for row in rows if row["prior_plays"] == 2][:5] == [
        "measured", "skipped_exact", "skipped_single_candidate", "invalid", "invalid",
    ]
    assert deck["coverage"]["outside_scope"] == 3 * len({row["trick"] for row in rows})
    assert compared == [row["trick"] - 1 for row in rows if "comparison" in row or row.get("reason") == "trace mismatch"]
    assert all(row["comparison"]["root"]["changed"] is False for row in rows if row["status"] == "measured")
