import pytest

from dev.s178 import lead_anchor, r9wg_continuation as probe
from dev.s178.test_reply_inventory import _r55_package_paths
from shengji.ai.endgame import _clone_for_play
from shengji.ai.heuristic import HeuristicBot
from shengji.ai.refusal import RefusalLedger
from shengji.harvest.legal import enumerate_legal


def _refused_lead():
    root = lead_anchor.fixture()
    for cards in enumerate_legal(root, root.turn, cap=None).actions:
        branch = _clone_for_play(root)
        branch.play(root.turn, list(cards))
        if len(branch.trick.plays[0].cards) < len(cards):
            committed = list(branch.trick.plays[0].cards)
            bot = HeuristicBot()
            while branch.trick.plays:
                branch.play(branch.turn, bot.decide_play(branch, branch.turn))
            return root, cards, committed, branch
    pytest.fail("fixture needs a refused lead")


def test_verifier_replays_the_requested_throw_and_checks_the_leaf():
    root, cards, committed, leaf = _refused_lead()
    lead, continuation = probe._verified_branch(root, cards, leaf)
    assert lead.trick.plays[0].cards == committed
    assert continuation.history[-1] == leaf.history[-1]
    assert not root.trick.plays

    leaf.attacker_points += 5
    with pytest.raises(ValueError, match="did not reproduce the scored leaf"):
        probe._verified_branch(root, cards, leaf)


def test_price_checks_the_deadline_before_the_first_exact_position(monkeypatch):
    root, cards, _, leaf = _refused_lead()
    times = iter([0, probe.MAX_EXACT_SECONDS])
    monkeypatch.setattr(probe, "perf_counter", lambda: next(times))
    from shengji.ai import endgame_compact

    if not endgame_compact.HAVE_FAST:
        pytest.skip("exact continuation requires the compiled solver")
    cards = lead_anchor._action(cards)
    with pytest.raises(TimeoutError, match="exceeded the local deadline"):
        probe._price(root, [dict(cards=cards, exact_level=None, actual_world_value=0)], {cards: leaf})


def test_r55_finisher_leaves_feed_the_bounded_exact_solver():
    census = lead_anchor.census
    env = census.served_env(_r55_package_paths(), overrides=("teacher-unbudgeted",))
    side = census.Side(env)
    root = lead_anchor.fixture()
    _, _, record, _, _ = lead_anchor._decision(side, root, 0, False)
    ballot = tuple(map(lead_anchor._action, record["admitted"]))
    capture = probe._CaptureLeaves(side)
    values, coverage = probe.prior._actual_values(
        capture, root, ballot, RefusalLedger(), side.make(0).unified_sha256)
    assert set(capture.leaves) == set(ballot)
    assert coverage["worlds"] == 1 and coverage["root_value_rows"] == 8
    row = dict(cards=ballot[0], exact_level=None, actual_world_value=values[0])
    priced, solve = probe._price(root, [row, row], capture.leaves)
    assert priced[0] == priced[1] and len(priced[0]["trick_plays"]) == 4
    assert priced[0]["rt4_greedy_leaf"] == values[0]
    assert priced[0]["exact_forced_lead"] % 1 == priced[0]["exact_greedy_leaf"] % 1 == 0.5
    assert solve["positions"] == 2 and solve["backend"] == "compiled"
    assert 0 < solve["nodes"] < probe.MAX_EXACT_NODES
