"""Rebuild one policy-fallback position from a room log for paired pricing.

The consumer receives the pre-play round, the public refusal ledger, and both
legal submitted moves. Budget failures before the policy pass retain a null
policy move. Replaying the actual play on a copy verifies its engine resolution
without changing the state the two moves will be priced on.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import dataclass
import json

from dev.s171 import census
from shengji.ai.refusal import RefusalLedger
from shengji.engine.cards import make_deck
from shengji.engine.round import Round, actual_play_after
from shengji.harvest.legal import is_legal
from shengji.rl.replay_log import group_rounds, rebuild_round
from shengji.train.pv_search_policy import FALLBACK_SCHEMA

CARD_CODES = frozenset(make_deck())


@dataclass(frozen=True)
class FallbackPosition:
    round: Round
    refusals: RefusalLedger
    heuristic_anchor: tuple[str, ...]
    policy_top: tuple[str, ...] | None
    committed: tuple[str, ...]
    reason: str


def _cards(event, key):
    cards = event.get(key)
    if not isinstance(cards, list) or not cards or not all(isinstance(c, str) and c in CARD_CODES for c in cards):
        raise ValueError(f"invalid {key} card list")
    return tuple(cards)


def _submitted(event):
    if "attempted_cards" in event:
        return _cards(event, "attempted_cards")
    return _cards(event, "cards")


def _commit(root, event):
    seat = event.get("seat")
    if type(seat) is not int or seat != root.turn:
        raise ValueError("logged play is off turn")
    requested, committed = _submitted(event), _cards(event, "cards")
    refused = "attempted_cards" in event
    if (refused != (event.get("engine_resolution") == "failed_throw_forced")
            or (refused and len(requested) <= len(committed))):
        raise ValueError("logged throw resolution differs from the submitted and committed moves")
    previous = root.last_trick
    root.play(seat, list(requested))
    if sorted(actual_play_after(root, seat, previous)) != sorted(committed):
        raise ValueError("logged play does not reproduce committed cards")
    return committed


def _setup_root(events, first_play):
    setup = events[:events.index(first_play)]
    setup_kinds = ("round_start", "trump", "bury")
    if (any(sum(e["e"] == kind for e in setup) != 1 for kind in setup_kinds)
            or any(e["e"] in (*setup_kinds, "declare") for e in events[len(setup):])):
        raise ValueError("expected an unambiguous logged round setup before play")
    start = next(e for e in setup if e["e"] == "round_start")
    if sorted(_cards(start, "deck")) != sorted(make_deck()):
        raise ValueError("round deck is not a complete Shengji deck")
    root = rebuild_round(setup)
    bury = next(e for e in setup if e["e"] == "bury")
    if bury.get("seat") != root.banker:
        raise ValueError("logged bury is not by the banker")
    return root


def _fallback_pair(root, event, expected_policy):
    record = event.get("decision")
    if (root.phase != "play" or root.trick is None or event.get("bot") is not True
            or type(event.get("seat")) is not int or event["seat"] != root.turn
            or not isinstance(record, dict) or record.get("schema") != FALLBACK_SCHEMA or record.get("work_complete") is not False
            or record.get("policy") != expected_policy
            or record.get("reason") not in ("budget", "search-error")):
        raise ValueError("expected a logged fallback from the pinned policy")
    submitted = _submitted(event)
    if any(sorted(_cards(record, field)) != sorted(submitted) for field in ("played", "action")):
        raise ValueError("fallback receipt does not match the submitted move")
    row = census.play_row(root, root.turn, record, submitted, dd=False)
    if "heuristic_anchor" not in row:
        raise ValueError("missing the paired fallback witness")
    heuristic = tuple(sorted(_cards(record, "heuristic_anchor")))
    policy = None if row["policy_top"] is None else tuple(sorted(_cards(record, "policy_top")))
    if any(not is_legal(root, root.turn, cards) for cards in (heuristic, policy) if cards is not None):
        raise ValueError("fallback witness contains an illegal candidate")
    return heuristic, policy, row["reason"]


def replay_fallback(log, round_no, ply, *, expected_policy):
    """Return a checked pre-play state at one fallback in a post-pairing room log."""
    if not isinstance(expected_policy, str) or "pfb" not in expected_policy.split("-"):
        raise ValueError("expected an opt-in policy fallback recipe")
    events = group_rounds(str(log)).get(round_no, [])
    plays = [event for event in events if event["e"] == "play"]
    if not 0 <= ply < len(plays):
        raise ValueError("no such logged play")
    root = _setup_root(events, plays[0])
    refusals = RefusalLedger()
    for play in plays[:ply]:
        _commit(root, play)
        refusals.observe(root)

    event = plays[ply]
    heuristic, policy, reason = _fallback_pair(root, event, expected_policy)
    committed = _commit(deepcopy(root), event)
    return FallbackPosition(root, refusals, heuristic, policy, tuple(sorted(committed)), reason)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", required=True)
    parser.add_argument("--round", type=int, required=True, dest="round_no")
    parser.add_argument("--ply", type=int, required=True)
    parser.add_argument("--policy", required=True, help="exact opt-in serving recipe name")
    args = parser.parse_args(argv)
    position = replay_fallback(args.log, args.round_no, args.ply, expected_policy=args.policy)
    print(json.dumps({
        "round": args.round_no,
        "ply": args.ply,
        "seat": position.round.turn,
        "reason": position.reason,
        "heuristic_anchor": position.heuristic_anchor,
        "policy_top": position.policy_top,
        "committed": position.committed,
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
