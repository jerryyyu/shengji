"""Means-only action-listwise policy training on complete searched harvest rows.

The caller aligns the ordered records to actor-only trunk card states. The
temperature is mandatory and expressed in the harvest's PV_VALUE_UNITS.
"""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
import math

from shengji.harvest import trajectory
from shengji.harvest.common import action_key
from shengji.harvest.schema import ROLES, SCHEMA
from shengji.rl.encode import CARD_INDEX

N_CARDS = len(CARD_INDEX)
S201_TEMPERATURE = 0.025
_WORK_FAULTS = ("belief_fallback", "belief_fallback_any", "belief_fallback_all_draws",
                "history_fallback_worlds", "refusal_fallback_worlds", "history_unchecked_worlds",
                "history_unchecked_worlds_all_draws")


@dataclass(frozen=True)
class SearchPolicyExample:
    source_ref: str
    candidates: tuple[tuple[int, ...], ...]
    target: tuple[float, ...]


class IneligiblePlay(ValueError):
    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


def _require(condition, message, *, exclusion=None):
    if not condition:
        if exclusion is not None:
            raise IneligiblePlay(exclusion, message)
        raise ValueError(message)


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _cards(cards):
    _require(isinstance(cards, list) and bool(cards)
             and all(isinstance(card, str) and card in CARD_INDEX for card in cards),
             "expected a nonempty card action")
    action = action_key(cards)
    _require(max(Counter(action).values()) <= 2, "action exceeds available card copies")
    return action


def _fields(record):
    _require(record.get("schema") == SCHEMA and record.get("source") == trajectory.SOURCE
             and record.get("decision_kind") == "play" and record.get("role") in ROLES,
             "expected an actor-relative trajectory play")
    allocation, values, pref = (record.get(key) for key in ("allocation", "action_values", "preference"))
    _require(isinstance(allocation, Mapping) and allocation.get("kind") == trajectory.ALLOCATION_KIND
             and allocation.get("searched") is True and allocation.get("reason") is None,
             "expected searched work without a serving fallback")
    work = allocation.get("work")
    _require(isinstance(work, Mapping) and work.get("complete") is True
             and work.get("legal_complete") is True and record.get("legal_actions_complete") is True,
             "expected complete search work and legal enumeration")
    _require(isinstance(values, Mapping) and values.get("kind") == trajectory.ACTION_VALUES_KIND
             and values.get("units") == trajectory.PV_VALUE_UNITS
             and values.get("perspective") == "acting-team",
             "expected acting-team PV means in native signed-level units")
    _require(isinstance(pref, Mapping) and pref.get("kind") == trajectory.PREFERENCE_KIND
             and "tau" in pref and pref["tau"] is None and pref.get("refined_indices") == []
             and values.get("report") is None,
             "expected an unrefined means-only PV record", exclusion="refined_target")
    exact, belief = values.get("exact_search", {}), values.get("belief", {})
    _require(isinstance(exact, Mapping) and exact.get("exact_lead_status") != "abandoned"
             and exact.get("exact_follow_abandoned") is None and exact.get("exact_follow_error") is None
             and isinstance(belief, Mapping)
             and all(type(belief[key]) is int and belief[key] == 0 for key in _WORK_FAULTS if key in belief),
             "searched row records a search or belief fault", exclusion="search_or_belief_fault")
    return allocation, values, pref


def _check_serving(serving, actions, means, selection_worlds, played):
    _require(isinstance(serving, Mapping) and serving.get("schema") == "pv-search-decision-v1"
             and serving.get("work_complete") is True and serving.get("legal_complete") is True,
             "expected completed PV search, not a serving fallback")
    admitted, indices, selected = (serving.get(key) for key in ("admitted", "admitted_indices", "selected_index"))
    _require(isinstance(admitted, list) and tuple(_cards(action) for action in admitted) == actions
             and isinstance(indices, list) and len(indices) == len(actions)
             and all(type(index) is int and index >= 0 for index in indices)
             and len(set(indices)) == len(indices) and type(selected) is int and indices[played] == selected
             and _cards(serving.get("played")) == actions[played]
             and serving.get("value_means") == means and serving.get("worlds") == selection_worlds[0],
             "serving record and harvest ballot disagree")
    _require(serving.get("exact_lead_status") != "abandoned"
             and serving.get("exact_follow_abandoned") is None
             and serving.get("exact_follow_error") is None
             and all(type(serving[key]) is int and serving[key] == 0 for key in _WORK_FAULTS if key in serving),
             "serving record reports a search or belief fault", exclusion="search_or_belief_fault")


def search_policy_example(record, *, temperature):
    """Bind a harvest ballot to the mean-only softmax target in its native units."""
    _require(_finite(temperature) and temperature > 0, "temperature must be finite and positive")
    _require(isinstance(record, Mapping), "expected a harvest record")
    allocation, values, pref = _fields(record)
    ballot = record.get("ballot")
    _require(isinstance(ballot, list) and len(ballot) >= 2, "expected two or more priced actions")
    actions = tuple(_cards(action) for action in ballot)
    _require(len(set(actions)) == len(actions), "duplicate ballot action")
    legal = record.get("legal_actions")
    _require(isinstance(legal, list) and record.get("legal_actions_count") == len(legal)
             and set(actions) <= {_cards(action) for action in legal}, "ballot differs from the legal actions")
    width = len(actions)
    played = allocation.get("played_index")
    _require(type(played) is int and 0 <= played < width and type(pref.get("played_index")) is int
             and played == pref["played_index"] and actions[played] == _cards(record.get("action"))
             and pref.get("final") == [float(i == played) for i in range(width)],
             "selected index, final target and played action disagree")
    means, eligible, worlds = (values.get(key) for key in ("means", "eligible_indices", "worlds"))
    _require(isinstance(eligible, list) and all(type(i) is int for i in eligible)
             and eligible == list(range(width)) and isinstance(means, list) and len(means) == width
             and all(_finite(mean) for mean in means) and pref.get("means") == means
             and values.get("paired_se") == pref.get("paired_se") == [None] * width,
             "expected aligned finite means on the whole ballot without paired SE")
    selection_worlds = allocation.get("selection_worlds")
    _require(type(worlds) is int and worlds > 0 and isinstance(selection_worlds, list)
             and len(selection_worlds) == width
             and all(type(count) is int and count >= worlds for count in selection_worlds)
             and len(set(selection_worlds)) == 1 and allocation.get("report_worlds") == [0] * width
             and allocation.get("total_worlds") == sum(selection_worlds),
             "inconsistent search world counts")
    _check_serving(allocation.get("serving_decision"), actions, means, selection_worlds, played)
    ref = record.get("source_ref")
    _require(isinstance(ref, str) and bool(ref), "missing harvest source reference")
    top = float(max(means))
    weights = [math.exp((float(mean) - top) / temperature) for mean in means]
    total = math.fsum(weights)
    return SearchPolicyExample(ref, tuple(tuple(CARD_INDEX[card] for card in action) for action in actions),
                               tuple(weight / total for weight in weights))


def search_policy_loss(model, card_states, records, *, temperature):
    """Mean soft action cross-entropy; gradients reach only the unified p_head."""
    import torch

    _require(torch.is_tensor(card_states) and card_states.ndim == 3 and card_states.is_floating_point()
             and card_states.shape[:2] == (len(records), N_CARDS) and bool(len(records)),
             "expected one full actor card-state row per harvest record")
    examples = [search_policy_example(record, temperature=temperature) for record in records]
    _require(len({row.source_ref for row in examples}) == len(examples), "duplicate harvest source reference")
    logits = model.p_head(card_states.detach().float()).squeeze(-1)
    _require(logits.shape == card_states.shape[:2] and bool(torch.isfinite(logits).all()),
             "policy head must return finite per-card logits")
    losses = []
    for row_logits, example in zip(logits, examples, strict=True):
        # The serving prior scores each action by its mean card log-odds.
        # Repeated copies contribute repeatedly, and action size does not scale the score.
        action_logits = torch.stack([row_logits[list(cards)].mean() for cards in example.candidates])
        target = action_logits.new_tensor(example.target)
        losses.append(-(action_logits.log_softmax(dim=0) * target).sum())
    return torch.stack(losses).mean()
