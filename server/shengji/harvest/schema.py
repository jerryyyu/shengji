"""``shengji-decision-record-v1``: one JSONL line per decision afterstate.

Spec fields (harvest_spec.md, ledger 29871a60 / 7a799e1c)
----------------------------------------------------------
schema, source, source_ref, policy, round_seed / deck, setup, plays_prefix,
seat, ply, trick, role, legal_actions, ballot, allocation, action_values,
action, outcome, hidden_hands, record_sha256.

Fields this implementation adds (all documented here, none silently)
--------------------------------------------------------------------
decision_kind         "play" (default) or "bury" — bury decisions are a
                      separate record kind (spec: human extractor).
legal_actions_complete  false when the exhaustive set was capped or when the
                      source stored only a ballot (spec note on legal_actions).
legal_actions_count   exact size of the exhaustive legal set (or null when it
                      could not be counted — see legal.py).
production_ballot     the production ``MCBot._candidates`` ballot when the
                      source recorded it beside a wider search ballot
                      (Luna ``production_prior``, PT1 ``production_ballot``).
authority             governance labels carried from the source, never
                      adjudicated (spec: "carried, not adjudicated").
state_private         true when the record's deck lives only in the private
                      split (Luna trajectories carry no deck; the synthetic
                      deal order derived from the hidden hands is hidden-hand
                      data and stays in ``*.private.jsonl``).
public_record_sha256  private-split rows only: hash of the public projection,
                      linking the private row to its public twin.
engine_play           only when the engine recorded different cards than the
                      submitted ``action`` (a failed lead throw is forced to
                      its lowest beatable component); ``plays_prefix`` of the
                      following records carries the engine's cards.
exploration           self-play generator (``trajectory``) records only:
                      ``{"rate": r, "added": [actions], "pool_count": n}``
                      when the root exploration draw fired for this decision
                      (``added`` are the legal actions appended to the search
                      ballot, drawn uniformly over the FULL exhaustive legal
                      set minus the ballot -- ``pool_count`` is that set's
                      exact size, null when it was uncountable and the draw
                      was skipped), ``null`` when the draw did not fire (every
                      decision of an ``--explore-rate 0`` run, and
                      tractor-locked leads that never reach a ballot).
                      Sources that do not explore omit the key.
widening              self-play generator records of a ``--widen`` run only:
                      ``{"variants": [names], "added": [actions]}`` -- the
                      run's candidate-set variants (``ballot_capture``) and
                      the candidates they appended to the search ballot at
                      this decision (after the policy's own list, before any
                      exploration draw; ``added`` may be empty), ``null`` for
                      a tractor-locked lead that never reached a ballot.
                      Runs without ``--widen`` (and every other source) omit
                      the key, so their bytes are unchanged.
preference            self-play generator records only: the preregistered
                      policy target, ``{"softmax": [...], "final": [...],
                      "tau", "means", "paired_se", "refined_indices",
                      "played_index"}`` -- two distributions aligned with
                      ``ballot`` (each sums to 1, zero outside the ballot):
                      ``softmax_i`` proportional to ``exp((mean_i - max mean)
                      / tau)`` over the search's own per-candidate means, and
                      ``final`` one-hot on the played action.  The
                      ``trajectory`` ``allocation`` (kind ``search-work``) is
                      the search's fixed-design work split, NOT a preference;
                      see ``trajectory.py`` for the exact definition.
provenance            luna-quality records: original config/root identity,
                      fit/validation membership, mirror, acting teacher arm,
                      and the mixed play-only continuation. These are source
                      labels, NOT historical-teacher or training eligibility.

Conventions
-----------
* ``setup`` = ``{trump_rank, banker, declarations: [{seat, cards}] in order,
  declaration: final {seat, cards, strength} | null, trump_suit, trump_is_nt,
  buried | null, passed?: [seats that passed after the last declaration —
  only PT1 records it; the PT0 public-state hash covers it]}``.
* ``plays_prefix`` is ``[{"seat": s, "cards": [...]}, ...]`` in engine order;
  card order inside a play is kept as the source recorded it (RAW).
* ``ply`` counts plays before this decision (0 = the opening lead);
  ``trick`` = ``ply // 4``.  Bury records have ``ply = trick = null``.
* ``role`` is ``banker-team`` / ``attacker-team`` for the acting seat.
* ``outcome.signed_level_utility`` is signed for the ACTING seat's
  partnership (PT0 ``signed_level_utility`` convention: +gain when the seat
  that made this decision won the round).  ``winner_team`` is seat parity.
* ``hidden_hands`` = ``{"hands_by_seat": [4 sorted hands AT THIS DECISION],
  "buried": sorted}``.
* ``record_sha256`` = sha256 of the canonical JSON (sorted keys, compact,
  ASCII) of the record minus ``record_sha256`` itself.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

from ..engine.cards import RANKS

SCHEMA = "shengji-decision-record-v1"
SOURCES = ("luna-rpc", "room-log", "highn", "pt1", "human", "trajectory", "luna-quality")
DECISION_KINDS = ("play", "bury")
ROLES = ("banker-team", "attacker-team")

#: Every field a public record may carry, in documentation order.
FIELDS = (
    "schema", "source", "source_ref", "policy", "decision_kind",
    "round_seed", "deck", "setup", "plays_prefix",
    "seat", "ply", "trick", "role",
    "legal_actions", "legal_actions_complete", "legal_actions_count",
    "ballot", "production_ballot", "allocation", "preference", "action_values",
    "action", "engine_play", "outcome", "authority", "exploration", "widening",
    "state_private", "hidden_hands", "record_sha256", "provenance",
)
PRIVATE_ONLY_FIELDS = ("hidden_hands", "public_record_sha256")
REQUIRED = (
    "schema", "source", "source_ref", "policy", "decision_kind",
    "round_seed", "deck", "setup", "plays_prefix", "seat", "ply", "trick",
    "role", "legal_actions", "legal_actions_complete", "legal_actions_count",
    "ballot", "allocation", "action_values", "action", "outcome",
    "hidden_hands", "record_sha256",
)


class SchemaError(ValueError):
    """A record does not satisfy ``shengji-decision-record-v1``."""


def canonical_json(value: Any) -> str:
    """Closed canonical encoding: sorted keys, compact separators, ASCII."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False)


def record_sha256(record: Mapping[str, Any]) -> str:
    """Canonical JSON hash of the record minus ``record_sha256``."""
    body = {k: v for k, v in record.items() if k != "record_sha256"}
    return hashlib.sha256(canonical_json(body).encode("ascii")).hexdigest()


def _require(ok: object, message: str) -> None:
    if not ok:
        raise SchemaError(message)


def _is_text(value: object) -> bool:
    return isinstance(value, str) and bool(value)


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_fraction(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1


def _is_digest(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def _is_card_list(value: object) -> bool:
    return isinstance(value, list) and bool(value) and all(map(_is_text, value))


def _is_action_list(value: object) -> bool:
    return isinstance(value, list) and all(map(_is_card_list, value))


def _is_play(value: object) -> bool:
    return isinstance(value, dict) and isinstance(value.get("seat"), int) and _is_card_list(value.get("cards"))


def _action_keys(actions: Iterable[Sequence[str]]) -> set[tuple[str, ...]]:
    return {tuple(sorted(action)) for action in actions}


def _is_bit(value: object) -> bool:
    return type(value) is int and value in (0, 1)


def _is_quality_coordinate(value: object) -> bool:
    return (isinstance(value, list) and len(value) == 3 and value[0] in RANKS
            and _is_bit(value[1]) and _is_bit(value[2]))


#: ``luna-quality`` provenance: exactly these keys, each holding its test.
_QUALITY_PROVENANCE: dict[str, Callable[[object], bool]] = {
    "config_sha256": _is_digest, "root_sha256": _is_digest,
    "coordinate": _is_quality_coordinate, "mirror": _is_bit,
    "split": lambda v: v in ("fit", "validation"),
    "model": _is_text, "effort": _is_text,
    "tools": lambda v: v == "disabled",
    "continuation": lambda v: v == "mixed-batch4-vs-compact1-play-only",
    "teacher_arm": lambda v: v in ("batch4", "compact1"),
}


def _quality_provenance_valid(value: object) -> bool:
    return (isinstance(value, dict) and set(value) == set(_QUALITY_PROVENANCE)
            and all(test(value[key]) for key, test in _QUALITY_PROVENANCE.items()))


# DERIVED from all 7,752 records of the 2026-09-06 gameplay tranches, not
# invented.  The wider set (caller/panel/row digests, wave, run_root) is admitted
# too because the collector emits them elsewhere; anything else is refused,
# so a new emitter must widen this list deliberately rather than by accident.
_PROVENANCE_DIGESTS = frozenset({"config_sha256", "caller_sha256", "panel_manifest_sha256",
                                 "root_sha256", "row_sha256"})
_PROVENANCE_INTS = frozenset({"wave", "mirror"})
_PROVENANCE_TEXTS = frozenset({"run_root", "arm", "split", "continuation", "effort", "model",
                               "teacher_arm", "tools"})
_PROVENANCE_KEYS = _PROVENANCE_DIGESTS | _PROVENANCE_INTS | _PROVENANCE_TEXTS | {"coordinate"}


def _validate_provenance(value: object) -> None:
    """``provenance`` is OPTIONAL and strictly shaped.

    It records which collector produced a row -- the config and caller hashes a
    wave-dependence analysis needs to group rows by collector wave.  It is
    admitted rather than stripped precisely because
    stripping it destroys the grouping that the gameplay readout's own
    sensitivity check depends on.  Admitted does not mean unchecked: an
    unconstrained free-form dict inside a fail-closed schema is a hole, so the
    keys and value types are pinned here and anything else is refused.
    """
    if not isinstance(value, Mapping):
        raise SchemaError("provenance must be an object")
    unknown = sorted(k for k in value if k not in _PROVENANCE_KEYS)
    _require(not unknown, f"provenance has unknown keys: {unknown}")
    for k, v in value.items():
        if k in _PROVENANCE_DIGESTS:
            _require(_is_digest(v), f"provenance.{k} must be a 64-char lowercase hex digest")
        elif k in _PROVENANCE_INTS:
            _require(_is_int(v), f"provenance.{k} must be an integer")
        elif k in _PROVENANCE_TEXTS:
            _require(v is None or isinstance(v, str), f"provenance.{k} must be a string or null")
        else:
            # ELEMENTS, not just the outer length: a bare length check would let a
            # nested dict, a nested list or bool-as-int through finalize_record and
            # on into downstream wave grouping.  The contract
            # admitted here is DELIBERATELY wider than what is observed: 1 to 4
            # elements, each a string or a non-boolean integer.  Every one of the
            # 7,752 records of the 2026-09-06 tranches happens to use exactly
            # (str, int, int) -- rank, mirror, cycle -- but pinning that exact
            # triple would refuse a legitimate future coordinate shape, so only
            # the element TYPES are constrained.  Nested containers are refused
            # because they are what would break the grouping code.
            _require(isinstance(v, list) and 1 <= len(v) <= 4,
                     "provenance.coordinate must be a list of 1 to 4 elements")
            _require(all(isinstance(e, str) or _is_int(e) for e in v),
                     "provenance.coordinate elements must be strings or "
                     "non-boolean integers, not nested containers")


def _validate_identity(record: Mapping[str, Any]) -> None:
    missing = [k for k in REQUIRED if k not in record]
    _require(not missing, f"missing fields: {missing}")
    unknown = [k for k in record if k not in FIELDS and k not in PRIVATE_ONLY_FIELDS]
    _require(not unknown, f"unknown fields: {unknown}")
    _require(record["schema"] == SCHEMA, f"schema must be {SCHEMA!r}")
    if record["source"] == "luna-quality":
        _require(_quality_provenance_valid(record.get("provenance")),
                 "luna-quality requires complete typed provenance")
    elif "provenance" in record:
        _validate_provenance(record["provenance"])
    _require(record["source"] in SOURCES, f"unknown source {record['source']!r}")
    for key in ("source_ref", "policy"):
        _require(_is_text(record[key]), f"{key} must be a non-empty string")
    _require(record["decision_kind"] in DECISION_KINDS, f"decision_kind must be one of {DECISION_KINDS}")


def _validate_deal(record: Mapping[str, Any]) -> None:
    seed, deck = record["round_seed"], record["deck"]
    _require(seed is None or _is_int(seed), "round_seed must be an int or null")
    _require(deck is None or (_is_card_list(deck) and len(deck) == 108),
             "deck must be the 108-card deal order or null")
    _require(seed is not None or deck is not None or record.get("state_private"),
             "one of round_seed/deck is required unless state_private is set")
    _require(isinstance(record["setup"], dict), "setup must be an object")
    for key in ("trump_rank", "banker", "declarations", "trump_suit", "trump_is_nt"):
        _require(key in record["setup"], f"setup.{key} missing")


def _validate_position(record: Mapping[str, Any]) -> None:
    prefix, seat, ply, trick = (record[k] for k in ("plays_prefix", "seat", "ply", "trick"))
    _require(isinstance(prefix, list) and all(map(_is_play, prefix)),
             "plays_prefix must be a list of {seat, cards}")
    _require(_is_int(seat) and 0 <= seat < 4, "seat must be an int in [0, 3]")
    if record["decision_kind"] == "play":
        _require(_is_count(ply), "ply must be a non-negative int")
        _require(_is_count(trick), "trick must be a non-negative int")
        _require(trick == ply // 4, "trick must equal ply // 4")
        _require(ply == len(prefix), "ply must equal len(plays_prefix)")
    else:
        _require(ply is None and trick is None, "bury records carry ply = trick = null")
        _require(not prefix, "bury records have an empty plays_prefix")
    _require(record["role"] in ROLES, f"role must be one of {ROLES}")


def _validate_actions(record: Mapping[str, Any]) -> None:
    legal, count = record["legal_actions"], record["legal_actions_count"]
    _require(legal is None or _is_action_list(legal), "legal_actions must be a list of card lists or null")
    _require(isinstance(record["legal_actions_complete"], bool), "legal_actions_complete must be a bool")
    _require(count is None or _is_count(count), "legal_actions_count must be a non-negative int/null")
    _require(legal is None or not record["legal_actions_complete"] or count == len(legal),
             "a complete legal set must have count == len")
    for key in ("ballot", "production_ballot"):
        value = record.get(key)
        _require(value is None or _is_action_list(value), f"{key} must be a list of card lists or null")
    for key in ("allocation", "action_values", "outcome", "hidden_hands", "authority"):
        value = record.get(key)
        _require(value is None or isinstance(value, dict), f"{key} must be an object or null")
    _require(_is_card_list(record["action"]), "action must be a non-empty card list")
    _require("engine_play" not in record or _is_card_list(record["engine_play"]),
             "engine_play must be a non-empty card list")
    _require(record["decision_kind"] != "bury" or len(record["action"]) == 8, "a bury action has exactly 8 cards")


def _is_exploration(value: object) -> bool:
    return (isinstance(value, dict) and set(value) == {"rate", "added", "pool_count"}
            and _is_fraction(value["rate"]) and _is_action_list(value["added"])
            and (value["pool_count"] is None or _is_count(value["pool_count"])))


def _is_widening(value: object) -> bool:
    return (isinstance(value, dict) and set(value) == {"variants", "added"}
            and _is_card_list(value["variants"]) and _is_action_list(value["added"]))


#: the optional blocks that add candidates to the ballot: key, shape test, shape
_ADDITIONS = (
    ("exploration", _is_exploration,
     "{rate in [0, 1], added: [card lists], pool_count: int >= 0 | null}"),
    ("widening", _is_widening, "{variants: [non-empty names], added: [card lists]}"),
)


def _validate_additions(record: Mapping[str, Any]) -> None:
    for key, shaped, shape in _ADDITIONS:
        value = record.get(key)
        if value is None:
            continue
        _require(shaped(value), f"{key} must be {shape} or null")
        _require(record["ballot"] is None or _action_keys(value["added"]) <= _action_keys(record["ballot"]),
                 f"{key}.added must be on the ballot")


def _validate_preference(record: Mapping[str, Any]) -> None:
    pref, ballot = record.get("preference"), record["ballot"]
    if pref is None:
        return
    _require(isinstance(pref, dict) and {"softmax", "final"} <= set(pref),
             "preference must carry softmax and final, or be null")
    for key in ("softmax", "final"):
        dist = pref[key]
        _require(isinstance(dist, list) and dist and all(map(_is_fraction, dist))
                 and abs(sum(dist) - 1.0) <= 1e-9
                 and (ballot is None or len(dist) == len(ballot)),
                 f"preference.{key} must be a distribution over the ballot (sum 1, aligned with ballot)")


def _validate_results(record: Mapping[str, Any]) -> None:
    legal, outcome, hidden = record["legal_actions"], record["outcome"], record["hidden_hands"]
    if legal is not None and record["decision_kind"] == "play":
        _require(tuple(sorted(record["action"])) in _action_keys(legal), "action must be a member of legal_actions")
    if outcome is not None:
        for key in ("attacker_points", "winner_team", "signed_level_utility"):
            _require(key in outcome, f"outcome.{key} missing")
    if hidden is not None:
        hands = hidden.get("hands_by_seat")
        _require(isinstance(hands, list) and len(hands) == 4 and isinstance(hidden.get("buried"), list),
                 "hidden_hands must carry hands_by_seat[4] + buried")


def validate_record(record: Mapping[str, Any]) -> None:
    """Fail closed on a malformed record (types and cross-field rules)."""
    _validate_identity(record)
    _validate_deal(record)
    _validate_position(record)
    _validate_actions(record)
    _validate_additions(record)
    _validate_preference(record)
    _validate_results(record)
    _require(record_sha256(record) == record["record_sha256"], "record_sha256 drift")


def finalize_record(fields: Mapping[str, Any]) -> dict[str, Any]:
    """Fill defaults, stamp ``record_sha256`` and validate.

    ``fields`` may omit optional keys; ``record_sha256`` is always recomputed.
    """
    record: dict[str, Any] = {
        "schema": SCHEMA,
        "decision_kind": "play",
        "round_seed": None, "deck": None,
        "legal_actions": None, "legal_actions_complete": False,
        "legal_actions_count": None,
        "ballot": None, "allocation": None, "action_values": None,
        "outcome": None, "hidden_hands": None, "authority": None,
    }
    record.update({k: v for k, v in fields.items() if k != "record_sha256"})
    for optional in ("production_ballot", "engine_play"):
        if optional in record and record[optional] is None:
            del record[optional]
    if not record.get("state_private"):
        record.pop("state_private", None)
    record["record_sha256"] = record_sha256(record)
    validate_record(record)
    return record


def public_projection(record: Mapping[str, Any],
                      private_fields: tuple[str, ...] = ()) -> dict[str, Any]:
    """The public row: ``hidden_hands`` (and any private-only field) removed.

    ``private_fields`` are set to null (the key stays, so the schema shape is
    stable; a dotted name such as ``setup.buried`` nulls a nested key) and
    ``state_private`` is stamped when a state field is withheld.
    """
    public = {k: v for k, v in record.items()
              if k not in PRIVATE_ONLY_FIELDS}
    public["hidden_hands"] = None
    for key in private_fields:
        if "." in key:
            parent, child = key.split(".", 1)
            if isinstance(public.get(parent), dict) and child in public[parent]:
                public[parent] = {**public[parent], child: None}
        elif key in public:
            public[key] = None
    if any(key in ("deck", "round_seed") for key in private_fields):
        public["state_private"] = True
    return finalize_record(public)


def split_record(record: Mapping[str, Any],
                 private_fields: tuple[str, ...] = ()) -> tuple[dict, dict | None]:
    """Return ``(public_row, private_row)``.

    ``private_row`` is None when the record carries no hidden hands.  A
    private row is the full record plus ``public_record_sha256``.
    """
    public = public_projection(record, private_fields)
    if record.get("hidden_hands") is None and not private_fields:
        return public, None
    private = dict(record)
    private["public_record_sha256"] = public["record_sha256"]
    private = finalize_record(private)
    return public, private


def encode_line(record: Mapping[str, Any]) -> str:
    """One JSONL line: canonical JSON + newline (byte-identical on re-run)."""
    return canonical_json(record) + "\n"
