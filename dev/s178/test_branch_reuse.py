import pytest

from dev.s178 import branch_reuse, lead_anchor
from dev.s178.test_reply_inventory import _r55_package_paths
from shengji.harvest.legal import enumerate_legal, resolve_lead
from shengji.train.pv_tree_search import afterstate_fast


def test_refused_throw_shares_only_the_matching_lead_in_its_world():
    root = lead_anchor.fixture()
    seat = root.turn
    for action in enumerate_legal(root, seat, cap=None).actions:
        committed, refused = resolve_lead(root, seat, action)
        if refused is not None:
            break
    else:
        raise AssertionError("fixture needs a refused throw")
    clones = [
        afterstate_fast(root, seat, root.hands, root.buried, cards)
        for cards in (action, committed, action, committed)
    ]
    assert clones[0].message and clones[1].message is None
    assert all(clone.notice is None for clone in clones)
    assert clones[0].hands == clones[1].hands
    assert clones[0].trick == clones[1].trick
    unique, expanded = branch_reuse._group_leads(clones, width=2)
    assert [id(clone) for clone in unique] == [id(clones[0]), id(clones[2])]
    assert [id(clone) for clone in expanded] == [id(clones[0])] * 2 + [id(clones[2])] * 2


@pytest.mark.parametrize("served_budgets", [False, True])
def test_r55_greedy_finish_keeps_every_request_price_and_the_selected_move(served_budgets):
    census = lead_anchor.census
    overrides = () if served_budgets else ("teacher-unbudgeted",)
    side = census.Side(census.served_env(_r55_package_paths(), overrides=overrides))
    report = branch_reuse.compare(side, lead_anchor.fixture())
    assert report["pairs"] == 1
    assert report["branches"] < report["requests"] == 512
    assert report["budget_gate"] is served_budgets
    assert report["finish_guard"] is served_budgets
    assert report["request"] and report["commit"]
