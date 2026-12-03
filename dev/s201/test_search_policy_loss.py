from collections import Counter
from copy import deepcopy
import math
from types import SimpleNamespace

import pytest

from dev.s178.lead_anchor import fixture as lead_fixture
from dev.s201.search_policy_loss import search_policy_example, search_policy_loss
from shengji.harvest import trajectory
from shengji.harvest.legal import enumerate_legal
from shengji.harvest.schema import SCHEMA
from shengji.rl.encode import CARD_INDEX
from shengji.train.unified_seq import build_unified
from shengji.train.unified_slots import _preferences


@pytest.fixture
def harvested():
    room = lead_fixture()
    seat = room.turn
    legal = enumerate_legal(room, seat)
    ballot = [["S10", "S10"], ["S10"], next(list(a) for a in legal.actions
                                            if len(a) == 1 and a[0] != "S10")]
    # Real UT PV trajectory adapter in its served-budget mode. It retains the
    # three priced means while intentionally giving the old softmax no paired SE.
    search = {
        "schema": "pv-search-decision-v1", "admitted": ballot,
        "admitted_indices": [2, 5, 8], "selected_index": 8,
        "played": ballot[2], "value_means": [-0.5, 0.0, 1.0], "worlds": 4,
        "legal_complete": True, "legal_count": legal.count, "work_complete": True,
        "belief_fallback_any": 0,
    }
    bot = SimpleNamespace(last_decision_record=search, last_ballot=ballot, last_legal=legal,
                          last_exploration=None, last_widening=None, production_probe=None,
                          WIDEN=False, _capture_served_budget=True)
    prefix = [{"seat": play.seat, "cards": list(play.cards)}
              for trick in room.history for play in trick.plays]
    return trajectory._play_fields(
        {"schema": SCHEMA, "source": trajectory.SOURCE}, "fixture", 0, 0,
        room, seat, prefix, ballot[2], bot, None, Counter(),
    )


def test_actual_harvest_has_uniform_legacy_weights_and_nonuniform_explicit_target(harvested):
    assert harvested["preference"]["softmax"] == [1 / 3] * 3
    assert harvested["action_values"]["paired_se"] == [None] * 3
    cold = search_policy_example(harvested, temperature=0.5)
    warm = search_policy_example(harvested, temperature=1.0)
    assert cold.candidates[0] == (CARD_INDEX["S10"], CARD_INDEX["S10"])
    assert cold.target == pytest.approx([math.exp(-3) / (math.exp(-3) + math.exp(-2) + 1),
                                         math.exp(-2) / (math.exp(-3) + math.exp(-2) + 1),
                                         1 / (math.exp(-3) + math.exp(-2) + 1)])
    assert 0 < cold.target[0] < cold.target[1] < cold.target[2] < 1
    assert cold.target[2] > warm.target[2]


def test_real_unified_sgd_uses_served_action_means_and_updates_only_policy(harvested):
    torch = pytest.importorskip("torch")
    torch.manual_seed(8)
    model = build_unified(dict(d=16, heads=2, enc_layers=1, xattn_layers=1, x_hidden=16)).eval()
    states = torch.randn(1, 54, 16, requires_grad=True)
    opt = torch.optim.SGD(model.parameters(), lr=0.01)
    before = {name: param.detach().clone() for name, param in model.named_parameters()}

    expected = search_policy_example(harvested, temperature=0.5)
    with torch.no_grad():
        cards = model.p_head(states).squeeze(0).squeeze(-1).numpy()
        serving = _preferences(cards, harvested["ballot"])
        assert serving[0] == serving[1]
        logp = torch.tensor(serving).log_softmax(dim=0)
        reference = -(logp * torch.tensor(expected.target, dtype=logp.dtype)).sum()
    loss = search_policy_loss(model, states, [harvested], temperature=0.5)
    assert loss.item() == pytest.approx(reference.item())
    loss.backward()
    assert states.grad is None
    assert all((param.grad is not None) == name.startswith("p_head.")
               for name, param in model.named_parameters())
    opt.step()
    changed = [name for name, param in model.named_parameters() if not torch.equal(before[name], param)]
    assert changed and all(name.startswith("p_head.") for name in changed)
    assert search_policy_loss(model, states, [harvested], temperature=0.5).item() < loss.item()
    with pytest.raises(ValueError, match="duplicate harvest source reference"):
        search_policy_loss(model, states.repeat(2, 1, 1), [harvested, harvested], temperature=0.5)


@pytest.mark.parametrize("bad", [0, -1, True, float("nan"), float("inf")])
def test_temperature_is_explicit_positive_and_finite(harvested, bad):
    with pytest.raises(ValueError, match="temperature"):
        search_policy_example(harvested, temperature=bad)
    with pytest.raises(TypeError, match="temperature"):
        search_policy_example(harvested)


@pytest.mark.parametrize(("section", "key", "value", "error"), [
    ("action_values", "units", "attacker-points", "native signed-level units"),
    ("action_values", "perspective", "banker-team", "acting-team"),
    ("action_values", "means", [-0.5, None, 1.0], "aligned finite means"),
    ("action_values", "means", [0.0, -0.5, 1.0], "aligned finite means"),
    ("action_values", "eligible_indices", [1, 0, 2], "aligned finite means"),
    ("action_values", "paired_se", [None, 0.1, None], "without paired SE"),
    ("action_values", "worlds", 5, "world counts"),
    ("action_values", "exact_search", {"exact_follow_abandoned": "deadline"}, "search or belief fault"),
    ("action_values", "belief", {"belief_fallback_any": 1}, "search or belief fault"),
    ("allocation", "searched", False, "expected searched work"),
    ("allocation", "work", {"complete": False, "legal_complete": True}, "complete search work"),
    ("allocation", "serving_decision", {"reason": "budget"}, "serving fallback"),
    ("allocation", "played_index", 0, "played action disagree"),
    ("preference", "tau", 0.1, "unrefined means-only"),
    (None, "ballot", [["S10"], ["S10"], ["S8"]], "duplicate ballot"),
    (None, "action", ["S10"], "played action disagree"),
    (None, "decision_kind", "bury", "trajectory play"),
])
def test_refuses_drift_and_faults(harvested, section, key, value, error):
    bad = deepcopy(harvested)
    (bad if section is None else bad[section])[key] = value
    with pytest.raises(ValueError, match=error):
        search_policy_example(bad, temperature=0.5)


@pytest.mark.parametrize(("key", "replacement", "error"), [
    ("schema", "pv-search-fallback-v1", "serving fallback"),
    ("work_complete", False, "serving fallback"),
    ("admitted", [["S10"], ["S10", "S10"], ["S8"]], "ballot disagree"),
    ("admitted_indices", [5, 5, 8], "ballot disagree"),
    ("selected_index", 5, "ballot disagree"),
    ("value_means", [50.0, 0.0, 1.0], "ballot disagree"),
    ("worlds", 3, "ballot disagree"),
    ("belief_fallback_any", 1, "search or belief fault"),
    ("history_unchecked_worlds_all_draws", 1, "search or belief fault"),
])
def test_refuses_nested_served_record_drift(harvested, key, replacement, error):
    serving = harvested["allocation"]["serving_decision"]
    assert serving["schema"] == "pv-search-decision-v1"
    serving[key] = replacement
    with pytest.raises(ValueError, match=error):
        search_policy_example(harvested, temperature=0.5)
