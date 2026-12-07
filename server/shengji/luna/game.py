"""Exact-world production ballots and round snapshot helpers.

The ballot bots expose the production search policy's candidate sets for
ballot capture, and the snapshot helpers round-trip a play-phase
:class:`Round` through a plain JSON-shaped dict for probes and tests.
"""

from __future__ import annotations

import math
from collections.abc import Mapping

from ..ai.registry import REGISTRY
from ..engine.cards import Ordering, RANKS
from ..engine.combos import decompose
from ..engine.round import Round, Trick, TrickPlay


PRODUCTION_POLICY = "mc-s0-report-lcb"


class PrivilegedTeacherLunaSelfPlayError(ValueError):
    """A snapshot, terminal score or exact-world request is malformed."""



def signed_level_utility(attacker_points: int, *, banker_seat: int,
                         perspective_seat: int) -> int:
    """Convert final attacker points to signed one-round level utility.

    This matches ``Game.finish_round`` plus the evaluation convention that
    an exact 80-point attacker takeover is worth one level even though the
    raw ``(points - 80) // 40`` expression is zero at 80.  Positive values
    mean the perspective seat's partnership won the round.
    """
    if isinstance(attacker_points, bool) or not isinstance(attacker_points, int) \
            or attacker_points < 0:
        raise PrivilegedTeacherLunaSelfPlayError("attacker points drift")
    for value in (banker_seat, perspective_seat):
        if isinstance(value, bool) or not isinstance(value, int) \
                or not 0 <= value < 4:
            raise PrivilegedTeacherLunaSelfPlayError("seat identity drift")
    perspective_is_attacker = perspective_seat % 2 != banker_seat % 2
    if attacker_points >= 80:
        attacker_won = True
        gain = max(1, (attacker_points - 80) // 40)
    else:
        attacker_won = False
        gain = 3 if attacker_points == 0 else (2 if attacker_points < 40 else 1)
    return gain if perspective_is_attacker == attacker_won else -gain


# The production search policy owns the legal ballot and the exact-world
# rollouts; the roots are dealt, declared, and buried by it as well.
_Production = REGISTRY[PRODUCTION_POLICY]


class TrueWorldProductionBot(_Production):
    """Use the exact current world while preserving production search logic."""

    def _sample_hands(self, rnd: Round, seat: int, memory):
        if getattr(rnd, "_ptfull_true_world", False) is not True:
            raise PrivilegedTeacherLunaSelfPlayError(
                "true-world bot requires marked privileged round")
        self.sample_attempts += 1
        self.accepted_worlds += 1
        return ({other: list(rnd.hands[other])
                 for other in range(4) if other != seat},
                list(rnd.buried))


class ProductionBallotBot(TrueWorldProductionBot):
    """One exact-world evaluation per production candidate."""

    N_DETERMINIZATIONS = 1
    REQUIRE_EXACT_WORK = True
    EXTRA_SELECTION_WORK = 0
    CONFIDENCE_OVERRIDE = False
    ADAPTIVE_ALLOCATION = False
    RANDOM_ALLOCATION = False
    REPORT_FOLD_WORLDS = 0
    REPORT_RULE = "none"
    REPORT_MIN_GAIN = 0.0
    MARGIN = 0.0
    LEVEL_OBJECTIVE = True
    POINT_SHY_EPS = 0.0
    EXACT_ENDGAME = False

    def _score(self, attacker_pts: float) -> float:
        """Exact signed one-round level utility from the attacker side."""
        if (isinstance(attacker_pts, bool)
                or not isinstance(attacker_pts, (int, float))
                or not math.isfinite(attacker_pts)
                or attacker_pts < 0):
            raise PrivilegedTeacherLunaSelfPlayError("terminal score drift")
        if isinstance(attacker_pts, float) and not attacker_pts.is_integer():
            raise PrivilegedTeacherLunaSelfPlayError("terminal score drift")
        points = int(attacker_pts)
        if points >= 80:
            return float(max(1, (points - 80) // 40))
        return float(-(3 if points == 0 else 2 if points < 40 else 1))


class WideHeuristicBallotBot(ProductionBallotBot):
    """One exact world, expanded bounded ballot, current continuation."""

    TRACTOR_LOCK = False
    RETAIN_ALL_LEAD_PAIRS = True
    V3_LEAD_SINGLES = True
    V3_LEAD_RANDOM = False
    RISKY_THROWS = True
    TRUMP_BALLOT = True
    LEAD_MAX_CANDIDATES = 64
    FOLLOW_MAX_CANDIDATES = 64


def _production_ballot(rnd: Round, seat: int) -> set[tuple[str, ...]]:
    """The exact set of actions the production policy would consider."""
    probe = _Production(seed=0)
    if probe.TRACTOR_LOCK and not rnd.trick.plays:
        pick = probe.canonical_lead(rnd, seat)
        dec = decompose(pick, rnd.ordering)
        if len(dec.components) == 1 and dec.components[0].pair_len >= 2:
            return {tuple(sorted(pick))}
    return {tuple(sorted(action)) for action in probe._candidates(rnd, seat)}



def _validate_snapshot(snapshot: object) -> None:
    if type(snapshot) is not dict:
        raise PrivilegedTeacherLunaSelfPlayError("trajectory snapshot type drift")
    if snapshot.get("terminal_redacted") is True:
        if set(snapshot) != {"phase", "terminal_redacted"} \
                or snapshot.get("phase") != "round_end":
            raise PrivilegedTeacherLunaSelfPlayError(
                "trajectory terminal redaction drift")
        return
    required = {"phase", "turn", "hands_by_seat", "hidden_burial", "banker",
                "trump_rank", "trump_suit", "trump_is_nt", "attacker_points",
                "kitty_bonus", "declaration", "passed", "last_trick_winner",
                "history", "current_trick", "last_trick"}
    if set(snapshot) != required:
        raise PrivilegedTeacherLunaSelfPlayError("trajectory snapshot schema drift")
    if (snapshot["phase"] != "play"
            or (snapshot["turn"] is not None and
                (isinstance(snapshot["turn"], bool)
                 or not isinstance(snapshot["turn"], int)
                 or snapshot["turn"] not in range(4)))
            or snapshot["turn"] is None
            or isinstance(snapshot["banker"], bool)
            or snapshot["banker"] not in range(4)
            or type(snapshot["trump_rank"]) is not str
            or snapshot["trump_rank"] not in RANKS
            or (snapshot["trump_suit"] is not None
                and (type(snapshot["trump_suit"]) is not str
                     or snapshot["trump_suit"] not in ("S", "H", "C", "D")))
            or type(snapshot["trump_is_nt"]) is not bool
            or (snapshot["trump_is_nt"] and snapshot["trump_suit"] is not None)
            or (not snapshot["trump_is_nt"] and snapshot["trump_suit"] is None)
            or type(snapshot["hands_by_seat"]) is not list
            or len(snapshot["hands_by_seat"]) != 4
            or any(type(hand) is not list or
                   any(type(card) is not str for card in hand)
                   for hand in snapshot["hands_by_seat"])
            or type(snapshot["hidden_burial"]) is not list
            or any(type(card) is not str for card in snapshot["hidden_burial"])
            or type(snapshot["history"]) is not list
            or type(snapshot["current_trick"]) not in (dict, type(None))
            or type(snapshot["last_trick"]) not in (dict, type(None))
            or (snapshot["last_trick_winner"] is not None
                and (isinstance(snapshot["last_trick_winner"], bool)
                     or snapshot["last_trick_winner"] not in range(4)))
            or type(snapshot["passed"]) is not list
            or any(isinstance(seat, bool) or not isinstance(seat, int)
                   or seat not in range(4) for seat in snapshot["passed"])
            or isinstance(snapshot["attacker_points"], bool)
            or not isinstance(snapshot["attacker_points"], int)
            or snapshot["attacker_points"] < 0
            or isinstance(snapshot["kitty_bonus"], bool)
            or not isinstance(snapshot["kitty_bonus"], int)
            or snapshot["kitty_bonus"] < 0):
        raise PrivilegedTeacherLunaSelfPlayError("trajectory snapshot type drift")
    if snapshot["declaration"] is not None:
        declaration = snapshot["declaration"]
        if (type(declaration) is not dict
                or set(declaration) != {"seat", "cards", "strength"}
                or isinstance(declaration["seat"], bool)
                or declaration["seat"] not in range(4)
                or type(declaration["cards"]) is not list
                or any(type(card) is not str for card in declaration["cards"])
                or isinstance(declaration["strength"], bool)
                or not isinstance(declaration["strength"], int)):
            raise PrivilegedTeacherLunaSelfPlayError("trajectory declaration drift")

    def trick(value: object, label: str) -> None:
        if value is None:
            return
        if type(value) is not dict or set(value) != {"leader", "plays", "winner", "points"}:
            raise PrivilegedTeacherLunaSelfPlayError(f"trajectory {label} drift")
        if (isinstance(value["leader"], bool) or value["leader"] not in range(4)
                or (value["winner"] is not None
                    and (isinstance(value["winner"], bool)
                         or value["winner"] not in range(4)))
                or isinstance(value["points"], bool) or not isinstance(value["points"], int)
                or value["points"] < 0
                or type(value["plays"]) is not list):
            raise PrivilegedTeacherLunaSelfPlayError(f"trajectory {label} drift")
        seats = []
        for play in value["plays"]:
            if (type(play) is not dict or set(play) != {"seat", "cards"}
                    or isinstance(play["seat"], bool) or play["seat"] not in range(4)
                    or type(play["cards"]) is not list or not play["cards"]
                    or any(type(card) is not str for card in play["cards"])):
                raise PrivilegedTeacherLunaSelfPlayError(f"trajectory {label} play drift")
            seats.append(play["seat"])
        if len(seats) != len(set(seats)):
            raise PrivilegedTeacherLunaSelfPlayError(f"trajectory {label} seat drift")
        if label.startswith("history[") and len(seats) != 4:
            raise PrivilegedTeacherLunaSelfPlayError(f"trajectory {label} incomplete")
        if label.startswith("history[") and value["winner"] is None:
            raise PrivilegedTeacherLunaSelfPlayError(f"trajectory {label} winner drift")
        if label == "current trick" and len(seats) >= 4:
            raise PrivilegedTeacherLunaSelfPlayError(f"trajectory {label} incomplete")
        if label == "current trick" and value["winner"] is not None:
            raise PrivilegedTeacherLunaSelfPlayError(f"trajectory {label} winner drift")
        if label == "last trick" and len(seats) != 4:
            raise PrivilegedTeacherLunaSelfPlayError(f"trajectory {label} incomplete")
        if label == "last trick" and value["winner"] is None:
            raise PrivilegedTeacherLunaSelfPlayError(f"trajectory {label} winner drift")
    for index, value in enumerate(snapshot["history"]):
        trick(value, f"history[{index}]")
    trick(snapshot["current_trick"], "current trick")
    trick(snapshot["last_trick"], "last trick")
    if (snapshot["current_trick"] is not None
            and len(snapshot["current_trick"]["plays"]) >= 4):
        raise PrivilegedTeacherLunaSelfPlayError("trajectory current trick complete")
    if snapshot["history"]:
        if snapshot["last_trick"] != snapshot["history"][-1]:
            raise PrivilegedTeacherLunaSelfPlayError("trajectory last trick mismatch")
        if (snapshot["last_trick_winner"] is not None
                and snapshot["last_trick_winner"] != snapshot["last_trick"]["winner"]):
            raise PrivilegedTeacherLunaSelfPlayError("trajectory winner mismatch")
    elif snapshot["last_trick"] is not None or snapshot["last_trick_winner"] is not None:
        raise PrivilegedTeacherLunaSelfPlayError("trajectory last trick presence drift")


def _trick_from_snapshot(value: Mapping[str, object]) -> Trick:
    return Trick(leader=value["leader"],
                 plays=[TrickPlay(seat=play["seat"], cards=list(play["cards"]))
                        for play in value["plays"]],
                 winner=value["winner"], points=value["points"])


def _round_from_snapshot(snapshot: Mapping[str, object]) -> Round:
    """Rebuild the public engine state needed to replay one recorded action."""
    _validate_snapshot(dict(snapshot))
    if snapshot.get("terminal_redacted"):
        raise PrivilegedTeacherLunaSelfPlayError("cannot replay redacted state")
    rnd = Round(snapshot["trump_rank"], banker=snapshot["banker"])
    rnd.phase = "play"
    rnd.turn = snapshot["turn"]
    rnd.hands = [list(hand) for hand in snapshot["hands_by_seat"]]
    rnd.buried = list(snapshot["hidden_burial"])
    rnd.trump_suit = snapshot["trump_suit"]
    rnd.trump_is_nt = snapshot["trump_is_nt"]
    rnd.ordering = Ordering(rnd.trump_suit, rnd.trump_rank)
    rnd.declaration = (None if snapshot["declaration"] is None
                       else dict(snapshot["declaration"]))
    rnd.passed = set(snapshot["passed"])
    rnd.attacker_points = snapshot["attacker_points"]
    rnd.kitty_bonus = snapshot["kitty_bonus"]
    rnd.history = [_trick_from_snapshot(value) for value in snapshot["history"]]
    rnd.last_trick = (None if snapshot["last_trick"] is None
                      else _trick_from_snapshot(snapshot["last_trick"]))
    rnd.last_trick_winner = snapshot["last_trick_winner"]
    rnd.trick = (None if snapshot["current_trick"] is None
                 else _trick_from_snapshot(snapshot["current_trick"]))
    return rnd



def _state_snapshot(rnd: Round) -> dict[str, object]:
    """Complete private mechanics state, excluding terminal value labels."""
    if rnd.phase == "round_end":
        return {"phase": "round_end", "terminal_redacted": True}
    return {"phase": rnd.phase, "turn": rnd.turn,
            "hands_by_seat": [sorted(hand) for hand in rnd.hands],
            "hidden_burial": sorted(rnd.buried), "banker": rnd.banker,
            "trump_rank": rnd.trump_rank, "trump_suit": rnd.trump_suit,
            "trump_is_nt": rnd.trump_is_nt,
            "attacker_points": rnd.attacker_points,
            "kitty_bonus": rnd.kitty_bonus,
            "declaration": (None if rnd.declaration is None else
                            dict(rnd.declaration)),
            "passed": sorted(rnd.passed),
            "last_trick_winner": rnd.last_trick_winner,
            "last_trick": (None if rnd.last_trick is None else {
                "leader": rnd.last_trick.leader,
                "plays": [{"seat": p.seat, "cards": list(p.cards)}
                          for p in rnd.last_trick.plays],
                "winner": rnd.last_trick.winner,
                "points": rnd.last_trick.points,
            }),
            "history": [{"leader": trick.leader,
                         "plays": [{"seat": p.seat, "cards": list(p.cards)}
                                   for p in trick.plays],
                         "winner": trick.winner, "points": trick.points}
                        for trick in rnd.history],
            "current_trick": None if rnd.trick is None else {
                "leader": rnd.trick.leader,
                "plays": [{"seat": p.seat, "cards": list(p.cards)}
                          for p in rnd.trick.plays],
                "winner": rnd.trick.winner,
                "points": rnd.trick.points,
            }}



__all__ = ["PRODUCTION_POLICY", "PrivilegedTeacherLunaSelfPlayError",
           "ProductionBallotBot", "TrueWorldProductionBot",
           "WideHeuristicBallotBot", "signed_level_utility"]
