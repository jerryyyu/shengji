from copy import deepcopy
from random import Random
from types import SimpleNamespace

import numpy as np
import pytest

from dev.s178 import exact_tie_price
from dev.s178.exact_tie_price import (
    _CONTROL_FIELDS, _capture_control, price_reproduced_tie,
)
from dev.s178.lead_anchor import _DRAW_FIELDS, fixture
from shengji.ai.heuristic import HeuristicBot
from shengji.harvest.legal import enumerate_legal
from shengji.train.pv_search_policy import PVSearchBot, PVSearchConfig


class RootCardEvaluator:
    def __init__(self, root_seat, preferred):
        self.root_seat = root_seat
        self.preferred = preferred

    def score(self, leaves, seat):
        return np.array([
            float(self.preferred in next(play.cards for play in leaf.history[-1].plays
                                         if play.seat == self.root_seat))
            if seat == self.root_seat else 0.0 for leaf in leaves
        ])


@pytest.mark.parametrize("position", [0, 1])
@pytest.mark.parametrize("tied_prices", [False, True])
def test_prices_exact_tie_with_real_round_and_greedy_leaf(tied_prices, position):
    root = fixture()
    if position:
        root.play(root.turn, HeuristicBot().decide_play(root, root.turn))
    seat = root.turn
    actions = [list(action) for action in enumerate_legal(root, seat).actions if len(action) == 1][:3]
    worlds = [(deepcopy(root.hands), list(root.buried))]
    config = PVSearchConfig(checkpoint_sha256="f" * 64, leaf_greedy_finish=True)
    value = None if tied_prices else actions[1][0]
    bot = PVSearchBot(lambda positions: np.zeros((len(positions), 54)),
                      evaluator=RootCardEvaluator(seat, value),
                      version=2, config=config, checkpoint="/dev/null", seed=0)
    bot.unified_frame = object()
    record = {
        "work_complete": True,
        "leaf_greedy_finish_exact_skipped": True,
        "exact_lead_status": "complete",
        "exact_lead_tie_baseline_kept": True,
        "exact_lead_first_trick": "minimax",
        "exact_lead_worlds_completed": 1,
        "worlds": 1,
        "admitted": actions,
        "admitted_indices": [2, 4, 1],
        "selected_index": 2,
        "played": actions[0],
        "value_means": [0.5, 0.5, 0.484375],
    }
    if position:
        record.update(exact_follow_attempted=True, exact_follow_abandoned=None,
                      exact_follow_worlds=1, exact_follow_scores=record["value_means"],
                      value_means=[0, 1, 2])
    committed = tuple(actions[0])
    record.update(dict.fromkeys((*_DRAW_FIELDS, *_CONTROL_FIELDS), None) | record)
    record.update(belief_seed=91, policy_log_odds_admitted=[0.0] * 3,
                  policy_log_odds_listing=[0.0] * 5)
    sampler_rng = Random(7)

    def draw(state, acting_seat):
        assert sampler_rng.getrandbits(63) == record["belief_seed"]
        assert state is root and acting_seat == seat
        return worlds, 1

    control = SimpleNamespace(_worlds=draw, sampler=SimpleNamespace(rng=sampler_rng))

    def decide(state, acting_seat):
        control._worlds(state, acting_seat)
        control.last_decision_record = deepcopy(record)
        return actions[0]

    control.decide_play = decide
    captured = _capture_control(control, root, (record, (), committed))
    assert captured == worlds and captured is not worlds
    result = price_reproduced_tie(bot, root, record, captured)
    assert result["exact_tied_slots"] == (0, 1)
    assert result["selected_slot"] == (0 if tied_prices else 1)
    assert result["root_value_rows"] == 2
    assert result["reply_plays"] == 2 * (3 - position)
    assert result["control_committed"] == tuple(actions[0])
    assert result["alternative_committed"] == tuple(actions[result["selected_slot"]])
    assert len(root.trick.plays) == position
    assert root.hands == worlds[0][0]
    with pytest.raises(ValueError, match="overrides the incumbent"):
        price_reproduced_tie(bot, root, {**record, "played": actions[1]}, worlds)
    with pytest.raises(ValueError, match="incumbent in a multiple-action exact maximum"):
        price_reproduced_tie(bot, root, {**record, "selected_index": 1}, worlds)


@pytest.mark.parametrize(("nonterminal", "reply", "same_control", "error"), [
    (0, 0, True, None),
    (1, 0, True, "uncovered nonterminal value or reply"),
    (0, 1, True, "uncovered nonterminal value or reply"),
    (0, 0, False, "did not preserve the committed control"),
])
def test_logged_pricing_allows_exact_terminal_values(
    monkeypatch, nonterminal, reply, same_control, error,
):
    root = fixture()
    manifest = exact_tie_price.releases.load(exact_tie_price.census.RELEASE)
    sha = manifest["packages"][manifest["stages"]["lead"]["value"]]["sha256"]
    committed = ("D2",)
    control = SimpleNamespace(unified_sha256=sha)
    price = SimpleNamespace(
        unified_sha256=sha, unified_frame=None, unified_value_served=2,
        unified_value_other=nonterminal, unified_reply_served=reply,
    )
    bots = iter((control, price))
    side = SimpleNamespace(make=lambda seed: next(bots), env={})
    historical = ({"unified": {"package": sha[:8]}}, (), committed)
    monkeypatch.setattr(exact_tie_price, "_capture_control", lambda *args: [])
    measured = {"control_committed": committed if same_control else ("C2",)}
    monkeypatch.setattr(exact_tie_price, "price_reproduced_tie", lambda *args: measured)

    if error:
        with pytest.raises(ValueError, match=error):
            exact_tie_price.measure_logged_tie(side, root, historical)
    else:
        assert exact_tie_price.measure_logged_tie(side, root, historical) == measured
    assert price.unified_frame is None
