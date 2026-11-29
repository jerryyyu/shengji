from shengji.ai.endgame import ExactWorldSession, _clone_for_play
from shengji.ai.endgame_compact import level_points

from dev.s174.frontier import measure, position


def test_prefix_minimax_agrees_with_independent_reference():
    root, actions = position(4, False)
    expected = []
    for action in actions:
        child = _clone_for_play(root)
        child.play(root.turn, action)
        session = ExactWorldSession(child, max_hand_cards=4, max_nodes=1_000_000, alpha_beta=True)
        expected.append(level_points(session.solve(child).attacker_points))
    assert measure(4, False, cap=5, native_limit=2)["level_floors"] == expected


def test_full_hand_wide_follow_reaches_seven_card_solver():
    result = measure(25, True, cap=5)
    assert (result["width"], result["native_leaves"], result["level_floors"]) == (18, 2, [200, 40])
