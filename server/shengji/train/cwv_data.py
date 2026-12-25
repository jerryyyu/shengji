"""The record bridge of the complete-world value (CWV) rows: a decision record rebuilt into its
complete round, the record's engine-accepted action applied, and the reached afterstate encoded
from the acting seat (``rl.value_afterstate``), with the record's per-candidate search means and
their units.  ``harvest.trajectory`` records are checked through it, and the policy prior's
extraction reads the search means on the points scale.

The target is ``signed_level_category(outcome.attacker_points, root_is_attacker)``, the 204-class
signed level; the record's ``outcome.signed_level_utility`` is the PT0 integer convention and
``pt0_level`` maps the 204-class support onto it exactly, so a row whose stored utility disagrees
with its category is refused.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from collections.abc import Mapping
from typing import Any

from ..harvest.common import action_key
from ..harvest.rebuild import RebuildError, state_for_record
from ..harvest.schema import SCHEMA
from ..rl.encode_versions import ENC_VERSION
from ..rl.value_afterstate import (
    ValueAfterstateError,
    ValueAfterstateTensors,
    apply_action,
    category_signed_level,
    signed_level_category,
)
from ..rl.value_afterstate_v2 import tensors_from_round as tensors_at
from .data import TrainDataError, cluster_key, deal_key


def pt0_level(signed_level: float) -> float:
    """The PT0 integer utility (``harvest.rebuild.signed_level_utility``) of
    a ``category_signed_level`` value: ``sign * max(1, floor(|u|))`` -- a +0.5 takeover is
    one level, +1.5 (120-159) is one level, +2.5 two, -1.5 (a 40-79
    defense) is minus one, -3.5 (zero points) minus three."""
    value = float(signed_level)
    if not math.isfinite(value) or value == 0.0:
        raise TrainDataError("PT0 level needs a finite, non-zero signed level")
    return math.copysign(max(1.0, math.floor(abs(value))), value)



@dataclass
class Row:
    tensors: ValueAfterstateTensors
    target: int
    deal_key: str
    input_sha256: str
    utility: float                 # the record's PT0 signed_level_utility
    attacker_points: float         # the outcome
    points_so_far: float           # attacker points at the DECISION state
    ply: int
    role_attacker: bool
    seat: int
    cluster: str
    source_ref: str
    record_sha256: str
    search_indices: list[int]      # ballot indices with a finite search mean
    search_means: list[float]
    successor: Any = None          # the afterstate Round (not stored)


#: ``action_values.units`` of the pv-search producer (``harvest.trajectory.PV_VALUE_UNITS``,
#: kept as a literal here because that module is heavy and imports this one's callers):
#: the acting team's EXPECTED SIGNED LEVEL on the half-integer signed-level scale.  The mcbot
#: producers (shortlist, MC-LCB, runs A..L) write no ``units`` and mean expected attacker
#: POINTS (``mcbot._score`` with ``LEVEL_OBJECTIVE = False``).
PV_VALUE_UNITS = "expected-signed-level-half-integer"
POINTS_VALUE_UNITS = "expected-attacker-points"
#: A SCALE CALIBRATION for the soft target's temperature, not an exact conversion: expected
#: signed level is not a linear function of expected points (the brackets are a step function
#: and the expectation does not commute with it), so no constant converts one into the other
#: exactly.  40 is the bracket width ``mcbot._score`` uses under LEVEL_OBJECTIVE
#: (``40.0 * (bracket + deal) + 0.2 * p``), i.e. the points scale's own "one level", and it is
#: what makes the two producers' targets comparably peaked at T=1: median top-1 0.55 on points
#: rows and 0.53 on PV rows scaled this way (12 real shards), against 0.17 unscaled.
POINTS_PER_LEVEL = 40.0
VALUE_UNITS_SCALE = {POINTS_VALUE_UNITS: 1.0, PV_VALUE_UNITS: POINTS_PER_LEVEL}


def value_units(record: Mapping[str, Any]) -> str:
    """The units of ``record["action_values"].means``: ``POINTS_VALUE_UNITS`` when the
    producer wrote none, otherwise the recorded tag.  Refuses a tag it cannot scale, so a
    new producer cannot slip half-level (or any other) values under a points temperature,
    which teaches a uniform policy target."""
    values = record.get("action_values")
    units = values.get("units") if isinstance(values, dict) else None
    if units is None:
        return POINTS_VALUE_UNITS
    if units not in VALUE_UNITS_SCALE:
        raise TrainDataError(f"unknown_value_units: {units!r}")
    return str(units)


def search_means_points(record: Mapping[str, Any]
                        ) -> tuple[list[int], list[float], str] | None:
    """``search_means`` brought to the points TEMPERATURE scale: ``(ballot indices,
    means x scale, units)`` with ``scale = VALUE_UNITS_SCALE[units]``.  A consumer with a
    points-calibrated temperature reads this; it is a calibration of spread, not a claim
    that the scaled numbers are expected points.  ``search_means`` itself is the raw record."""
    units = value_units(record)
    got = search_means(record)
    if got is None:
        return None
    indices, means = got
    scale = VALUE_UNITS_SCALE[units]
    return indices, [m * scale for m in means], units


def search_means(record: Mapping[str, Any]) -> tuple[list[int], list[float]] | None:
    """``(ballot indices, means)`` of the record's eligible search means (acting-team
    perspective, the record's own units), or None without at least two finite ones.

    ``action_values.means`` has one entry per ballot slot and ``eligible_indices`` lists
    the slots the search kept.  A slot it pruned stays out: its mean stopped at the
    prune, on fewer worlds than the survivors'."""
    values = record.get("action_values")
    ballot = record.get("ballot")
    if not isinstance(values, dict) or values.get("perspective") != "acting-team" \
            or not isinstance(ballot, list) or not ballot:
        return None
    means = values.get("means")
    eligible = values.get("eligible_indices")
    if not isinstance(means, list) or not isinstance(eligible, list) \
            or len(means) != len(ballot):
        return None
    pairs = []
    for index in eligible:
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(ballot):
            continue
        mean = means[index]
        if isinstance(mean, bool) or not isinstance(mean, (int, float)) or not math.isfinite(mean):
            continue
        pairs.append((int(index), float(mean)))
    if len(pairs) < 2:
        return None
    return [i for i, _ in pairs], [m for _, m in pairs]


def bridge_record(record: Mapping[str, Any], *, version: int = ENC_VERSION) -> Row:
    """Rebuild, apply the record's action and encode the afterstate (module
    docstring: View / Target).  Raises ``TrainDataError`` whose message
    starts with the skip reason."""
    if record.get("schema") != SCHEMA:
        raise TrainDataError(f"wrong_schema: {record.get('schema')!r}")
    if record.get("decision_kind") != "play":
        raise TrainDataError(f"not_play: {record.get('decision_kind')!r}")
    outcome = record.get("outcome")
    if not isinstance(outcome, dict) or isinstance(outcome.get("attacker_points"), bool) \
            or not isinstance(outcome.get("attacker_points"), int) \
            or outcome.get("signed_level_utility") is None:
        raise TrainDataError("no_outcome")
    seat = int(record["seat"])
    try:
        root = state_for_record(record)
    except (RebuildError, ValueError, KeyError, AssertionError, TypeError) as exc:
        raise TrainDataError(f"rebuild_failed: {type(exc).__name__}: {exc}") from exc
    if root.phase != "play" or root.turn != seat:
        raise TrainDataError(f"turn_mismatch: rebuilt turn {root.turn}, record seat {seat}")
    root_is_attacker = bool(root.is_attacker(seat))
    if record.get("role") != ("attacker-team" if root_is_attacker else "banker-team"):
        raise TrainDataError("role_drift: the record's role disagrees with the engine")
    try:
        successor, accepted = apply_action(root, seat, record["action"])
    except ValueAfterstateError as exc:
        raise TrainDataError(f"action_drift: {exc}") from exc
    recorded = record.get("engine_play", record["action"])
    if action_key(accepted) != action_key(recorded) or (
            action_key(accepted) != action_key(record["action"]) and "engine_play" not in record):
        raise TrainDataError("action_drift: the engine-accepted action differs from the record")
    tensors = tensors_at(successor, seat, version=version)
    target = signed_level_category(int(outcome["attacker_points"]), root_is_attacker)
    utility = float(outcome["signed_level_utility"])
    mapped = pt0_level(category_signed_level(target))
    if mapped != utility:
        raise TrainDataError(f"utility_mismatch: category {target} maps to PT0 {mapped} but "
                             f"the record stores {utility}")
    means = search_means(record)
    return Row(
        tensors=tensors, target=target, deal_key=deal_key(list(root.deck)),
        input_sha256=tensors.sha256(), utility=utility,
        attacker_points=float(outcome["attacker_points"]),
        points_so_far=float(root.attacker_points), ply=int(record["ply"]),
        role_attacker=root_is_attacker, seat=seat, cluster=cluster_key(record),
        source_ref=str(record["source_ref"]),
        record_sha256=str(record.get("record_sha256") or ""),
        search_indices=[] if means is None else means[0],
        search_means=[] if means is None else means[1],
        successor=successor)

