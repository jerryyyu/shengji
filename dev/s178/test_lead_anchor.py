from pathlib import Path

import pytest

from dev.s178 import lead_anchor
from shengji.engine import fast
from shengji.eval import served_config


def test_fixture_is_a_legal_open_lead():
    root = lead_anchor.fixture()
    assert root.phase == "play"
    assert len(root.history) == lead_anchor.FIXTURE_TRICK
    assert not root.trick.plays and [len(hand) for hand in root.hands] == [8] * 4
    seat = root.turn
    root.play(seat, ["S10", "S10"])
    assert root.trick.plays[0].seat == seat


@pytest.fixture(scope="module")
def r55_side():
    if not fast.is_active():
        pytest.skip("R55 uses the compiled engine")
    vault = Path.home() / "model-vault"
    paths = [vault / name for name in ("prod-r52", "rt4-r55", "unified-winner")]
    env = lead_anchor.census.served_env(paths, overrides=("teacher-unbudgeted",))
    return lead_anchor.census.Side(env)


def test_pair_anchor_vs_policy_uses_live_admission_scoring_and_play(r55_side):
    root = lead_anchor.fixture()
    seed = lead_anchor.census.seat_seed(lead_anchor.FIXTURE_SEED, root.turn)
    report = lead_anchor.measure_root(r55_side, root, seed)
    assert report["unified_package"] == "e2951d35"
    assert report["source"] == "pair" and report["pair_replaced"] is True
    assert report["policy_top"] == ("S10",)
    assert report["worlds"] == 64 and report["k_used"] == 8
    assert report["value_evaluations_per_arm"] == 512
    shortlist = report["shortlist"]
    assert shortlist["served"][0] == ("S10", "S10")
    assert shortlist["policy"][0] == ("S10",)
    assert shortlist["order_changed"] and not shortlist["added"] and not shortlist["removed"]

    original = r55_side.make(seed)
    with served_config.process_env(r55_side.env):
        played = original.decide_play(root, root.turn)
    assert list(shortlist["served"]) == [tuple(sorted(a)) for a in original.last_decision_record["admitted"]]
    decision = report["decision"]
    assert decision["served"] == decision["policy"] == tuple(sorted(played))
    assert decision["served_committed"] == decision["policy_committed"] == tuple(sorted(played))
    assert not decision["requested_changed"] and not decision["committed_changed"]
    assert decision["dd"]["legal"] == 36
    assert decision["dd"]["served_regret"] == decision["dd"]["swap_regret"] == 2.0


def test_a_different_world_order_refuses_the_pair(r55_side, monkeypatch):
    decide = lead_anchor._decision

    def drift(side, root, seed, replace_pair):
        played, committed, record, draws, admission = decide(side, root, seed, replace_pair)
        if replace_pair:
            worlds, attempts = draws[0]
            draws[0] = (worlds[::-1], attempts)
        return played, committed, record, draws, admission

    monkeypatch.setattr(lead_anchor, "_decision", drift)
    root = lead_anchor.fixture()
    with pytest.raises(ValueError, match="paired worlds or admission inputs differ"):
        lead_anchor.measure_root(r55_side, root, lead_anchor.census.seat_seed(2, root.turn))
