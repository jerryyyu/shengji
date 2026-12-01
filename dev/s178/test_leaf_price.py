import pytest

from dev.s178 import leaf_price, lead_anchor, reply_inventory
from dev.s178.test_reply_inventory import _r55_package_paths
from shengji.ai.heuristic import HeuristicBot


@pytest.fixture(scope="module")
def r55_side():
    env = leaf_price.census.served_env(_r55_package_paths(), overrides=("teacher-unbudgeted",))
    return leaf_price.census.Side(env)


def _measure(side, root, seed, **kwargs):
    report = leaf_price.measure_root(side, root, leaf_price.census.seat_seed(seed, root.turn), **kwargs)
    assert report["g3_calls"] == report["value_left"] == 0
    assert report["model_ids"]["value"] == "e2951d35"
    assert report["worlds"] == 64
    return report


def test_terminal_fixture_reaches_round_end_on_its_legal_follow():
    root = leaf_price.terminal_fixture()
    assert len(root.trick.plays) == 3
    seat = root.turn
    root.play(seat, HeuristicBot().decide_play(root, seat))
    assert root.phase == "round_end"


def test_r55_proxy_reply_and_root_values_use_rt4(r55_side):
    report = _measure(r55_side, lead_anchor.fixture(), lead_anchor.FIXTURE_SEED)
    assert report["complete"] and report["cut_leaves"] == 0
    stages = report["stages"]
    assert stages["proxy"]["rt4_rows"] == 88
    assert stages["proxy"]["rt4_calls"] > 0
    assert stages["greedy_replies"]["rt4_calls"] > 0
    assert stages["greedy_replies"]["rt4_rows"] > stages["root"]["rt4_rows"] == 64 * 8
    assert stages["root"]["rt4_memo"] == stages["root"]["rt4_rows"]
    assert stages["root"]["rt4_calls"] == 0
    assert all(row["exact_rows"] == 0 for row in stages.values())


def test_r55_leaf_deadline_uses_rt4_on_the_heuristic_finish(r55_side):
    report = _measure(r55_side, reply_inventory.fixture(), reply_inventory.FIXTURE_SEED,
                      fault="leaf_deadline")
    assert report["complete"] and report["cut_leaves"] == 64 * 5
    assert report["stages"]["greedy_replies"]["rt4_rows"] == 0
    root = report["stages"]["root"]
    assert root["rt4_rows"] == root["rt4_forwarded_rows"] == report["cut_leaves"]
    assert root["rt4_calls"] > 0 and root["exact_rows"] == 0


def test_r55_hard_fallback_plays_the_heuristic_without_root_value(r55_side):
    root = reply_inventory.fixture()
    report = _measure(r55_side, root, reply_inventory.FIXTURE_SEED, fault="budget")
    assert report["complete"] is False
    assert report["played"] == HeuristicBot().decide_play(root, root.turn)
    assert report["stages"]["greedy_replies"]["rt4_rows"] == 1296
    assert report["stages"]["root"]["rt4_rows"] == report["stages"]["root"]["exact_rows"] == 0


def test_r55_terminal_values_use_exact_scoring(r55_side):
    report = _measure(r55_side, leaf_price.terminal_fixture(), reply_inventory.FIXTURE_SEED)
    assert report["complete"]
    assert report["stages"]["root"]["exact_rows"] == report["worlds"]
    assert all(row["rt4_rows"] == row["rt4_calls"] == 0 for row in report["stages"].values())


def test_g3_spy_is_reported_even_if_the_budgeted_search_catches_it(r55_side, monkeypatch):
    from shengji.ai.unified_readout_numpy import UnifiedReadoutNumpy

    root = reply_inventory.fixture()
    model = r55_side.make(0).evaluator.model
    original_rt4 = UnifiedReadoutNumpy.leaf_value_probs_fused

    def try_g3(self, *args, **kwargs):
        if "probabilities" in vars(model):
            model.probabilities()
        return original_rt4(self, *args, **kwargs)

    monkeypatch.setattr(UnifiedReadoutNumpy, "leaf_value_probs_fused", try_g3)
    with pytest.raises(ValueError, match="G3 value forward at greedy_replies"):
        _measure(r55_side, root, reply_inventory.FIXTURE_SEED, fault="budget")
